"""隔离运行分卷守卫，只使用合成章节和模型替身。"""
import json

import pytest

import app
from generation_core.memory_extract import extract_delta
from tests import generation_samples as sample


def test_one_invalid_fact_keeps_verbatim_evidence():
    services = sample.mock_services()
    fact = {"kind": "event", "value": "甲收到信", "evidence": "甲收到了旧信", "known_by": ["甲"]}
    services.model.return_value = json.dumps({"facts": [
        None, dict(fact, evidence="甲读完信"), fact, dict(fact, kind="clue", action="open")
    ]})
    delta, = extract_delta(sample.FIRST, sample.BODY, services)
    assert delta.status == "complete"
    assert len(delta.facts) == 1
    assert json.loads(delta.facts[0].text)["evidence"] == "甲收到了旧信"
    assert delta.facts[0].known_by == ("甲",)
    services.model.return_value = json.dumps([dict(fact, evidence="甲读完信")])
    failed, = extract_delta(sample.FIRST, sample.BODY, services)
    assert failed.status == "failed"


def test_guard_checks_emotion_and_rewrites_once(monkeypatch):
    from original_studio import chapter_guard as guard
    from original_studio import engine

    plan = {"approved": {"stages": [{"stage_index": 1, "anchors": {"boundary": "止于怀疑"},
                                    "clues": [{"text": "旧信", "earliest": 2}]}]}}
    beats = [{"summary": "告别", "emotion": "含泪"}, {"summary": "旧信"}]
    context = guard.writing_context(plan, 1, beats, 1)
    assert all(t in context for t in ["含泪", "旧信", "止于怀疑", "猜测", "和好"])
    calls = []
    def model(messages, **kw):
        calls.append(messages)
        if "详核" in messages[0]["content"] or "终审" in messages[0]["content"]:
            return json.dumps({"issues": ["冷静退款取代告别", "旧信提前", "家庭纠纷挤占告别主戏"]}), "stop"
        return json.dumps({"facts": [], "suspicions": []}), "stop"
    monkeypatch.setattr(engine, "chat", model)
    rewrites = []
    def rewrite(issues):
        rewrites.append(issues)
        return "甲又一次冷静退款。"
    result = guard.retry_once("甲冷静退款。父母争执了大半夜，甲忙着调停。", context, True, None, rewrite)
    assert len(calls) == 4
    assert rewrites == [["冷静退款取代告别", "旧信提前", "家庭纠纷挤占告别主戏"]]
    assert result["rewrite"] and result["issues"] == rewrites[0]


def test_regular_chapter_reuses_memory(monkeypatch):
    from original_studio import chapter_guard as guard
    from original_studio import engine
    calls = []
    def model(messages, **kw):
        calls.append(messages)
        return json.dumps({"facts": [{"kind": "event", "value": "回家", "evidence": "甲回家"}],
                           "suspicions": []}), "stop"
    monkeypatch.setattr(engine, "chat", model)
    result = guard.retry_once("甲回家。", "过场", False, None, lambda _: pytest.fail("多余重写"))
    assert len(calls) == 1 and result["body"] == "甲回家。"
    assert result["delta"]["facts"][0]["evidence"] == "甲回家"


@pytest.fixture
def studio(monkeypatch):
    from original_studio import engine, models, story_plan
    from tests.test_original_studio_backend import _sample_valid_spec
    monkeypatch.setattr(models, "NOVELS_DIR", app.NOVELS_DIR)
    monkeypatch.setattr(engine, "NOVELS_DIR", app.NOVELS_DIR)
    monkeypatch.setattr(app, "chat", lambda *a, **k: pytest.fail("禁止真实调用"))
    name = "守卫验证"
    spec = _sample_valid_spec()
    spec["meta"]["title"] = name
    spec["stages"][0]["target_chapters"] = 2
    plan = story_plan.load_plan(name)
    story_plan.approve_plan(name, plan, spec)
    story_plan.save_plan(name, plan)
    engine.save_stage_beats(name, 1, [{"title": "一", "summary": "回家"}, {"title": "二", "summary": "告别"}])
    return engine, name, engine.get_markdown_path(name)


