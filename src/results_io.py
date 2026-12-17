import json
import os
from contextlib import contextmanager


@contextmanager
def results_writer(path: str):
    """Write result rows to '<path>.partial' and only replace the real
    results file once every question has finished.

    A crash halfway through (model server down, API retry limit hit) used
    to leave the saved results file truncated, because it was opened with
    "w" before the first question. Now the saved file is untouched on a
    crash, and the rows finished so far stay in '<path>.partial' for a look.
    """
    partial = f"{path}.partial"
    with open(partial, "w") as f:
        def write(row: dict) -> None:
            f.write(json.dumps(row) + "\n")
            f.flush()
        yield write
    os.replace(partial, path)
