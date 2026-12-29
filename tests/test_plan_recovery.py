"""正文核对、调整预览、记忆重建与独立分支。"""
import json

import app
import pytest
from original_studio import models
from test_story_plan import studio, post, url


@pytest.fixture
def written(studio, monkeypatch):
    from original_studio import engine
    def fake_chat(messages, **kwargs):
        assert "父女相见" in messages[-1]["content"]
        return json.dumps({
            "evidence": [{"chapter": 1, "text": "阿黎终于找到航线", "goal": "找到航线", "reason": "航线已明确"},
                         {"chapter": 2, "text": "红灯闪了三次", "goal": "红灯", "reason": "灯语"},
                         {"chapter": 2, "text": "伪造的引文", "goal": "父女相见"}],
            "suggestions": [
                dict(id="bridge", chapter=2, text="红灯闪了三次", field="stage_goal",
                     value="根据信号相认", label="信号联络", requires=[]),
                dict(id="hook", chapter=2, text="红灯闪了三次", field="key_events",
                     value="循灯找到线人", label="衔接", requires=["bridge"])],
            "routes": [dict(id="revise", chapter=1, text="阿黎终于找到航线",
                            keep=1, reason="从小船出发重新写", goal="由航线查实灯塔的来历")],
        }, ensure_ascii=False), "stop"
    monkeypatch.setattr(engine, "chat", fake_chat)
    client, spec = studio
    post(client, "approve", 0, spec=spec, confirm=True)
    path = models.get_markdown_path("灯塔")
    meta, _, _ = app.parse_novel(path)
    app.write_novel(path, meta, [
        {"title": "抛锚", "volume": "归航", "content": "阿黎终于找到航线。"},
        {"title": "港口", "volume": "归航", "content": "红灯闪了三次。"},
    ])
    return client, path


def test_review_uses_evidence_and_checks_final_stage(written):
    client, path = written
    result = post(client, "review", 1, stage_index=1).json["data"]
    assert any(e["chapter"] == 2 and "红灯" in e["text"] for e in result["review"]["evidence"])
    assert result["review"]["unknown"]
    assert "父女相见" in result["completion"]["gaps"]
    assert post(client, "complete", 2, confirm=True, open=[]).status_code == 400
    done = post(client, "complete", 2, confirm=True, open=result["completion"]["gaps"])
    assert done.json["data"]["completion"]["completed"]
    assert post(client, "complete", 3, confirm=False).status_code == 400


def test_preview_is_read_only_for_spec_and_guards_content(written):
    client, path = written
    review = post(client, "review", 1, stage_index=1).json["data"]
    preview = post(client, "preview", 2, selected=[], mode="append").json["data"]["preview"]
    assert preview["spec"]["stages"][1]["anchors"]["stage_goal"]
    assert len(models.load_novel_spec("灯塔")["stages"]) == 1
    assert post(client, "accept", 3, token="bad", confirm=True).status_code == 409
    meta, chapters, _ = app.parse_novel(path)
    chapters[0]["content"] = "灯灭了。"
    app.write_novel(path, meta, chapters)
    assert post(client, "accept", 3, token=preview["token"], confirm=True).status_code == 409
    assert client.get(url + "?novel_id=灯塔").json["data"]["stale"]
    assert review["approved"] == models.load_novel_spec("灯塔")


def test_accept_epilogue_assigns_new_final_stage(written):
    client, path = written
    before = path.read_bytes()
    post(client, "review", 1, stage_index=1)
    preview = post(client, "preview", 2, mode="epilogue", selected=[]).json["data"]["preview"]
    accepted = post(client, "accept", 3, token=preview["token"], confirm=True).json["data"]
    assert accepted["final_stage"] == 2
    assert accepted["approved"]["stages"][1]["target_chapters"] == 1
    assert accepted["approved"]["stages"][1]["title"] != "第 2 阶段"
    assert path.read_bytes() == before


def test_review_selective_accept_preserves_final_goal_and_tracks_drift(written):
    client, _ = written
    stages = [
        dict(title="前夜", anchors=dict(stage_goal="候船")),
        dict(title="归航", anchors=dict(stage_goal="寻人", key_events="起锚")),
        dict(title="重逢", anchors=dict(stage_goal="相认", key_events="传信")),
    ]
    spec = models.load_novel_spec("灯塔")
    spec["stages"] = stages
    post(client, "approve", 1, spec=spec, confirm=True)
    result = post(client, "review", 2, stage_index=2).json["data"]
    review = result["review"]
    assert review["next_stage"]["anchors"]["stage_goal"] == "相认"
    assert review["approved"]["climax_vision"] == "父女相见"
    assert post(client, "preview", 3, selected=["hook"]).status_code == 400
    preview = post(client, "preview", 3, selected=["bridge"]).json["data"]["preview"]
    accepted = post(client, "accept", 4, token=preview["token"], confirm=True).json["data"]
    assert accepted["approved"]["stages"][2]["anchors"]["key_events"] == "传信"
    assert "相认" in accepted["approved"]["stages"][2]["anchors"]["stage_goal"]
    assert len(accepted["history"]) == 2
    current = post(client, "review", 5, stage_index=2).json["data"]
    assert current["review"]["drift"] and current["reviews"][0]["accepted"] == ["bridge"]
    assert not current["completion"]["ready"]


