"""Tests for the db/ protection in tools/conftest.py. They use temporary folders only."""
import pytest

import conftest as C


def test_restore_puts_back_changed_and_deleted_files_and_removes_only_new_ones(tmp_path):
    (tmp_path / "portfolio.json").write_bytes(b"real holdings")
    (tmp_path / "fundamentals.json").write_bytes(b"real figures")
    before = C.read_originals(tmp_path, ["portfolio.json", "fundamentals.json", "extra.json"])
    (tmp_path / "portfolio.json").unlink()
    (tmp_path / "fundamentals.json").write_bytes(b"test data")
    (tmp_path / "extra.json").write_bytes(b"made by a test")
    C.restore_originals(tmp_path, before)
    assert (tmp_path / "portfolio.json").read_bytes() == b"real holdings"
    assert (tmp_path / "fundamentals.json").read_bytes() == b"real figures"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fundamentals.json", "portfolio.json"]


def test_a_second_run_is_refused_until_the_first_ends(tmp_path):
    lock = str(tmp_path / "x" / "test_db.lock")
    with C.only_run(lock):
        with pytest.raises(RuntimeError, match="Another test run"):
            with C.only_run(lock):
                pass
    with C.only_run(lock):
        pass
