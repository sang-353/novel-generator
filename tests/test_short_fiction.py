"""试写只使用合成故事与假模型。"""
import json
from unittest.mock import Mock

import pytest

import app
from original_studio import short_fiction as studio


@pytest.fixture
def writer(monkeypatch):
    model = Mock()
    monkeypatch.setattr(studio, "get_provider", lambda: {"api_key": "mock"})
    monkeypatch.setattr(studio, "chat", model)
    with app.app.test_client() as client:
        yield client, model


def post(client, **values):
    body = dict(action="plan", goal=10000, hook="楼下的钟倒着走。", end="修钟人偷走了一天。")
    return client.post("/api/novel/original/short", json={**body, **values})


@pytest.mark.parametrize("goal,size", [(10000, 4), (12001, 5), (100000, 34)])
def test_plan_exact_size(writer, goal, size):
    client, model = writer
    beats = [f"行动{i}" for i in range(size)]
    model.return_value = (json.dumps({"beats": beats}), "stop")
    response = post(client, goal=goal)
    assert response.status_code == 200
    assert response.json == {"beats": beats}
    assert model.call_args.kwargs["json_mode"]
    assert json.loads(model.call_args.args[0][1]["content"])["chapters"] == size


@pytest.mark.parametrize("invalid", [
    {"goal": 9999}, {"goal": 100001}, {"goal": True}, {"goal": 10000.5},
    {"hook": " "}, {"action": "publish"}, {"title": []}, {"action": "write", "index": 4},
    {"action": "write", "index": 1, "beats": ["短"]},
    {"action": "write", "index": 0, "beats": ["", "甲", "乙", "丙"]},
])
def test_invalid_request_never_calls_model(writer, invalid):
    client, model = writer
    assert post(client, **invalid).status_code == 400
    model.assert_not_called()


def test_only_writes_a_candidate(writer):
    client, model = writer
    model.return_value = ("  门后传来钟声。  ", "stop")
    response = post(client, action="write", beats=["开", "进", "转", "合"], index=3, tail="他推开门。")
    assert response.json == {"text": "门后传来钟声。"}
    messages = model.call_args.args[0]
    assert not model.call_args.kwargs["json_mode"]
    assert "兑现结局" in messages[0]["content"]
    assert json.loads(messages[1]["content"])["tail"] == "他推开门。"
    assert not list(app.NOVELS_DIR.glob("*.md"))
    assert not list(app.NOVELS_DIR.glob("*.json"))


@pytest.mark.parametrize("reply", ["", "不完整", "[]", '{"beats":["一"]}', '{"beats":[1,2,3,4]}'])
def test_bad_model_output(writer, reply):
    client, model = writer
    model.return_value = (reply, "stop")
    assert post(client).status_code == 502


def test_no_credentials_or_provider_detail_leak(writer, monkeypatch):
    client, model = writer
    model.side_effect = RuntimeError("sensitive detail")
    result = post(client)
    assert result.status_code == 502
    assert "sensitive detail" not in result.json["error"]
    monkeypatch.setattr(studio, "get_provider", lambda: {})
    assert post(client).status_code == 400
    assert model.call_count == 1
