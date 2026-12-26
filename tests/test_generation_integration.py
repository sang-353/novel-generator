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


def test_read_handle_serializes_with_commit(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    path = app.NOVELS_DIR / "并发读写.md"
    meta, chapters = {}, [{"title": "初遇", "content": "初稿"}]
    app.write_novel(path, meta, chapters)
    rev = app._manuscript_revision(path)
    opened, release, writing = Event(), Event(), Event()
    read = app._read_frontmatter

    def hold(stream):
        opened.set()
        assert release.wait(8)
        return read(stream)

    def write():
        writing.set()
        app._write_generated(path, meta, chapters + [{"title": "新章", "content": "写完"}], rev)

    with ThreadPoolExecutor(max_workers=2) as pool:
        monkeypatch.setattr(app, "_read_frontmatter", hold)
        snapshot = pool.submit(app.parse_novel, path)
        try:
            assert opened.wait(4)
            commit = pool.submit(write)
            assert writing.wait(4)
            with pytest.raises(TimeoutError):
                commit.result(timeout=0.3)
        finally:
            release.set()
        assert len(snapshot.result()[1]) == 1
        commit.result()
    assert [c["content"] for c in app.parse_novel(path)[1]] == ["初稿", "写完"]


@pytest.mark.parametrize("bad", ['[{"summary_delta":"误用"}]', 'null',
                                  '{"character_updates":[{"name":[]}],"new_clues":1}',
                                  '{"character_updates":[{"name":["甲"]}],"resolved_clues":2}'])
def test_bad_delta_does_not_abort_stage(monkeypatch, bad):
    from original_studio import engine
    from tests.test_original_studio_backend import _sample_valid_spec
    monkeypatch.setattr("original_studio.models.NOVELS_DIR", app.NOVELS_DIR)
    monkeypatch.setattr(engine, "NOVELS_DIR", app.NOVELS_DIR)
    name = "异常记忆"
    spec = _sample_valid_spec()
    spec["meta"]["title"] = name
    engine.save_novel_spec(name, spec)
    engine.save_stage_beats(name, 1, [{"title":"一"}, {"title":"二"}])
    monkeypatch.setattr(engine, "generate_text", lambda *a, **kw: "正文")
    monkeypatch.setattr(engine, "chat", lambda *a, **kw: (bad, "stop"))
    engine.StageRunner(name, 1)._run()
    assert engine.load_novel_runtime(name)["status"] == "awaiting_review"
    engine.StageRunner(name, 1)._run()
    assert [c["title"] for c in app.parse_novel(engine.get_markdown_path(name))[1]] == ["一", "二"]


def test_stage_after_edit_ignores_obsolete_runtime(monkeypatch):
    from original_studio import engine
    from tests.test_original_studio_backend import _sample_valid_spec
    monkeypatch.setattr("original_studio.models.NOVELS_DIR", app.NOVELS_DIR)
    monkeypatch.setattr(engine, "NOVELS_DIR", app.NOVELS_DIR)
    name = "重建验证"
    spec = _sample_valid_spec()
    spec["meta"]["title"] = name
    engine.save_novel_spec(name, spec)
    engine.save_stage_beats(name, 1, [{"title": "初遇"}])
    prompts = []
    def generate(fn, **kwargs):
        prompts.append(str(fn("")))
        return "旧版事实" if len(prompts) == 1 else "续章"
    def chat(*a, **kwargs):
        return json.dumps({"summary_delta": "旧版摘要" if len(prompts) == 1 else "后续摘要", "facts": [
            {"kind": "event", "value": "旧版事实", "evidence": "旧版事实", "known_by": ["甲"]}]}), "stop"
    monkeypatch.setattr(engine, "generate_text", generate)
    monkeypatch.setattr(engine, "chat", chat)
    engine.StageRunner(name, 1)._run()
    assert app.app.test_client().post("/api/novels/重建验证/chapter/0", json={"content":"改稿后正文"}).status_code == 200
    engine.save_stage_beats(name, 1, [{"title":"初遇"}, {"title":"再见", "summary":"新计划"}])
    engine.StageRunner(name, 1)._run()
    assert len(prompts) == 2
    assert "改稿后正文" in prompts[-1]
    assert "旧版摘要" not in prompts[-1] and "旧版事实" not in prompts[-1]
    assert "新计划" in prompts[-1]
    assert app.FileMemoryStore(engine.get_markdown_path(name)).path.exists()
    state = engine.load_novel_runtime(name)["story_state"]
    assert "旧版摘要" not in state["rolling_summary"]
    assert "后续摘要" in state["rolling_summary"]


def test_three_chapter_window_excludes_obsolete_and_locked_future():
    from tests import generation_samples as s
    from generation_core.timeline import VisibleMaterial
    material = VisibleMaterial(s.STORY, tuple((ref, "现稿") for ref in s.CHAPTERS), None)
    future = [{"summary":"未读来信", "automatic":True, "invalidated_by":[s.LETTER.text]},
              {"summary":"探望故人", "automatic":True},
              {"summary":"窗口之外", "automatic":True}]
    msgs, _ = app.compose(material, "创作", "继续", direction="甲读信", upcoming=future)
    assert "甲读信" in str(msgs) and "探望故人" in str(msgs)
    assert "未读来信" not in str(msgs) and "窗口之外" not in str(msgs)
    future[1]["automatic"] = False
    msgs, _ = app.compose(material, "创作", "继续", direction="甲读信", upcoming=future)
    assert "探望故人" not in str(msgs)
