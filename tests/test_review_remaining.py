"""综合复审 S06～S13，合成数据由 pytest 临时目录隔离。"""
import json
import threading

import pytest
import app


URL = "/api/novels/Probe"


@pytest.fixture
def client(monkeypatch):
    from original_studio import models, engine
    for module in (models, engine):
        monkeypatch.setattr(module, "NOVELS_DIR", app.NOVELS_DIR)
    return app.app.test_client()


def seed(**meta):
    path = app.NOVELS_DIR / "Probe.md"
    app.write_novel(path, meta, [{"title": x, "content": x * 3, "volume": "V"} for x in "ABCD"])
    return path


@pytest.mark.parametrize("append", [False, True])
def test_sparse_history_identity(client, append):
    path = app.NOVELS_DIR / "Probe.md"
    header = {"snapshot_book_id": "book", "snapshot_chapters": {"1": "saved"}}
    path.write_text("---\n" + json.dumps(header) + "\n---\n# A\na\n# B\nb\n# C\nc", encoding="utf8")
    d = client.get(URL + "?toc=1").json
    data = {"book_id": "book", "chapter_order_revision": d["chapter_order_revision"],
            "chapter_ids": [c["chapter_id"] for c in d["chapters"]]}
    assert data["chapter_ids"] == [None, "saved", None]
    target = URL + ("/chapters/append" if append else "/reorder-chapters")
    data.update({"title": "D"} if append else {"order": [1, 2, 0]})
    assert client.post(target, json=dict(data, chapter_ids=[None, "saved"])).status_code == 409
    assert app.read_meta_only(path) == header
    assert client.post(target, json=data).status_code == (201 if append else 200)
    ids = app.read_meta_only(path)["snapshot_chapters"]
    assert ids["1" if append else "0"] == "saved"
    assert len(set(ids.values())) == (4 if append else 3)


def interrupted_round(client, monkeypatch):
    path = seed(style_profile={"tone": "test"}, words=12, type="continuation")
    outputs = iter(["第5章 T\n" + "y" * 100])
    monkeypatch.setattr(app, "generate_text", lambda *a, **k: next(outputs))
    monkeypatch.setattr(app, "check_chapter_duplicate", lambda *a: (False, 0, ""))
    monkeypatch.setattr(threading.Thread, "start", lambda t: t.run())
    r = client.post("/api/generate", json={"mode":"continuation", "novel_name":"Probe",
                                          "chapters":3, "per_chapter_words":500})
    assert app.JOBS[r.json["job_id"]]["status"] == "error"
    assert app.read_meta_only(path)["pending_round"]["completed"] == 1
    return path


@pytest.mark.parametrize("change", ["title", "body", "reorder", "incomplete"])
def test_pending_context(client, monkeypatch, change):
    path = interrupted_round(client, monkeypatch)
    if change == "reorder":
        assert client.post(URL + "/reorder-chapters", json={"order":[1,0,2,3,4]}).status_code == 200
    elif change == "incomplete":
        meta, chapters, _ = app.parse_novel(path, repair=False)
        del meta["pending_round"]["per_chapter_words"]
        app.write_novel(path, meta, chapters)
    else:
        edit = {"title":"第6章 T","content":"y"*100} if change == "title" else {"content":"updated"}
        assert client.post(URL + "/chapter/4", json=edit).status_code == 200
    before = path.read_bytes()
    monkeypatch.setattr(app, "_launch_job", lambda *a: app.jsonify(job_id="wrong"))
    assert client.post("/api/generate", json={"resume_novel":"Probe"}).status_code == 409
    assert path.read_bytes() == before


@pytest.mark.parametrize("order", ["CB", "BC", "CADB", "DBCA"])
def test_restore_batch_order(client, order):
    path = seed()
    meta, chapters, _ = app.parse_novel(path, repair=False)
    chapters[2]["volume"] = "V2"
    app.write_novel(path, meta, chapters)
    original = meta["snapshot_chapters"].copy()
    response = client.post(URL + "/chapters/batch-delete", json={
        "indices": ["ABCD".index(ch) for ch in order], "auto_realign": False})
    assert response.status_code == 200
    files = {s["title"]: s["file"] for s in client.get("/api/trash/chapters").json}
    pending = set(order)
    for ch in order:
        assert client.post("/api/trash/chapters/" + files[ch] + "/restore").status_code == 200
        pending.remove(ch)
        current, restored, _ = app.parse_novel(path, repair=False)
        assert restored == [c for c in chapters if c["title"] not in pending]
    assert current["snapshot_chapters"] == original


@pytest.mark.parametrize("data", [
    {"unexpected":42}, {"status":"idle"},
    {"current_stage_index":1, "current_stage_beats":[], "schema_version":"99"},
    {"current_stage_index":1, "current_stage_beats":[], "story_state":{"characters_ledger":[]}},
    {"current_stage_index":1, "beats_by_stage":{"1":[{"is_generated":"false"}]}},
])
def test_runtime_rejects_partial_state(client, data):
    from original_studio import models
    path = models.get_runtime_path("Probe")
    path.write_text(json.dumps(data), encoding="utf8")
    before = path.read_bytes()
    response = client.post("/api/novel/original/stage/beats", json={
        "action":"save", "stage_index":1, "novel_id":"Probe", "beats":[{"title":"after"}]})
    assert response.status_code == 409
    assert path.read_bytes() == before
    with pytest.raises(models.RuntimeUnavailable):
        models.save_novel_runtime("Probe", models.default_runtime())
    assert path.read_bytes() == before


def test_runtime_current_volume_legacy(client):
    from original_studio import models
    path = models.get_runtime_path("Probe")
    path.write_text(json.dumps({"current_stage_index":2, "current_stage_beats":[{"title":"A"}]}), encoding="utf8")
    assert models.load_novel_runtime("Probe")["beats_by_stage"]["2"][0]["title"] == "A"


