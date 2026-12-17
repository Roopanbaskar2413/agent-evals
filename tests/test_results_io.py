import json

import pytest

from src.results_io import results_writer


def test_success_replaces_file(tmp_path):
    path = tmp_path / "r.jsonl"
    path.write_text('{"old": true}\n')
    with results_writer(str(path)) as write:
        write({"id": 1})
        write({"id": 2})
    assert [json.loads(l)["id"] for l in path.read_text().splitlines()] == [1, 2]
    assert not (tmp_path / "r.jsonl.partial").exists()


def test_failure_leaves_old_file_and_partial_rows(tmp_path):
    path = tmp_path / "r.jsonl"
    path.write_text('{"old": true}\n')
    with pytest.raises(KeyboardInterrupt):
        with results_writer(str(path)) as write:
            write({"id": 1})
            raise KeyboardInterrupt
    assert path.read_text() == '{"old": true}\n'
    assert (tmp_path / "r.jsonl.partial").read_text() == '{"id": 1}\n'
