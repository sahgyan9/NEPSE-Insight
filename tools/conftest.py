"""Shared test setup. Some tests write to the real db/ folder, so it is backed up and put back.

Rules, after 2026-12-22: two test runs at the same time shared one backup folder; the first to
finish deleted it, and the second took the missing backup to mean "this file did not exist" and
deleted portfolio.json and five other real files.
- Only one run at a time may use this db/ folder (a lock file; a second run stops at once).
- The originals are held in memory, with a second copy on disk that is kept if a restore fails.
- A file is removed only if it was seen to be absent when the run started.
"""
import contextlib
import os
import json
import shutil
import tempfile
import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_DIR = os.path.join(PROJECT_ROOT, "db")

# Store original files we back up
BACKUP_FILES = [
    "portfolio.json",
    "fundamentals.json",
    "manual_dividends.json",
    "portfolio_health.json",
    "right_shares.json",
    "manual_right_shares.json",
]

# Track quarterly files we created or modified during the test
modified_quarterly_files = []
# Track original contents of quarterly files before modification
quarterly_backups = {}


def read_originals(db_dir, names):
    """{name: bytes, or None when the file does not exist}."""
    out = {}
    for name in names:
        try:
            with open(os.path.join(db_dir, name), "rb") as f:
                out[name] = f.read()
        except FileNotFoundError:
            out[name] = None
    return out


def restore_originals(db_dir, originals):
    """Put changed files back. Writes only what differs, so a live refresh is disturbed as little
    as possible, and swaps the file in so it is never missing or half written."""
    for name, content in originals.items():
        dest = os.path.join(db_dir, name)
        now = read_originals(db_dir, [name])[name]
        if now == content:
            continue
        if content is None:
            os.remove(dest)
            continue
        fd, tmp = tempfile.mkstemp(dir=db_dir, suffix=".restore")
        with os.fdopen(fd, "wb") as f:
            f.write(content)
        os.replace(tmp, dest)


@contextlib.contextmanager
def only_run(lock_path):
    """Hold an operating-system lock, released even if the run is killed."""
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    handle = open(lock_path, "a+b")
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise RuntimeError("Another test run is using db/. Wait for it to finish: two at once can destroy real data.")
    try:
        yield
    finally:
        handle.close()


_originals = {}


@pytest.fixture(scope="session", autouse=True)
def backup_db_directory():
    """Back up the key DB files for the whole run and put them back at the end."""
    try:
        lock = only_run(os.path.join(PROJECT_ROOT, ".tmp", "test_db.lock"))
        lock.__enter__()
    except RuntimeError as e:
        pytest.exit(str(e), returncode=3)
    try:
        _originals.update(read_originals(DB_DIR, BACKUP_FILES))
        copy_dir = tempfile.mkdtemp(prefix="db_before_tests_", dir=os.path.join(PROJECT_ROOT, ".tmp"))
        for name, content in _originals.items():
            if content is not None:
                with open(os.path.join(copy_dir, name), "wb") as f:
                    f.write(content)
        yield
        restore_originals(DB_DIR, _originals)
        if read_originals(DB_DIR, BACKUP_FILES) == _originals:
            shutil.rmtree(copy_dir)
        else:
            print(f"\nWARNING: db/ differs from before the tests. The originals are in {copy_dir}")
    finally:
        lock.__exit__(None, None, None)


@pytest.fixture(autouse=True)
def clean_db_state(backup_db_directory):
    """Function-level fixture to revert modified DB files to original state after each test."""
    db_dir = DB_DIR

    # Clear tracking structures before test
    quarterly_backups.clear()
    modified_quarterly_files.clear()

    yield

    restore_originals(db_dir, _originals)

    # Revert or delete modified quarterly files
    quarterly_dir = os.path.join(db_dir, "quarterly")
    for q_file in set(modified_quarterly_files):
        q_path = os.path.join(quarterly_dir, q_file)
        if q_file in quarterly_backups:
            # Revert to original content
            with open(q_path, "w", encoding="utf-8") as f:
                json.dump(quarterly_backups[q_file], f, indent=2)
        else:
            # Delete since it didn't exist originally
            if os.path.exists(q_path):
                try:
                    os.remove(q_path)
                except Exception as e:
                    print(f"Failed to remove quarterly file {q_file}: {e}")

@pytest.fixture
def mock_portfolio():
    """Helper fixture to write arbitrary data to portfolio.json."""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    portfolio_path = os.path.join(project_root, "db", "portfolio.json")
    
    def _write(holdings, value_history=None, watchlist=None, transactions=None):
        data = {
            "holdings": holdings,
            "transactions": transactions or [],
            "valueHistory": value_history or [],
            "watchlist": watchlist or []
        }
        with open(portfolio_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return portfolio_path
        
    return _write

@pytest.fixture
def mock_fundamentals():
    """Helper fixture to write arbitrary data to fundamentals.json."""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    fundamentals_path = os.path.join(project_root, "db", "fundamentals.json")
    
    def _write(data):
        with open(fundamentals_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return fundamentals_path
        
    return _write

@pytest.fixture
def mock_quarterly():
    """Helper fixture to write quarterly data for specific symbols."""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    quarterly_dir = os.path.join(project_root, "db", "quarterly")
    os.makedirs(quarterly_dir, exist_ok=True)
    
    def _write(symbol, quarters):
        filename = f"{symbol.upper()}.json"
        file_path = os.path.join(quarterly_dir, filename)
        
        # Backup original content if not already backed up
        if filename not in quarterly_backups and os.path.exists(file_path):
            with open(file_path, "r", encoding="utf-8") as f:
                quarterly_backups[filename] = json.load(f)
                
        modified_quarterly_files.append(filename)
        
        data = {
            "symbol": symbol.upper(),
            "sector": quarters[0].get("sector", "Others") if quarters else "Others",
            "company_name": quarters[0].get("company_name", "") if quarters else "",
            "quarters": quarters
        }
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return file_path
        
    return _write
