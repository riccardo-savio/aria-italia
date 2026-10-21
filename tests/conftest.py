from pathlib import Path

import duckdb
import pytest

from aria.db import connect


@pytest.fixture
def db(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    con = connect(tmp_path / "test.duckdb")
    yield con
    con.close()
