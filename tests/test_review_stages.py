"""复审阶段二至四，仅使用临时数据。"""
import json
import threading
from io import BytesIO

import pytest
import app as backend


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(backend, "JOBS", {})
    monkeypatch.setattr(backend, "ACTIVE_BOOKS", {})
    monkeypatch.setattr(backend, "_JOB_FINISHED", {})
    return backend.app.test_client()


def seed(name="Probe", meta=None):
    path = backend.NOVELS_DIR / (name + ".md")
    backend.write_novel(path, {"title": name, **(meta or {})},
                        [{"title": s, "content": "body-" + s, "volume": "V"} for s in "ABC"])
    return path


def test_identity_preserved_through_moves(client):
    path = seed()
    url = "/api/novels/Probe"
    data = client.get(url + "?toc=1").json
    ids = [c["chapter_id"] for c in data["chapters"]]
    assert len(set(ids)) == 3
    assert client.post(url + "/reorder-chapters", json={"order": [1, 2, 0]}).status_code == 200
    assert client.post(url + "/chapters/delete", json={"index": 1}).status_code == 200
    assert backend.read_meta_only(path)["snapshot_chapters"] == {"0": ids[1], "1": ids[0]}
    snap = client.get("/api/trash/chapters").json[0]["file"]
    assert client.post("/api/trash/chapters/" + snap + "/restore").status_code == 200
    assert backend.read_meta_only(path)["snapshot_chapters"]["1"] == ids[2]
    assert client.post(url + "/rename", json={"title": "Moved"}).status_code == 200
    assert client.get("/api/novels/Moved?toc=1").json["book_id"] == data["book_id"]
    assert backend.read_meta_only(seed())["snapshot_book_id"] != data["book_id"]


@pytest.mark.parametrize("mapping", [{}, {"0": "old"}])
def test_identity_lazy_upgrade(client, mapping):
    p = backend.NOVELS_DIR / "Old.md"
    header = {"snapshot_book_id": "existing", "snapshot_chapters": mapping, "original_count": 1}
    p.write_text("---\n"+json.dumps(header)+"\n---\n# A\none\n# B\ntwo", encoding="utf8")
    before = p.read_bytes()
    client.get("/api/novels/Old?toc=1")
    assert p.read_bytes() == before
    assert client.post("/api/novels/Old/chapter/1", json={"content":"edit"}).status_code == 200
    meta = backend.read_meta_only(p)
    assert meta["identity_version"] == 1
    assert meta["snapshot_book_id"] == "existing"
    assert len(meta["snapshot_chapters"]) == 2
    assert meta["original_chapter_ids"] == [meta["snapshot_chapters"]["0"]]
    if mapping:
        assert meta["original_chapter_ids"] == ["old"]


@pytest.mark.parametrize("mapping", [{"0":"x","1":"x"}, {"2":"x"}])
def test_identity_invalid_mapping_is_read_only(client, mapping):
    p = backend.NOVELS_DIR / "Old.md"
    p.write_text("---\n"+json.dumps({"snapshot_chapters":mapping})+"\n---\n# A\none\n# B\ntwo", encoding="utf8")
    before = p.read_bytes()
    assert client.get("/api/novels/Old?toc=1").status_code == 200
    assert client.post("/api/novels/Old/chapters/delete", json={"index":0}).status_code == 409
    assert p.read_bytes() == before


@pytest.mark.parametrize("key", ["book_id", "chapter_id"])
def test_identity_mismatch_prevents_edit(client, key):
    p = seed()
    before = p.read_bytes()
    assert client.post("/api/novels/Probe/chapter/0", json={"content":"modified", key:"other"}).status_code == 409
    assert p.read_bytes() == before


def test_same_name_same_directory_conflicts(client):
    path = seed()
    url = "/api/novels/Probe"
    old = client.get(url+"?toc=1").json
    seed()
    before = path.read_bytes()
    r = client.post(url+"/chapters/delete", json={"index":0, "book_id":old["book_id"],
                    "chapter_order_revision":old["chapter_order_revision"]})
    assert r.status_code == 409 and before == path.read_bytes()


def test_untracked_external_reorder_is_read_only(client):
    p = seed()
    p.write_text(p.read_text(encoding="utf8").replace("# A", "# changed"), encoding="utf8")
    before = p.read_bytes()
    assert client.get("/api/novels/Probe?toc=1").json["meta"]["identity_conflict"]
    assert client.post("/api/novels/Probe/chapters/delete", json={"index":1}).status_code == 409
    assert before == p.read_bytes()


def test_import_reserves_all_layers_and_busy(client):
    (backend.NOVELS_DIR / "Import.spec.json").write_text("{}", encoding="utf8")
    backend.ACTIVE_BOOKS["Import_1"] = "running"
    r = client.post("/api/novels/import-txt", json={"title":"Import", "text":"input"})
    assert r.status_code == 200 and r.json["name"] == "Import_2"


