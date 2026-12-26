from dataclasses import replace
import json

import pytest

from generation_core.memory_store import FileMemoryStore, MemoryUnavailable
from tests import generation_samples as s


def test_store_roundtrip_and_invalidation(tmp_path):
    store = FileMemoryStore(tmp_path / "旧信.md")
    assert store.load_memory(s.MAIN) is None and not store.path.exists()
    store.save_memory(s.VIEW)
    assert store.load_memory(s.MAIN) == s.VIEW
    assert store.load_memory(s.EDITED).evidence[0].source.scope == s.EDITED
    assert not store.load_memory(replace(s.MAIN, start_para=1)).evidence
    store.mark_stale(s.MAIN, "c1")
    assert store.load_memory(s.MAIN) == s.LEGACY.memory


def test_store_rejects_foreign_and_unknown(tmp_path):
    store = FileMemoryStore(tmp_path / "旧信.md")
    store.save_memory(s.VIEW)
    with pytest.raises(MemoryUnavailable):
        store.load_memory(s.OTHER)
    with pytest.raises(MemoryUnavailable):
        store.save_memory(replace(s.LEGACY.memory, scope=s.BRANCH))
    obj = json.loads(store.path.read_text(encoding="utf-8"))
    obj["scope"]["version"] = 2
    for content in ("{", json.dumps(obj)):
        store.path.write_text(content, encoding="utf-8")
        with pytest.raises(MemoryUnavailable):
            store.save_memory(s.VIEW)
        assert store.path.read_text(encoding="utf-8") == content


def test_store_failed_replace_retains_old_view(tmp_path, monkeypatch):
    tmp_path = tmp_path / "memory"
    tmp_path.mkdir()
    store = FileMemoryStore(tmp_path / "旧信.md")
    store.save_memory(s.VIEW)
    def fail(*args):
        raise OSError("mock")
    monkeypatch.setattr("generation_core.memory_store.os.replace", fail)
    with pytest.raises(OSError):
        store.save_memory(s.LEGACY.memory)
    assert store.load_memory(s.MAIN) == s.VIEW
    assert list(tmp_path.iterdir()) == [store.path]


def test_memory_bundle_lifecycle_and_isolation(monkeypatch):
    import app
    root = app.NOVELS_DIR
    client = app.app.test_client()
    app.write_novel(root / "old.md", {"title": "old"}, [])
    (root / "old.memory.json").write_text("memory", encoding="utf-8")
    (root / "busy.memory.json").write_text("reserved", encoding="utf-8")
    assert client.post("/api/novels/old/rename", json={"title": "busy"}).status_code == 409
    assert app.unique_path("busy").stem != "busy"
    original = app.os.replace
    def fail(src, dst):
        if app.Path(dst) == root / "new.md":
            raise OSError("busy")
        return original(src, dst)
    with monkeypatch.context() as m:
        m.setattr(app.os, "replace", fail)
        assert client.post("/api/novels/old/rename", json={"title": "new"}).status_code == 500
    assert (root / "old.memory.json").exists() and not list(root.glob("new.*"))
    assert client.post("/api/novels/old/rename", json={"title": "new"}).status_code == 200
    assert client.delete("/api/novels/new").status_code == 200
    assert (app.TRASH_DIR / "new.memory.json").exists()
    app.write_novel(root / "new.md", {}, [])
    name = client.post("/api/trash/new/restore").json["name"]
    assert name != "new" and (root / (name + ".memory.json")).read_text() == "memory"
    assert client.delete("/api/novels/" + name).status_code == 200
    assert client.delete("/api/trash/" + name).status_code == 200
    assert not (app.TRASH_DIR / (name + ".memory.json")).exists()
    assert (root / "busy.memory.json").read_text() == "reserved"