@pytest.mark.parametrize("action", ["edit","replace","reorder","restore","realign"])
def test_changed_manuscript_invalidates_summary(client, action):
    path = seed(story_summary="obsolete", summary_upto=4)
    if action == "edit":
        r = client.post(URL + "/chapter/0", json={"content":"updated"})
    elif action == "replace":
        query = {"find":"AAA","replace":"updated"}
        preview = client.post(URL + "/search-replace", json=query).json
        assert app.read_meta_only(path)["story_summary"] == "obsolete"
        r = client.post(URL + "/search-replace", json=dict(query, preview_only=False,
                                                        preview_revision=preview["preview_revision"]))
    elif action == "reorder":
        r = client.post(URL + "/reorder-chapters", json={"order":[1,0,2,3]})
    elif action == "realign":
        r = client.post(URL + "/realign-numbers", json={})
    else:
        meta, chapters, _ = app.parse_novel(path)
        snap = app._backup_chapter("Probe", 0, dict(chapters[0], content="older"), meta=meta)
        r = client.post(URL + "/chapters/0/restore-snapshot", json={"snapshot_id":snap})
    assert r.status_code == 200
    meta = app.read_meta_only(path)
    assert (meta["story_summary"], meta["summary_upto"]) == ("", 0)


@pytest.mark.parametrize("suffix", [".md", ".runtime.json", ".spec.json", ".bible.json"])
def test_unique_generated_path(client, suffix):
    title = "长" * 60
    occupied = app.NOVELS_DIR / (title + suffix)
    occupied.write_text("reserved", encoding="utf8")
    path = app.unique_path(title)
    assert path.stem == title[:57] + "(2)"
    app.write_novel(path, {"title": title}, [{"title":"A","content":"text"}])
    assert occupied.read_text(encoding="utf8") == "reserved"
    assert client.get("/api/novels/" + path.stem + "?toc=1").status_code == 200
    assert app.unique_path(title).stem == title[:57] + "(3)"


def test_interrupted_round_updates_words(client, monkeypatch):
    path = interrupted_round(client, monkeypatch)
    meta, _, words = app.parse_novel(path, repair=False)
    assert client.get(URL + "?toc=1").json["words"] == words == 112
    assert meta["words"] == words
    assert client.get("/api/novels").json[0]["words"] == words


def test_studio_words_after_reader_edit(client, monkeypatch):
    from original_studio import models, engine
    spec = {"meta":{"title":"Probe","genre":"test"}, "ideation":{"logline":"abc"},
            "protagonist":{"name":"A"}, "ending":{"type":"open"},
            "stages":[{"stage_index":1,"title":"V","expected_chapters":1}]}
    models.init_novel_three_layers("Probe", "Probe", spec)
    path = models.get_markdown_path("Probe")
    engine.save_stage_beats("Probe", 1, [{"title":"A"}])
    monkeypatch.setattr(engine, "generate_text", lambda *a, **k: "a b c")
    monkeypatch.setattr(engine, "chat", lambda *a, **k: ("{}", "stop"))
    engine.StageRunner("Probe", 1)._run()
    assert client.get(URL+"?toc=1").json["words"] == 3
    assert client.post(URL+"/chapter/0", json={"content":"xy"}).status_code == 200
    engine.save_stage_beats("Probe", 1, [{"title":"A"}, {"title":"B"}])
    engine.StageRunner("Probe", 1)._run()
    meta = app.read_meta_only(path)
    assert client.get(URL+"?toc=1").json["words"] == 5
    assert meta["words"] == meta["total_words"] == 5
    assert client.post(URL+"/chapter/0", json={"content":"x"}).status_code == 200
    assert app.read_meta_only(path)["total_words"] == 4


@pytest.mark.parametrize("legacy,expected_calls", [({"total_words":12},0), ({"words":3,"total_words":12},1)])
def test_studio_legacy_words(client, monkeypatch, legacy, expected_calls):
    from unittest.mock import Mock
    path = seed()
    meta = app.read_meta_only(path)
    text = path.read_text(encoding="utf8").split("\n", 2)
    text[1] = json.dumps(dict(meta, **legacy))
    path.write_text("\n".join(text), encoding="utf8")
    before = path.read_bytes()
    parse = Mock(wraps=app.parse_novel)
    monkeypatch.setattr(app, "parse_novel", parse)
    assert client.get("/api/novels").json[0]["words"] == 12
    assert parse.call_count == expected_calls
    assert path.read_bytes() == before


def test_refresh_during_chapter_commit(client, monkeypatch):
    """模拟刷新书架正读文件头时，后台完成一章准备原子替换。"""
    from concurrent.futures import ThreadPoolExecutor
    path = seed(words=12)
    meta, chapters, _ = app.parse_novel(path, repair=False)
    revision = app._manuscript_revision(path)
    chapters.append({"title": "E", "content": "EEE"})
    meta["words"] = 15
    opened = threading.Event()
    release = threading.Event()
    original = app._read_frontmatter

    def delayed(stream):
        opened.set()
        assert release.wait(5)
        return original(stream)

    monkeypatch.setattr(app, "_read_frontmatter", delayed)
    with ThreadPoolExecutor(2) as pool:
        read = pool.submit(app._shelf_summary, path, False)
        try:
            assert opened.wait(5)
            write = pool.submit(app._write_generated, path, meta, chapters, revision)
            with pytest.raises(TimeoutError):
                write.result(timeout=0.15)
        finally:
            release.set()
        assert read.result()["words"] == 12
        assert write.result() == app._manuscript_revision(path)
    assert len(app.parse_novel(path)[1]) == 5
