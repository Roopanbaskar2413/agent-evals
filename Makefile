.PHONY: demo report test

demo:
	.venv/bin/python -m src.make_db
	.venv/bin/python -m src.make_questions
	.venv/bin/python -m src.baseline_sql

report:
	.venv/bin/python -m src.report

test:
	.venv/bin/python -m pytest --cov=src --cov-report=term