def test_long_volume_keeps_generation_within_budget_and_full_review(studio, monkeypatch):
    from original_studio import story_plan
    from tests.test_original_studio_backend import _sample_valid_spec

    engine, _, _ = studio
    name = "长节拍验证"
    spec = _sample_valid_spec()
    spec["meta"]["title"] = name
    spec["stages"][0]["target_chapters"] = 15
    spec["stages"][0]["anchors"]["boundary"] = "止于犹豫"
    plan = story_plan.load_plan(name)
    story_plan.approve_plan(name, plan, spec)
    story_plan.save_plan(name, plan)
    beats = [dict(title=f"试写{i}", summary=f"行动{i}。", focus=f"主戏{i}。",
                  events=["去信亭" * 180 + f"事件{i}。"], emotion="犹豫") for i in range(1, 16)]
    engine.save_stage_beats(name, 1, beats)
    monkeypatch.setattr(engine, "_stage_history", lambda *a, **kw: "历史证据" * 350)
    reviews, prompts = [], []

    def model(messages, **kw):
        if "详核" in messages[0]["content"]:
            reviews.append(messages[-1]["content"])
            return '{"issues":[]}', "stop"
        return json.dumps({"facts": [{"kind": "event", "value": "回家", "evidence": "甲回家"}],
                           "suspicions": []}), "stop"

    def generate(fn, **kw):
        prompts.append(str(fn("")))
        if len(prompts) in (2, 15):
            assert "续写片段" in str(fn("续写片段" * 900))
        return "甲回家。" * 640

    monkeypatch.setattr(engine, "chat", model)
    monkeypatch.setattr(engine, "generate_text", generate)
    runner = engine.StageRunner(name, 1)
    runner._run()
    assert runner.terminal[0] == "stage_complete", str(runner.terminal)
    assert len(prompts) == 15
    assert "事件2。" in prompts[1] and "止于犹豫" in prompts[1] and "甲回家" in prompts[1]
    assert "事件15。" not in prompts[1] and "历史证据" not in prompts[1]
    assert "事件15。" in prompts[-1]
    assert "事件15。" in reviews[0] and "历史证据" in reviews[0]


def test_memory_failure_pauses_after_commit_and_recovers(studio, monkeypatch):
    engine, name, path = studio
    screens = []
    def model(messages, **kw):
        if "详核" in messages[0]["content"] or "终审" in messages[0]["content"]:
            return '{"issues":[]}', "stop"
        screens.append(messages)
        return json.dumps({"facts": [{"kind": "event", "value": "归家", "evidence":
            "错误" if len(screens) <= 2 else "甲回家"}], "suspicions": []}), "stop"
    monkeypatch.setattr(engine, "chat", model)
    monkeypatch.setattr(engine, "generate_text", lambda *a, **kw: "甲回家。")
    runner = engine.StageRunner(name, 1)
    runner._run()
    assert len(screens) == 2
    assert len(app.parse_novel(path)[1]) == 1
    assert engine.load_novel_runtime(name)["memory_pending"]["index"] == 0
    engine.StageRunner(name, 1)._run()
    runtime = engine.load_novel_runtime(name)
    assert not runtime.get("memory_pending")
    assert [c["title"] for c in app.parse_novel(path)[1]] == ["一", "二"]
    assert runtime["status"] == "awaiting_review"


def test_unverified_rewrite_requires_explicit_choice(studio, monkeypatch):
    from original_studio.chapter_guard import choose_draft
    engine, name, path = studio
    def model(messages, **kwargs):
        if "一次合并修复" in messages[-1]["content"]:
            return "甲沉默离开。", "stop"
        return '{"issues":["告别情绪不符"]}', "stop"
    monkeypatch.setattr(engine, "chat", model)
    monkeypatch.setattr(engine, "generate_text", lambda *a, **kw: "甲冷静告别。")
    engine.StageRunner(name, 1)._run()
    assert not app.parse_novel(path)[1]
    pending = engine.load_novel_runtime(name)["pending_drafts"]
    assert pending["rewrite"] == "甲沉默离开。"
    # 旧版只保存待选稿，升级后仍须记住本章已经重写。
    from original_studio.models import validate_runtime
    assert validate_runtime({"pending_drafts": pending})["rewrite_attempts"] == {"1:1": 1}
    with pytest.raises(ValueError):
        choose_draft(name, "rewrite", "stale", pending["version"])
    choose_draft(name, "original", pending["token"], pending["version"])
    assert app.parse_novel(path)[1][0]["content"] == "甲冷静告别。"
    assert engine.load_novel_runtime(name)["rewrite_attempts"] == {"1:1": 1}
    with pytest.raises(ValueError):
        choose_draft(name, "rewrite", pending["token"], pending["version"])



