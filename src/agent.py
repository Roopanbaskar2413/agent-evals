import argparse
import json
import math
from pydantic import BaseModel, ValidationError
from src.db_tools import SCHEMA, run_query
from src.grading import load_questions, is_correct, summarize
from src.providers import get_provider
from src.results_io import results_writer

FINAL_ANSWER_PROMPT = "What is your final numeric answer? Reply with just the number."


class FinalAnswer(BaseModel):
    number: float

DEFAULT_MODEL = "llama3.2"
QUESTIONS = "data/questions.jsonl"
MAX_STEPS = 8
NUDGE = "Call submit_answer with your final numeric answer now."

SMART_QUOTES = {"“": "'", "”": "'", "‘": "'", "’": "'"}

SYSTEM = f"""You answer questions about a shop database by running SQL queries.
{SCHEMA}
Call run_sql to check the database. Look at the result. If it looks wrong
(an error, an empty result, or a number that seems off), try a different query.
When you are confident in the final number, call submit_answer with that number.
Never answer in a plain sentence. Every reply must be a call to run_sql or submit_answer."""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": "Run one read-only SQLite SELECT query and see the result.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "A single SQLite SELECT statement."},
                },
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_answer",
            "description": "Submit your final numeric answer to the question.",
            "parameters": {
                "type": "object",
                "properties": {
                    "number": {"type": "number", "description": "The final numeric answer."},
                },
                "required": ["number"],
            },
        },
    },
]


def questions_tag(path: str) -> str:
    """Turn a questions file path into a short tag for the results
    filename, e.g. 'data/questions_heldout.jsonl' -> 'heldout'. Returns ''
    for the default dev set, so its filename stays unchanged."""
    if path == QUESTIONS:
        return ""
    base = path.rsplit("/", 1)[-1]
    if base.endswith(".jsonl"):
        base = base[:-len(".jsonl")]
    if base.startswith("questions_"):
        base = base[len("questions_"):]
    elif base == "questions":
        base = ""
    return base


def get_arg(args, key: str):
    """Small models sometimes rename the one declared argument (e.g. 'a'
    instead of 'number'). With only one parameter, any single value is it.
    Some providers hand arguments back as a JSON string instead of a dict."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return None
    if not isinstance(args, dict):
        return None
    if key in args:
        return args[key]
    if len(args) == 1:
        return next(iter(args.values()))
    return None


def to_number(value):
    """Turn a model-supplied answer into a float, or None if it isn't one.
    Accepts numbers, numeric strings (with thousands commas), and a
    one-item list. Rejects bools, NaN and infinity."""
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip().replace(",", "")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def normalize_quotes(sql: str) -> str:
    """Replace typographic/smart quotes with a plain ASCII quote, since
    SQLite only recognizes the plain one as a string delimiter."""
    for smart, straight in SMART_QUOTES.items():
        sql = sql.replace(smart, straight)
    return sql


def is_whole_number(rows) -> bool:
    """True if the run_sql result holds at least one number and every
    number in it is whole (e.g. [(77,)] -> True, [(291.52,)] -> False,
    [(3, 291.52)] -> False). Text cells such as dates or names are
    ignored. Used by --precision-only to skip the extra call when there
    are no decimals to lose.

    Earlier versions read only the first number in the result's text, so
    a row like (3, 291.52) or ('2026-03-01', 5.5) counted as whole and
    silently skipped the decimal fix."""
    numbers = [cell for row in rows or [] for cell in row
               if isinstance(cell, (int, float)) and not isinstance(cell, bool)]
    return bool(numbers) and all(float(n).is_integer() for n in numbers)


def parse_final_answer(content):
    """Parse a FinalAnswer from a structured-output reply, or None if the
    model returned something that isn't valid JSON for the schema."""
    try:
        return FinalAnswer.model_validate_json(content or "").number
    except ValidationError:
        return None


