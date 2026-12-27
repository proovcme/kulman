import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from kulman import storage
from kulman.model import Assembly
from kulman.server import kit_save_assembly


@pytest.fixture
def tmp_path():
    with TemporaryDirectory(prefix="aec-test-") as name:
        yield Path(name)


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("KULMAN_HOME", str(folder))
    monkeypatch.setenv("SP_MCP_DATA_DIR", str(folder / "standards"))
    monkeypatch.setenv("EQUIPMENT_CATALOG_MONITOR_DB", str(folder / "catalog.sqlite3"))
    monkeypatch.setenv("KULMAN_CATALOG_WORKER", "0")
    monkeypatch.delenv("SP_MCP_UVYAZKA_COMMAND", raising=False)
    (folder / "settings.json").write_text(json.dumps({"roots": [str(folder)]}), "utf8")
    return folder


def example(file):
    return json.loads((storage.REPO / "examples" / file).read_text("utf8"))


@pytest.fixture
def sample():
    kit_save_assembly("outlet-demo", Assembly.model_validate(example("outlet.json")))
    return example("office.json")