def test_old_book_routes_and_copy_are_independent(written):
    client, path = written
    before = path.read_bytes()
    data = post(client, "diagnose", 1).json["data"]
    assert len(data["diagnosis"]["routes"]) == 3
    assert post(client, "fork", 2, title="灯塔", route="adapt", confirm=True).status_code == 409
    fork = post(client, "fork", 2, title="灯塔支线", route="adapt", confirm=True).json["data"]
    assert fork["fork_id"] == "灯塔支线"
    source, chapters, _ = app.parse_novel(path)
    copy, new_chapters, _ = app.parse_novel(models.get_markdown_path("灯塔支线"))
    assert copy["snapshot_book_id"] != source["snapshot_book_id"]
    assert new_chapters == chapters
    assert path.read_bytes() == before
    revised = post(client, "fork", 2, title="回改", route="revise", confirm=True)
    assert revised.status_code == 200
    _, kept, _ = app.parse_novel(models.get_markdown_path("回改"))
    assert kept == chapters[:1] and path.read_bytes() == before


def test_semantic_evidence_must_be_traceable(written, monkeypatch):
    client, path = written
    spec = models.load_novel_spec("灯塔")
    spec["stages"][0]["anchors"]["stage_goal"] = "辨明安全的水路"
    post(client, "approve", 1, spec=spec, confirm=True)
    from original_studio import engine
    def evaluate(messages, **options):
        return json.dumps({"evidence": [
            dict(chapter=1, text="阿黎终于找到航线", goal="辨明安全的水路", reason="主角已经定位航道"),
            dict(chapter=2, text="阿黎终于找到航线", goal="父女相见", reason="章号错误")]}), "stop"
    monkeypatch.setattr(engine, "chat", evaluate)
    data = post(client, "review", 2, stage_index=1).json["data"]
    assert any(e["goal"] == "辨明安全的水路" and e["chapter"] == 1 for e in data["review"]["evidence"])
    assert "父女相见" in data["completion"]["gaps"]
    monkeypatch.setattr(engine, "chat", lambda *a, **kw: ("{}", "length"))
    fallback = post(client, "review", 3, stage_index=1).json["data"]
    assert fallback["review"]["warning"] and "辨明安全的水路" in fallback["review"]["unknown"]


def test_rebuild_retries_without_rewriting_source(written, monkeypatch):
    client, path = written
    before = path.read_bytes()
    calls = []
    def remember(path, meta, chapters, revision, job, provider_id, index):
        assert app.book_busy(path.stem)
        calls.append(index)
        return len(calls) > 1
    monkeypatch.setattr(app, "_remember_chapter", remember)
    result = post(client, "rebuild", 1)
    assert result.status_code == 200
    assert calls == [0, 0, 1] and not app.book_busy("灯塔")
    assert path.read_bytes() == before


def test_manual_memory_requires_verbatim_text_and_never_calls_network(written, monkeypatch):
    client, path = written
    before = path.read_bytes()
    models.save_novel_runtime("灯塔", dict(memory_pending=dict(index=1, title="港口"), status="failed"))
    monkeypatch.setattr(app, "chat", lambda *a, **kw: pytest.fail("手工证据无需模型"))
    assert post(client, "memory", 1, index=1, facts="虚假句子").status_code == 400
    repaired = post(client, "memory", 1, index=1, facts="红灯闪了三次")
    assert repaired.json["data"]["memory_pending"] is None
    assert path.read_bytes() == before


def test_stage_three_to_four_needs_preview_and_explicit_approval(written):
    client, path = written
    spec = models.load_novel_spec("灯塔")
    spec["stages"] = [dict(title="序"), dict(title="过桥"), dict(title="归航", target_chapters=2)]
    post(client, "approve", 1, spec=spec, confirm=True)
    info = post(client, "review", 2, stage_index=3).json["data"]
    assert info["final_stage"] == 3 and info["completion"]["ready"]
    preview = post(client, "preview", 3, mode="append").json["data"]["preview"]
    assert preview["spec"]["stages"][3]["title"]
    assert post(client, "accept", 4, token=preview["token"]).status_code == 400
    result = post(client, "accept", 4, token=preview["token"], confirm=True).json["data"]
    assert result["final_stage"] == 4
    assert result["approved"]["stages"][3]["anchors"]["key_events"]
    assert len(app.parse_novel(path)[1]) == 2


def test_legacy_book_without_spec_forks_without_changing_body(studio, monkeypatch):
    client, _ = studio
    from original_studio import engine
    monkeypatch.setattr(engine, "chat", lambda *a, **kw: ("{}", "length"))
    path = models.get_markdown_path("旧书")
    app.write_novel(path, dict(title="旧书", type="original"), [dict(title="开始", content="远处升起烟火")])
    before = path.read_bytes()
    diagnosis = client.post(url, json=dict(action="diagnose", version=0, novel_id="旧书")).json["data"]
    assert diagnosis["diagnosis"]["warning"]
    branch = client.post(url, json=dict(action="fork", version=diagnosis["version"], novel_id="旧书",
                                        title="新路线", route="adapt", revision=diagnosis["revision"], confirm=True))
    assert branch.status_code == 200
    assert path.read_bytes() == before and not models.get_spec_path("旧书").exists()
    draft = client.get(url + "?novel_id=新路线").json["data"]["draft"]
    assert draft["meta"]["title"] == "新路线"