def test_import_concurrent_same_title(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import time
    original = backend.write_novel
    def delayed(*args):
        time.sleep(0.08)
        original(*args)
    monkeypatch.setattr(backend, "write_novel", delayed)
    start = threading.Barrier(2)
    def task(body):
        start.wait(timeout=5)
        res = backend.app.test_client().post("/api/novels/import-txt", json={"title":"Dual", "text":body})
        return res.json["name"]
    with ThreadPoolExecutor(2) as pool:
        names = list(pool.map(task, ["first","second"]))
    assert len(set(names)) == 2
    assert [backend.parse_novel(backend.NOVELS_DIR / (n+".md"))[1][0]["content"] for n in names] == ["first","second"]


def test_private_move_revokes_old_job_and_masks_filename(client, monkeypatch):
    seed("Secret")
    monkeypatch.setattr(backend, "privacy_enabled", lambda: True)
    monkeypatch.setattr(backend, "can_access_private", lambda token: token == "grant")
    job = backend.new_job("rewrite", 1, "Secret")
    backend.update_job(job, status="done", streaming_text="hidden")
    assert client.post("/api/novels/Secret/privacy?token=grant", json={"private": True}).status_code == 200
    assert client.post("/api/novels/Secret/rename?token=grant", json={"title": "Hidden"}).status_code == 200
    assert client.get("/api/jobs/" + job["id"]).status_code in (403, 404)
    assert client.delete("/api/novels/Hidden?token=grant").status_code == 200
    assert "Hidden" not in client.get("/api/trash").get_data(as_text=True)
    assert client.get("/api/trash?token=grant").json[0]["file"] == "Hidden.md"


def test_private_trash_never_returns_name(client, monkeypatch):
    seed("Masked", {"private":True})
    monkeypatch.setattr(backend, "can_access_private", lambda token: token == "grant")
    assert client.delete("/api/novels/Masked?token=grant").status_code == 200
    assert "Masked" not in client.get("/api/trash").get_data(as_text=True)


def test_old_failure_never_marks_replaced_work(client, monkeypatch):
    p = seed()
    before = []
    def fail(job, data):
        seed(meta={"status":"done","owner":"new"})
        before.append(p.read_bytes())
        raise RuntimeError("late")
    monkeypatch.setattr(backend, "run_rewrite_job", fail)
    job = backend.new_job("rewrite", 1, "Probe")
    assert backend.acquire_book("Probe", holder=job["id"])
    backend.run_job_safe(job, {"mode":"rewrite", "_target_revision":backend._manuscript_revision(p)}, "Probe")
    assert job["status"] == "error" and not backend.book_busy("Probe")
    assert p.read_bytes() == before[0]


@pytest.mark.parametrize("mode", ["continuation","fanfic"])
def test_resume_partial_round_only_generates_missing(client, monkeypatch, mode):
    p = seed(meta={"style_profile":{"tone":"test"}, "type":"original", "rounds":[{"start":1,"end":3}]})
    calls = []
    def generate(messages, **kwargs):
        calls.append(messages(""))
        if len(calls) == 7:
            raise RuntimeError("offline")
        return "第%d章 T%d\n%s" % (len(calls), len(calls), str(len(calls)) * 100)
    monkeypatch.setattr(backend, "check_chapter_duplicate", lambda *a:(False,0,""))
    monkeypatch.setattr(backend, "generate_text", generate)
    monkeypatch.setattr(backend, "maybe_rollup_summary", lambda *a,**k:None)
    monkeypatch.setattr(threading.Thread, "start", lambda t:t.run())
    res = client.post("/api/generate", json={"mode":mode,"novel_name":"Probe","chapters":10,
                                            "new_instruction":"go","per_chapter_words":800})
    assert backend.JOBS[res.json["job_id"]]["status"] == "error"
    assert len(backend.parse_novel(p)[1]) == 9
    res = client.post("/api/generate", json={"resume_novel":"Probe"})
    assert res.status_code == 200
    assert backend.JOBS[res.json["job_id"]]["status"] == "done"
    meta, chapters, _ = backend.parse_novel(p)
    assert len(calls) == 11 and len(chapters) == 13
    assert meta["instructions"] == ["go"] and meta["rounds"][-1]["instruction"] == "go"
    assert meta["rounds"][-1]["start"] == 4 and meta["rounds"][-1]["end"] == 13
    assert "pending_round" not in meta


def test_replace_literal_backslashes(client):
    p = seed()
    r = client.post("/api/novels/Probe/search-replace", json={
        "find":"body", "replace":r"C:\new\test", "preview_only":False})
    assert r.status_code == 200
    assert backend.parse_novel(p)[1][0]["content"] == r"C:\new\test-A"


def test_replace_bad_group_never_creates_backups(client):
    p = seed()
    before = p.read_bytes()
    r = client.post("/api/novels/Probe/search-replace", json={
        "find":"(body)", "replace":r"\2", "regex":True, "preview_only":False})
    assert r.status_code == 400
    assert before == p.read_bytes() and not list(backend.CHAPTER_BACKUP_DIR.glob("*.json"))


def test_replace_preview_rejects_content_only_change(client):
    p = seed()
    url = "/api/novels/Probe/search-replace"
    data = {"find":"body", "replace":"new"}
    preview = client.post(url,json=data).json
    assert client.post("/api/novels/Probe/chapter/1",json={"content":"body-next"}).status_code == 200
    before = p.read_bytes()
    res = client.post(url,json={**data, "preview_only":False, "preview_revision":preview["preview_revision"]})
    assert res.status_code == 409 and before == p.read_bytes()
