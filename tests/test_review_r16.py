"""R16 读取性能与接口兼容性，使用隔离测试目录。"""
from unittest.mock import patch

import app


def seed(**extra):
    path = app.NOVELS_DIR / "Probe.md"
    app.write_novel(path, {"words": 6, **extra}, [
        {"title": "A", "content": "one"}, {"title": "B", "content": "two"}])
    return path


def test_toc_compact_preserves_resume_and_full_detail():
    payload = {"per_chapter_words": 1234, "text": "a" * 500000}
    pending = {"mode": "fanfic", "instruction": "b" * 500000}
    path = seed(job_payload=payload, pending_round=pending)
    stamp = path.stat().st_mtime_ns
    c = app.app.test_client()
    for query in ("toc", "outline"):
        response = c.get("/api/novels/Probe?" + query + "=1")
        assert len(response.data) < 4096
        data = response.json
        assert data["meta"]["job_payload"] == {"per_chapter_words": 1234}
        assert data["meta"]["pending_round"] == {"mode": "fanfic"}
        assert data["chapters"][1]["chapter_id"]
        assert "snapshot_chapters" not in data["meta"]
    full = c.get("/api/novels/Probe").json["meta"]
    assert full["job_payload"] == payload and full["pending_round"] == pending
    assert path.stat().st_mtime_ns == stamp


def test_shelves_use_header_and_skip_hidden_body():
    path = seed()
    path.rename(path.with_name("Visible.md"))
    seed(private=True)
    c = app.app.test_client()
    with patch.object(app, "parse_novel", wraps=app.parse_novel) as parse:
        public = c.get("/api/novels").json
        private = c.get("/api/novels/private").json
        assert [(b["name"], b["chapters"], b["words"]) for b in public] == [("Visible", 2, 6)]
        assert [b["name"] for b in private] == ["Probe"]
        assert "private" not in public[0] and private[0]["private"]
        assert parse.call_count == 0


def test_legacy_shelf_fallback_filters_before_parse():
    (app.NOVELS_DIR / "Old.md").write_text("# A\none\n# B\ntwo", encoding="utf8")
    (app.NOVELS_DIR / "Hidden.md").write_text('---\n{"private":true}\n---\n# C\nsecret', encoding="utf8")
    with patch.object(app, "parse_novel", wraps=app.parse_novel) as parse:
        public = app.app.test_client().get("/api/novels").json
        assert [(b["name"], b["chapters"], b["words"]) for b in public] == [("Old", 2, 6)]
        assert [call.args[0].stem for call in parse.call_args_list] == ["Old"]


def test_reader_reuses_version_without_mutating_raw_chapter():
    path = seed()
    app.write_novel(path, {}, [{"title": "第1章", "content": "【第1章 开端】\nbody"}])
    c = app.app.test_client()
    url = "/api/novels/Probe"
    with patch.object(app, "parse_novel", wraps=app.parse_novel) as parse:
        toc = c.get(url + "?toc=1").json
        assert "开端" in toc["chapters"][0]["title"]
        assert c.get(url + "/chapter/0").json["content"] == "【第1章 开端】\nbody"
        assert c.get(url + "/chapters/0").json["title"] == "第1章"
        assert c.get(url + "?outline=1").json == toc
        assert parse.call_count == 1


def test_reader_invalidates_after_replace_and_checks_privacy():
    path = seed()
    url = "/api/novels/Probe/chapter/0"
    c = app.app.test_client()
    assert c.get(url).json["content"] == "one"
    meta, chapters, _ = app.parse_novel(path)
    chapters[0]["content"] = "new"
    app.write_novel(path, meta, chapters)
    assert c.get(url).json["content"] == "new"
    app.write_novel(path, {**meta, "private": True}, chapters)
    assert c.get(url).json["content"] == "new"
    with patch.object(app, "can_access_private", return_value=False):
        assert c.get(url).status_code == 403
        assert c.get("/api/novels/Probe?toc=1").status_code == 403
    path.unlink()
    assert c.get(url).status_code == 404


def test_reader_capacity_and_oversized_bypass(monkeypatch):
    monkeypatch.setattr(app, "_READER_CACHE_LIMIT", 1)
    path = seed()
    path.rename(path.with_name("Other.md"))
    seed()
    c = app.app.test_client()
    with patch.object(app, "parse_novel", wraps=app.parse_novel) as parse:
        for name in ("Probe", "Probe", "Other", "Probe"):
            assert c.get(f"/api/novels/{name}/chapter/0").status_code == 200
        assert parse.call_count == 3
        monkeypatch.setattr(app, "_READER_CACHE_BYTES", 1)
        for _ in range(2):
            assert c.get("/api/novels/Other/chapter/0").status_code == 200
        assert parse.call_count == 5
