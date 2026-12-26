"""高优先级复审回归，仅使用 pytest 隔离目录内的合成数据。"""
import pytest

import app

URL = "/api/novels/Probe"


@pytest.fixture
def client():
    return app.app.test_client()


def seed():
    path = app.NOVELS_DIR / "Probe.md"
    app.write_novel(path, {}, [
        {"title": "第1章 A", "content": "aaa"},
        {"title": "第8章 B", "content": "第3章里提到的标记仍有效。\nBBB"},
        {"title": "第9章 C", "content": "# 第9章 C\nCCC"},
    ])
    return path


@pytest.mark.parametrize("batch", [False, True])
def test_safe_realign(client, batch):
    path = seed()
    before = app.parse_novel(path, repair=False)[1]
    suffix = "/chapters/batch-delete" if batch else "/realign-numbers"
    assert client.post(URL + suffix, json={"indices": [0]}).status_code == 200
    _, chapters, words = app.parse_novel(path, repair=False)
    assert chapters[-2]["content"] == before[1]["content"]
    assert chapters[-1]["content"] == f"# 第{len(chapters)}章 C\nCCC"
    assert app.read_meta_only(path)["words"] == words
    for i in (1, 2):
        history = client.get(URL + f"/chapters/{i-int(batch)}/history").json["snapshots"]
        assert [(s["title"], s["content"]) for s in history] == [(before[i]["title"], before[i]["content"])]


@pytest.mark.parametrize("batch", [False, True])
def test_realign_backup_failure_blocks_write(client, monkeypatch, batch):
    path = seed()
    initial = path.read_bytes()
    backup = app._backup_chapter
    monkeypatch.setattr(app, "_backup_chapter", lambda *a, **kw: backup(*a, **kw) if kw.get("deleted") else None)
    suffix = "/chapters/batch-delete" if batch else "/realign-numbers"
    assert client.post(URL + suffix, json={"indices": [0]}).status_code == 500
    assert path.read_bytes() == initial


@pytest.mark.parametrize("suffix,payload", [
    ("", {}), ("/rename", {"title": "Moved"}), ("/privacy", {"private": True}),
    ("/bible", {"bible": {"tone": "test"}}), ("/preferences", {"preferred_words": 999}),
])
def test_old_work_cannot_modify_replacement(client, monkeypatch, suffix, payload):
    path = seed()
    old = app.read_meta_only(path)["snapshot_book_id"]
    seed()
    before = path.read_bytes()
    monkeypatch.setattr(app, "privacy_enabled", lambda: True)
    monkeypatch.setattr(app, "can_access_private", lambda token: True)
    send = client.post if suffix else client.delete
    response = send(URL + suffix, json={**payload, "book_id": old})
    assert response.status_code == 409
    assert path.read_bytes() == before


def test_shelf_identity_follows_privacy(client, monkeypatch):
    book = app.read_meta_only(seed())["snapshot_book_id"]
    assert client.get("/api/novels").json[0]["book_id"] == book
    monkeypatch.setattr(app, "privacy_enabled", lambda: True)
    monkeypatch.setattr(app, "can_access_private", lambda token: True)
    assert client.post(URL + "/privacy", json={"private": True, "book_id": book}).status_code == 200
    assert client.get("/api/novels/private").json[0]["book_id"] == book


@pytest.mark.parametrize("action", ["delete", "rewrite", "restore", "backup", "batch", "realign", "shift"])
def test_stale_content_is_rejected(client, monkeypatch, action):
    path = seed()
    monkeypatch.setattr(app, "_launch_job", lambda *args: app.jsonify(job_id="mock"))
    assert client.post(URL + "/chapter/1", json={"content": "v1"}).status_code == 200
    d = client.get(URL + "?toc=1").json
    ch = d["chapters"][1]
    snap = client.get("/api/trash/chapters").json[0]
    data = dict(book_id=d["book_id"], chapter_order_revision=d["chapter_order_revision"])
    target = URL + "/chapters/" + action
    if action in ("batch", "realign", "shift"):
        data["content_revisions"] = [item.get("content_revision") for item in d["chapters"]]
        target = URL + ("/realign-numbers" if action == "realign" else "/chapters/batch-delete")
        data["indices"] = [0] if action == "shift" else [1]
    else:
        data.update(index=1, chapter_id=ch["chapter_id"], content_revision=ch.get("content_revision"))
        if action == "restore":
            target = URL + "/chapters/1/restore-snapshot"
            data["snapshot_id"] = snap["file"]
        elif action == "backup":
            target = "/api/trash/chapters/" + snap["file"] + "/restore"
            data = {"content_revision": snap.get("content_revision")}
    assert client.post(URL + "/chapter/1", json={"content": "v2"}).status_code == 200
    current = path.read_bytes()
    assert client.post(target, json=data).status_code == 409
    assert path.read_bytes() == current
    assert len(client.get("/api/trash/chapters").json) == 2


def test_content_revision_refresh_and_unrelated_change(client):
    seed()
    d = client.get(URL + "?toc=1").json
    revs = [ch["content_revision"] for ch in d["chapters"]]
    updated = client.post(URL + "/chapter/0", json={"content":"  edited  "}).json
    assert updated["content_revision"] != revs[0]
    assert client.get(URL + "/chapter/0").json["content_revision"] == updated["content_revision"]
    assert client.post(URL + "/realign-numbers", json={"content_revisions": revs}).status_code == 200