def answer(question: str, provider, nudge: bool = False, normalize: bool = False,
           structured_final: bool = False, final_from_result: bool = False,
           precision_only: bool = False) -> dict:
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": question},
    ]
    trajectory = []
    got = None
    error = None
    tokens_in = 0
    tokens_out = 0
    cost_usd = 0.0
    steps_used = 0
    nudges = 0
    used_submit_tool = False
    last_sql_output = None
    last_sql_rows = None

    for step in range(1, MAX_STEPS + 1):
        steps_used = step
        response = provider.chat(messages=messages, tools=TOOLS, temperature=0)
        tokens_in += response["prompt_eval_count"]
        tokens_out += response["eval_count"]
        cost_usd += response["cost_usd"]

        msg = response["message"]
        messages.append(msg)
        tool_calls = msg.get("tool_calls")

        if not tool_calls:
            content = msg.get("content") or ""
            if nudge and nudges == 0:
                nudges += 1
                messages.append({"role": "user", "content": NUDGE})
                trajectory.append({"step": step, "tool": None, "input": None,
                                    "output": f"no tool call, nudged | text={content!r}"})
                continue
            error = "no tool call" + (" (after nudge)" if nudges else "")
            trajectory.append({"step": step, "tool": None, "input": None, "output": f"{error} | text={content!r}"})
            break

        call = tool_calls[0]
        name = call["function"]["name"]
        args = call["function"]["arguments"]

        if name == "submit_answer":
            raw = get_arg(args, "number")
            value = to_number(raw)
            if value is None:
                error = f"submit_answer called with unreadable arguments: {args}"
                trajectory.append({"step": step, "tool": name, "input": args, "output": error})
                break
            got = value
            used_submit_tool = True
            trajectory.append({"step": step, "tool": name, "input": args, "output": got})
            break

        if name == "run_sql":
            sql = get_arg(args, "sql")
            if sql is None:
                sql = ""
            if not isinstance(sql, str):
                output = f"TypeError: sql must be a string, got {type(sql).__name__}"
            else:
                if normalize:
                    sql = normalize_quotes(sql)
                try:
                    output = run_query(sql)
                    last_sql_output = str(output)
                    last_sql_rows = output
                except Exception as e:
                    output = f"{type(e).__name__}: {e}"
        else:
            output = f"unknown tool: {name}"

        trajectory.append({"step": step, "tool": name, "input": args, "output": str(output)})
        messages.append({"role": "tool", "tool_name": name, "content": str(output)})

    if got is None and error is None:
        error = "max steps reached without submit_answer"

    if structured_final and used_submit_tool:
        messages.append({"role": "user", "content": FINAL_ANSWER_PROMPT})
        response = provider.chat(messages=messages, response_schema=FinalAnswer, temperature=0)
        tokens_in += response["prompt_eval_count"]
        tokens_out += response["eval_count"]
        cost_usd += response["cost_usd"]
        parsed = parse_final_answer(response["message"]["content"])
        if parsed is None:
            error = "structured_final reply was not valid JSON; kept the submitted answer"
        else:
            got = parsed
        trajectory.append({"step": steps_used + 1, "tool": "structured_final", "input": None, "output": got})

    if final_from_result and used_submit_tool:
        if last_sql_output is None:
            got = None
            trajectory.append({"step": steps_used + 1, "tool": "final_from_result",
                                "input": {"query_result": None}, "output": None})
        elif precision_only and is_whole_number(last_sql_rows):
            trajectory.append({"step": steps_used + 1, "tool": "final_from_result",
                                "input": {"query_result": last_sql_output, "skipped": "whole number"},
                                "output": got})
        else:
            content = f"{question}\nQuery result: {last_sql_output}"
            response = provider.chat(
                messages=[{"role": "user", "content": content}],
                response_schema=FinalAnswer, temperature=0,
            )
            tokens_in += response["prompt_eval_count"]
            tokens_out += response["eval_count"]
            cost_usd += response["cost_usd"]
            parsed = parse_final_answer(response["message"]["content"])
            if parsed is None:
                error = "final_from_result reply was not valid JSON; kept the submitted answer"
            else:
                got = parsed
            trajectory.append({"step": steps_used + 1, "tool": "final_from_result",
                                "input": {"query_result": last_sql_output}, "output": got})

    return {
        "got": got,
        "error": error,
        "steps_used": steps_used,
        "nudges": nudges,
        "trajectory": trajectory,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_usd": cost_usd,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--nudge", action="store_true",
                   help="one-time nudge to call submit_answer if a step has no tool call")
    p.add_argument("--normalize-quotes", action="store_true",
                   help="replace smart/curly quotes with a plain quote before running SQL")
    p.add_argument("--structured-final", action="store_true",
                   help="after a submit_answer call, re-ask for the number via structured output")
    p.add_argument("--final-from-result", action="store_true",
                   help="after a submit_answer call, re-derive the number from only the "
                        "question and the last successful run_sql result (no transcript)")
    p.add_argument("--precision-only", action="store_true",
                   help="with --final-from-result, skip the re-derivation when the query "
                        "result is already a whole number")
    p.add_argument("--questions", default=QUESTIONS, help="path to the questions .jsonl file")
    p.add_argument("--model", choices=sorted(["llama3.2", "gemini", "gpt"]), default=DEFAULT_MODEL,
                   help="which model/provider to answer with")
    args = p.parse_args()
    provider = get_provider(args.model)

    if args.structured_final and args.final_from_result:
        p.error("--structured-final and --final-from-result are mutually exclusive")

    suffix = ""
    if args.model != DEFAULT_MODEL:
        suffix += f"_{args.model}"
    if args.nudge:
        suffix += "_nudge"
    if args.normalize_quotes:
        suffix += "_normalizequotes"
    if args.structured_final:
        suffix += "_structuredfinal"
    if args.final_from_result:
        suffix += "_finalfromresult"
    if args.precision_only:
        suffix += "_precisiononly"
    tag = questions_tag(args.questions)
    if tag:
        suffix += f"_{tag}"
    results_path = f"data/results_agent{suffix}.jsonl"

    results = []
    with results_writer(results_path) as write:
        for q in load_questions(args.questions):
            out = answer(q["question"], provider, nudge=args.nudge, normalize=args.normalize_quotes,
                         structured_final=args.structured_final,
                         final_from_result=args.final_from_result,
                         precision_only=args.precision_only)
            row = {**q, **out, "correct": is_correct(out["got"], q["expected"])}
            results.append(row)
            write(row)  # saved to <results>.partial the instant it's computed
            status = "OK " if row["correct"] else "BAD"
            note = row["error"] or f"got={out['got']} expected={q['expected']} steps={out['steps_used']}"
            print(f"{q['id']:>2} {status} {note} nudges={out['nudges']}")
    print()
    summarize(results)


if __name__ == "__main__":
    main()
