"""仅使用合成原文与本地模型替身。"""
import json

import app

SOURCE = "第一段\n\n第二段\n\nFUTURE_ONLY"


def test_cutoff_before_analysis_cache_and_variants(monkeypatch):
    captured = []
    def chat(messages, **kwargs):
        captured.append(str(messages))
        return json.dumps({"variants": [{"id": "A"}, {"id": "B"}]}), "stop"
    monkeypatch.setattr(app, "chat", chat)
    client = app.app.test_client()
    data = {"source_text": SOURCE, "source_title": "合成", "start_para": 2}
    for endpoint in ("analyze-style", "generate-variants"):
        res = client.post("/api/" + endpoint, json=data)
        assert res.status_code == 200
    app.run_analyze_job(app.new_job("analyze", 1), data.copy())
    assert len(captured) == 3
    assert all("第二段" in m and "FUTURE_ONLY" not in m for m in captured)
    assert not app.load_analysis_cache(app.analysis_cache_key("合成", SOURCE))
    assert client.post("/api/generate-variants", json={**data, "start_para": 5}).status_code == 400


def test_branch_followup_and_rewrite_do_not_see_future(monkeypatch):
    calls = []
    def generate(fn, **kwargs):
        calls.extend([str(fn("")), str(fn("续段"))])
        return f"第{len(calls)}章 标题\n新增正文{len(calls)}"
    monkeypatch.setattr(app, "generate_text", generate)
    monkeypatch.setattr(app, "analyze_style", lambda data, **kw: {"文风": data["source_text"]})
    monkeypatch.setattr(app, "chat", lambda *args, **kw: ("[]", "stop"))
    decisions = iter((True, False, False))
    monkeypatch.setattr(app, "check_chapter_duplicate", lambda *a: (next(decisions), 1, "相似"))
    data = {"mode": "fanfic", "title": "分支", "source_title": "原作", "source_text": SOURCE,
            "start_para": 2, "chapters": 2, "style_profile": {"文风": "FUTURE_ONLY"}}
    app.run_continuation_job(app.new_job("fanfic", 2), data)
    path = app.NOVELS_DIR / "分支.md"
    meta, chapters, _ = app.parse_novel(path)
    assert "FUTURE_ONLY" in chapters[0]["content"]
    app.run_continuation_job(app.new_job("fanfic", 1), {"novel_name": "分支", "mode": "fanfic"})
    meta, chapters, _ = app.parse_novel(path)
    meta.update(story_summary="FUTURE_ONLY", style_profile={"文风": "FUTURE_ONLY"})
    app.write_novel(path, meta, chapters)
    app.run_rewrite_job(app.new_job("rewrite", 1), {"novel_name": "分支", "chapter_index": 1})
    assert len(calls) == 10
    assert all("FUTURE_ONLY" not in c for c in calls)
    assert all("新增正文" not in c for c in calls[-2:])
    assert "第二段" in calls[0] and "第二段" in calls[-1]
