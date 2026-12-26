"""仅使用合成原文与本地模型替身。"""
import json

import pytest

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


def test_rollup_no_skip_on_long_round(monkeypatch):
    calls = []
    def model(msgs, **kwargs):
        calls.append(msgs[-1]["content"])
        return "连续摘要", "stop"
    monkeypatch.setattr(app, "chat", model)
    chapters = [{"title": f"mark-{i:02}", "content": "文" * 3000} for i in range(12)]
    meta = {}
    app.maybe_rollup_summary(meta, chapters)
    assert all(c["title"] in "".join(calls) for c in chapters)
    assert meta["summary_upto"] == 12
    calls.clear()
    meta = {}
    monkeypatch.setattr(app, "chat", lambda *a, **k: ("半句", "length"))
    app.maybe_rollup_summary(meta, chapters)
    assert not meta.get("summary_upto")


def test_legacy_state_includes_tail(monkeypatch):
    from original_studio import engine
    calls = []
    def model(msgs, **kwargs):
        calls.append(str(msgs))
        return "{}", "stop"
    monkeypatch.setattr(engine, "chat", model)
    monkeypatch.setattr(engine, "save_novel_runtime", lambda *args: None)
    engine.update_story_state_after_chapter("样本", "开篇", "文" * 3200 + "章末转折", 1, runtime={})
    assert "章末转折" in calls[0]


def test_commit_then_extract_and_reject_stale_revision(monkeypatch):
    path = app.NOVELS_DIR / "长篇.md"
    meta, chapters = {}, [{"title": "初遇", "content": "乙离开"}]
    app.write_novel(path, meta, chapters)
    job = app.new_job("continuation", 1)
    assert app.acquire_book(path.stem, holder=job["id"])
    revision = app._manuscript_revision(path)
    calls = []
    def model(messages):
        calls.append(messages)
        return '[{"kind":"event","value":"乙离开","evidence":"乙离开","known_by":["甲"]}]'
    try:
        for _ in range(2):
            app._remember_chapter(path, meta, chapters, revision, job, None, 0, model=model)
        assert len(calls) == 1
        material = app._story_material(path, meta, chapters, "continuation")
        assert not material.story.memory.gaps
        msgs, usage = app.compose(material, "创作", "新章", characters=("甲",))
        assert "已确认知情者：甲" in str(msgs) and usage["input"] <= 8000
        assert usage["actual_input"] is None
        chapters[0]["content"] = "乙留下"
        app.write_novel(path, meta, chapters)
        with pytest.raises(app.BookBusyError):
            app._remember_chapter(path, meta, chapters, revision, job, None, 0, model=model)
        assert app._story_material(path, meta, chapters, "continuation").story.memory.gaps
        before = path.read_bytes()
        app._remember_chapter(path, meta, chapters, app._manuscript_revision(path), job,
                              None, 0, model=lambda _: "bad")
        assert path.read_bytes() == before
        assert app._story_material(path, meta, chapters, "continuation").story.memory.gaps
    finally:
        app.release_book(path.stem, job["id"])


def test_live_generation_uses_memory_after_long_gap(monkeypatch):
    path = app.NOVELS_DIR / "雪夜.md"
    meta = {"title": "雪夜", "type": "continuation", "style_profile": {"文风": "朴素"}}
    chapters = [{"title": "第1章", "content": "甲折断了左臂。"},
                {"title": "第2章", "content": "远方" * 6500 + "甲再次出现。"}]
    app.write_novel(path, meta, chapters)
    job = app.new_job("continuation", 1)
    assert app.acquire_book(path.stem, holder=job["id"])
    try:
        app._remember_chapter(path, meta, chapters, app._manuscript_revision(path), job, None, 0,
                             model=lambda _: '[{"kind":"character","value":"左臂骨折","subject":"甲",'
                                             '"field":"伤势","evidence":"折断了左臂","known_by":["甲"]}]')
    finally:
        app.release_book(path.stem, job["id"])
    calls = []
    def gen(fn, **kw):
        calls.append(str(fn("")))
        return "第3章 旧伤\n甲只好用右手。"
    monkeypatch.setattr(app, "generate_text", gen)
    monkeypatch.setattr(app, "chat", lambda *a, **k: ("[]", "stop"))
    job = app.new_job("continuation", 1)
    app.run_continuation_job(job, {"novel_name": "雪夜"})
    assert "左臂骨折" in calls[0] and "甲再次出现" in calls[0]
    assert "远方" * 3000 not in calls[0]
    assert job["context_usage"]["input"] <= 8000
    assert "左臂" not in str(job["context_usage"])
    response = app.app.test_client().post("/api/novels/雪夜/chapter/0", json={"content": "甲一切安好。"})
    assert response.status_code == 200
    updated, chapters, _ = app.parse_novel(path)
    assert not app._story_material(path, updated, chapters, "continuation").story.memory.evidence
