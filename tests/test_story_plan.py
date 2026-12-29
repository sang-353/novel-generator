"""规划审批、卷节拍约束、旧接口兼容。"""
from copy import deepcopy

import pytest

import app
from original_studio import models


@pytest.fixture
def studio(monkeypatch):
    monkeypatch.setattr(models, "NOVELS_DIR", app.NOVELS_DIR)
    spec = {
        "meta": {"title": "灯塔", "genre": "悬疑", "target_total_words": 3000,
                 "target_words_per_chapter": 1000},
        "ideation": {"logline": "寻找父亲", "theme": "信任", "subplot_boundary": "不涉及商战"},
        "protagonist": {"name": "阿黎"}, "ending": {"climax_vision": "父女相见"},
        "stages": [{"title": "归航", "target_chapters": 2,
                    "anchors": {"stage_goal": "找到航线", "relationships": "结盟", "key_events": "起锚"},
                    "clues": [{"text": "红灯", "earliest": 2}]}],
    }
    models.save_novel_spec("灯塔", spec)
    with app.app.test_client() as client:
        yield client, spec


url = "/api/novel/original/plan"


def post(client, action, version, **fields):
    return client.post(url, json=dict(novel_id="灯塔", action=action, version=version, **fields))


def test_draft_approval_version_and_legacy_guard(studio):
    client, spec = studio
    assert client.get(url + "?novel_id=灯塔").json["data"]["approved"] is None
    assert not (app.NOVELS_DIR / "灯塔.plan.json").exists()
    draft = post(client, "draft", 0, spec=spec).json["data"]
    assert draft["approved"] is None
    assert draft["progress"]["compact"] < draft["progress"]["expanded"]
    assert post(client, "approve", 1).status_code == 400
    assert post(client, "approve", 0, confirm=True).status_code == 409
    approved = post(client, "approve", 1, confirm=True).json["data"]
    assert approved["approved"]["ideation"]["subplot_boundary"] == "不涉及商战"
    assert approved["approved"]["stages"][0]["anchors"]["relationships"] == "结盟"
    assert client.put("/api/novel/original/spec", json={"novel_id": "灯塔", "spec": spec}).status_code == 409
    changed = deepcopy(spec)
    changed["ideation"]["theme"] = "勇气"
    data = post(client, "approve", 2, spec=changed, confirm=True).json["data"]
    assert data["initial"]["ideation"]["theme"] == "信任"
    assert data["history"][-1]["spec"] == approved["approved"]


def test_beat_timing_and_runtime_preservation(studio):
    client, spec = studio
    assert post(client, "approve", 0, spec=spec, confirm=True).status_code == 200
    from original_studio.story_plan import validate_beats
    with pytest.raises(ValueError, match="提前"):
        validate_beats("灯塔", 1, [{"summary": "红灯"}, {"summary": "启航"}])
    with pytest.raises(ValueError, match="遗漏"):
        validate_beats("灯塔", 1, [{"summary": "回家"}, {"summary": "启航"}])
    beats = [{"focus": "寻找", "events": ["开门"]}, {"clues": ["红灯"], "emotion": "释然"}]
    validate_beats("灯塔", 1, beats)
    runtime = models.validate_runtime({"pending_drafts": {"token": "a"}, "memory_pending": {"index": 0},
                                       "dependency_conflicts": ["旧卷"], "current_stage_beats": beats})
    assert runtime["current_stage_beats"][0]["events"] == ["开门"]
    assert runtime["pending_drafts"]["token"] == "a"
    assert runtime["dependency_conflicts"] == ["旧卷"]
    assert runtime["memory_pending"]["index"] == 0


def test_boundary_and_tenth_chapter_timing(studio):
    client, spec = studio
    stage = spec["stages"][0]
    stage.update(target_chapters=10, clues=[dict(text="回头是岸", earliest=10)])
    stage["anchors"]["boundary"] = "只起疑，不能调查"
    assert post(client, "approve", 0, spec=spec, confirm=True).status_code == 200
    beats = [{"title": str(i), "summary": "仅仅起疑"} for i in range(1, 11)]
    beats[-1]["summary"] = "回头是岸"
    payload = dict(novel_id="灯塔", stage_index=1, action="save", beats=beats, version=1, confirm=True)
    endpoint = "/api/novel/original/stage/beats"
    beats[6]["events"] = ["展开调查"]
    assert client.post(endpoint, json=payload).status_code == 400
    beats[6]["events"] = ["回头是岸"]
    assert client.post(endpoint, json=payload).status_code == 400
    beats[6]["events"] = []
    payload["version"] = 0
    assert client.post(endpoint, json=payload).status_code == 409
    payload["version"] = 1
    assert client.post(endpoint, json=payload).status_code == 200


def test_two_hundred_thousand_words_is_not_a_cutoff(studio):
    _, spec = studio
    from original_studio.story_plan import progress
    spec["meta"]["target_total_words"] = 200000
    chapters = [dict(content="找到航线", volume="归航")]
    estimates = progress(models.validate_spec(spec), chapters, 200050, {})
    assert estimates["remaining_chapters"] == 1
    assert estimates["projected_words"] == 400100
    assert estimates["remaining_words"] == 0
    assert estimates["fulfilled"] == ["找到航线"]


def test_plan_follows_book_and_blocks_identity_mismatch(studio):
    client, spec = studio
    assert post(client, "approve", 0, spec=spec, confirm=True).status_code == 200
    source = models.get_markdown_path("灯塔")
    target = models.get_markdown_path("旧港")
    app._move_novel_bundle(source, target, "旧港")
    moved = client.get(url + "?novel_id=旧港").json["data"]
    assert moved["approved"]["meta"]["title"] == "旧港"
    assert moved["initial"]["meta"]["title"] == "灯塔"
    app.write_novel(target, {"title": "另一部作品"}, [])
    assert client.get(url + "?novel_id=旧港").status_code == 409