def test_verified_rewrite_commits_and_advances(studio, monkeypatch):
    engine, name, path = studio
    bodies = iter(["甲冷静告别。", "甲回家。"])
    monkeypatch.setattr(engine, "generate_text", lambda *a, **kw: next(bodies))
    def model(messages, **kw):
        content = messages[-1]["content"]
        if "一次合并修复" in content:
            return "甲含泪告别。", "stop"
        if "详核" in messages[0]["content"]:
            return ('{"issues":["情绪不符"]}' if "甲冷静告别。" in content else '{"issues":[]}'), "stop"
        phrase = "甲含泪告别" if "甲含泪告别" in content else "甲回家"
        return json.dumps({"facts": [{"kind": "event", "value": phrase, "evidence": phrase}],
                           "suspicions": []}), "stop"
    monkeypatch.setattr(engine, "chat", model)
    runner = engine.StageRunner(name, 1)
    runner._run()
    assert runner.terminal[0] == "stage_complete", str(runner.terminal)
    assert [c["content"] for c in app.parse_novel(path)[1]] == ["甲含泪告别。", "甲回家。"]
    runtime = engine.load_novel_runtime(name)
    assert not runtime["pending_drafts"]
    assert runtime["rewrite_attempts"] == {"1:1": 1}


@pytest.mark.parametrize("failure", ["timeout", "length", "cancel", "verify", "empty"])
def test_rewrite_request_is_spent_before_dispatch(studio, monkeypatch, failure):
    from original_studio.chapter_guard import choose_draft
    engine, name, path = studio
    runner = engine.StageRunner(name, 1)
    drafts, requests = [], []

    def generate(*args, **kwargs):
        drafts.append(1)
        return "甲冷静告别。"

    def model(messages, **kw):
        if "一次合并修复" in messages[-1]["content"]:
            requests.append(kw["attempts"])
            assert engine.load_novel_runtime(name)["rewrite_attempts"]["1:1"] == 1
            runner.pause()
            runner.resume()
            if failure == "timeout":
                raise TimeoutError()
            if failure == "cancel":
                runner.cancel()
            if failure == "empty":
                return " ", "stop"
            return "甲沉默离开。", "length" if failure == "length" else "stop"
        if requests and failure == "verify":
            raise TimeoutError()
        return '{"issues":["告别情绪不符"]}', "stop"

    monkeypatch.setattr(engine, "chat", model)
    monkeypatch.setattr(engine, "generate_text", generate)
    runner._run()
    engine.StageRunner(name, 1)._run()
    assert drafts == [1] and requests == [1]
    pending = engine.load_novel_runtime(name)["pending_drafts"]
    assert pending["original"] == "甲冷静告别。"
    assert not app.parse_novel(path)[1]
    if failure != "verify":
        with pytest.raises(ValueError):
            choose_draft(name, "rewrite", pending["token"], pending["version"])
    choose_draft(name, "original", pending["token"], pending["version"])
    assert engine.load_novel_runtime(name)["rewrite_attempts"] == {"1:1": 1}
    assert app.parse_novel(path)[1][0]["content"] == "甲冷静告别。"


def test_edit_conflicts_block_new_chapters_and_clear_after_fix(studio, monkeypatch):
    engine, name, path = studio
    def model(messages, **kw):
        if "详核" in messages[0]["content"] or "终审" in messages[0]["content"]:
            blocked = "离开" in messages[-1]["content"]
            return json.dumps({"issues": ["人物缺席，后文仍同场"] if blocked else []}), "stop"
        phrase = "甲离开" if "甲离开" in messages[-1]["content"] else "甲回家"
        return json.dumps({"facts": [{"kind": "event", "value": phrase, "evidence": phrase}],
                           "suspicions": []}), "stop"
    monkeypatch.setattr(engine, "chat", model)
    def generate(fn, **kw):
        assert "当前第1卷" in str(fn(""))
        return "甲回家。"
    monkeypatch.setattr(engine, "generate_text", generate)
    engine.StageRunner(name, 1)._run()
    assert len(app.parse_novel(path)[1]) == 2
    client = app.app.test_client()
    assert client.post(f"/api/novels/{name}/chapter/0", json={"content": "甲离开。"}).status_code == 200
    engine.StageRunner(name, 1)._run()
    runtime = engine.load_novel_runtime(name)
    assert runtime["status"] == "failed"
    assert any("第2章" in i for i in runtime["dependency_conflicts"])
    assert client.post(f"/api/novels/{name}/chapter/0", json={"content": "甲回家。"}).status_code == 200
    engine.StageRunner(name, 1)._run()
    assert engine.load_novel_runtime(name)["status"] == "awaiting_review"
    assert not engine.load_novel_runtime(name)["dependency_conflicts"]


def test_approved_timing_and_checkpoint_cover_whole_stage(studio, monkeypatch):
    engine, name, path = studio
    prompts = []
    def model(messages, **kw):
        prompts.append(messages[-1]["content"])
        if "详核" in messages[0]["content"] or "终审" in messages[0]["content"]:
            return '{"issues":[]}', "stop"
        if "节拍" in messages[0]["content"]:
            return json.dumps({"beats":[{"title":"一", "focus":"回家", "events":["进门"]},
                                        {"title":"二", "emotion":"舍不得"}]}), "stop"
        return json.dumps({"facts": [{"kind":"event", "value":"回家", "evidence":"甲回家", "known_by":["甲"]}],
                           "suspicions":[]}), "stop"
    monkeypatch.setattr(engine, "chat", model)
    bodies = iter(("甲回家。甲看见旧锁。", "甲回家。甲看见旧门。"))
    monkeypatch.setattr(engine, "generate_text", lambda *a, **k: next(bodies))
    beats = engine.generate_stage_beats(name, 1)
    assert beats[0]["events"] == ["进门"] and beats[1]["emotion"] == "舍不得"
    engine.StageRunner(name, 1)._run()
    engine.evaluate_stage_checkpoint(name, 1)
    assert all(key in prompts[-1] for key in ("旧锁", "旧门", "初始规划", "本卷节拍"))



def test_isolated_rewrite_resume_validate_and_publish(studio, monkeypatch, tmp_path):
    from tools import rewrite_studio as tool
    from original_studio import models
    from tests.test_original_studio_backend import _sample_valid_spec
    engine, name, source = studio
    spec = _sample_valid_spec()
    spec["meta"]["title"] = name
    spec["stages"] = [dict(spec["stages"][0], stage_index=i, title=f"卷{i}") for i in range(1, 4)]
    draft = models.save_studio_draft({"spec": spec}, "mock")
    work = tmp_path / "rewrite"
    original = source.read_bytes()
    tool.prepare(name, "mock", draft["updated_at"], work)
    prompts = []
    def model(messages, **kwargs):
        if "详核" in messages[0]["content"] or "终审" in messages[0]["content"]:
            return '{"issues":[]}', "stop"
        if "节拍" in messages[0]["content"]:
            prompts.append(messages[1]["content"])
            stage = len(prompts)
            size = (10, 15, 15)[stage - 1]
            return json.dumps({"beats": [{"title": f"卷{stage}章{i}", "summary": "练习",
                                          "emotion":"平静", "focus":"练习", "events":[], "clues":[]}
                                         for i in range(1, size + 1)]}), "stop"
        return json.dumps({"facts":[{"kind":"event", "value":"练习", "evidence":"练习"}],
                           "suspicions":[]}), "stop"
    bodies = iter([f"练习{i}。" for i in range(40)])
    def generate(fn, **kwargs):
        assert "2500" in str(fn(""))
        return next(bodies)
    monkeypatch.setattr(engine, "chat", model)
    monkeypatch.setattr(engine, "generate_text", generate)
    with pytest.raises(ValueError):
        tool.run(work, publish=True)
    tool.run(work, stop_after=1)
    assert source.read_bytes() == original
    assert len(prompts) == 1
    tool.run(work)
    assert len(prompts) == 3
    assert source.read_bytes() == original
    tool.run(work, publish=True)
    assert len(app.parse_novel(source)[1]) == 40
    assert (work / "backup" / source.name).read_bytes() == original

