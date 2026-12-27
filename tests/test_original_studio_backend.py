"""Unit and integration tests for Original Novel Studio backend modules (Greenfield v2.0)."""

import json
from unittest.mock import patch

import pytest

from app import app
from original_studio.engine import (
    apply_checkpoint_writeback,
    deduce_creative_pipeline,
    evaluate_stage_checkpoint,
    generate_stage_beats,
    refine_spec_field,
)
from original_studio.models import (
    apply_locked_fields,
    default_runtime,
    get_markdown_path,
    get_runtime_path,
    get_spec_path,
    init_novel_three_layers,
    load_novel_runtime,
    load_novel_spec,
    save_novel_runtime,
    save_novel_spec,
    validate_runtime,
    validate_spec,
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """配置隔离临时目录与测试 client。"""
    monkeypatch.setattr("app.NOVELS_DIR", tmp_path)
    monkeypatch.setattr("original_studio.models.NOVELS_DIR", tmp_path)
    monkeypatch.setattr("original_studio.engine.NOVELS_DIR", tmp_path)
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def _sample_valid_spec():
    return {
        "schema_version": "2.0.0",
        "locked_fields": ["protagonist.name"],
        "meta": {
            "title": "微醺心跳定律",
            "genre": "都市言情·甜宠",
            "selected_trope": "合租屋里的猫咪与合约情侣",
            "target_total_words": 150000,
            "target_stages_count": 4,
            "target_words_per_chapter": 2500,
        },
        "ideation": {
            "logline": "傲娇调酒师与失眠插画师的合租日常，契约恋爱假戏真做。",
            "hook": "猫咪误吞定情信物引发的同居契约",
            "reader_expectation": "高甜无虐、极致推拉、暧昧爆表",
            "theme": "在不确定的都市中，找到彼此治愈的安全感",
            "tone": "第三人称限制视角，轻快温馨细腻",
        },
        "worldview": {
            "background": "现代海滨城市，充满烟火气的梧桐老街与精酿清吧",
            "special_rules": "合租守则十二条：禁止在走廊越界、公区轮流喂猫",
            "taboos": "严禁对合约恋爱动真感情",
        },
        "protagonist": {
            "id": "char_protagonist",
            "name": "林眠",
            "role": "自由插画师",
            "want": "拥有一间带天窗的独立画室并按期办展",
            "need": "克服童年被遗弃阴影，学会信任他人",
            "flaw": "遇事习惯缩进壳里，极度害怕麻烦别人",
            "arc": "从敏感防备到勇敢向男主敞开心扉",
        },
        "characters": [
            {
                "id": "char_male_lead",
                "name": "陆沉舟",
                "relation_type": "cp_love",
                "role_desc": "深藏不露的清吧调酒老板",
                "bond_or_conflict": "表面冷硬毒舌，实则默默守护女主",
            }
        ],
        "ending": {
            "climax_vision": "初雪之夜的露天艺术展，男主以定制特调公开告白",
            "core_dilemma": "女主面临出国深造与留在身边的双向抉择",
            "ultimate_cost": "男主放下家族酒庄执念，共同开启独立工作室",
            "resolution_tone": "极尽浪漫温馨与微醺释然",
        },
        "stages": [
            {
                "stage_index": 1,
                "title": "第 1 卷：屋檐下的冰块与野猫",
                "expected_chapters": 6,
                "anchors": {
                    "stage_goal": "建立合租默契，签署同居契约",
                    "main_obstacle": "作息完全颠倒引发的生活习惯碰撞",
                    "climax_hook": "暴雨夜猫咪生病，两人在急诊室第一次坦诚身世",
                    "transition_springboard": "假扮男女朋友应付双方家长的考验",
                },
            }
        ],
    }


def test_spec_model_validation_and_storage(client):
    """测试 CreativeSpec 模型校验、三层文件落盘与锁定字段保护。"""
    spec = _sample_valid_spec()
    validated = validate_spec(spec)
    assert validated["meta"]["title"] == "微醺心跳定律"
    assert validated["protagonist"]["name"] == "林眠"

    # 必填缺失校验
    bad_spec = spec.copy()
    bad_spec["meta"] = {}
    with pytest.raises(ValueError):
        validate_spec(bad_spec)

    # 存储与读取
    novel_id = "sweet_love_001"
    save_novel_spec(novel_id, validated)
    loaded = load_novel_spec(novel_id)
    assert loaded is not None
    assert loaded["meta"]["title"] == "微醺心跳定律"

    # 锁定字段保护测试
    new_spec = _sample_valid_spec()
    new_spec["protagonist"]["name"] = "覆盖名字"
    preserved = apply_locked_fields(loaded, new_spec, locked_fields=["protagonist.name"])
    assert preserved["protagonist"]["name"] == "林眠", "已锁定的主角姓名不应被新推演覆盖"


def test_runtime_model_and_three_layers_init(client):
    """测试 Runtime 状态机校验与三层存储初始化。"""
    spec = _sample_valid_spec()
    runtime = default_runtime()
    assert runtime["status"] == "idle"

    # 校验合法性
    v_rt = validate_runtime(runtime)
    assert v_rt["status"] == "idle"

    # 初始化三层落盘
    novel_id = "test_three_layers"
    spec_p, runtime_p, md_p = init_novel_three_layers(novel_id, spec["meta"]["title"], spec, runtime)
    assert spec_p.exists()
    assert runtime_p.exists()
    assert md_p.exists()

    # 读取验证
    loaded_spec = load_novel_spec(novel_id)
    loaded_rt = load_novel_runtime(novel_id)
    assert loaded_spec["meta"]["title"] == "微醺心跳定律"
    assert loaded_rt["status"] == "idle"


def test_api_spec_crud(client):
    """测试 GET/PUT /api/novel/original/spec 接口。"""
    spec = _sample_valid_spec()
    novel_id = "api_spec_novel"

    # 1. 初始未保存时查询应返回 404
    r_get = client.get(f"/api/novel/original/spec?novel_id={novel_id}")
    assert r_get.status_code == 404

    # 2. 保存合规 spec
    r_put = client.put("/api/novel/original/spec", json={"novel_id": novel_id, "spec": spec})
    assert r_put.status_code == 200
    assert r_put.get_json()["code"] == 200

    # 3. 再次查询
    r_get2 = client.get(f"/api/novel/original/spec?novel_id={novel_id}")
    assert r_get2.status_code == 200
    assert r_get2.get_json()["data"]["spec"]["meta"]["title"] == "微醺心跳定律"

    # 4. 提交畸形 spec 校验应返回 400
    r_bad = client.put("/api/novel/original/spec", json={"novel_id": novel_id, "spec": {"meta": {}}})
    assert r_bad.status_code == 400


def test_api_refine_field_zero_disk_mutation(client, tmp_path):
    """测试 POST /api/novel/original/refine-field 字段级润色重写，并断言其具备 0 磁盘写盘副作用。"""
    files_before = set(tmp_path.glob("*"))

    mock_resp = "极度缺乏安全感引发的偏执防御；童年因信任孤儿院同伴导致义肢被剥夺。"
    with patch("original_studio.engine.chat", return_value=(mock_resp, "stop")):
        # 1. 重写模式
        payload_rewrite = {
            "novel_id": "none_exist_book",
            "field_path": "protagonist.flaw",
            "mode": "rewrite",
            "current_value": "过于自负",
            "user_hint": "加入孤儿院创伤",
            "spec_context": {"meta": {"title": "赛博道祖", "genre": "科幻修真"}},
        }
        res = client.post("/api/novel/original/refine-field", json=payload_rewrite)
        assert res.status_code == 200
        d = res.get_json()["data"]
        assert d["field_path"] == "protagonist.flaw"
        assert len(d["candidates"]) == 1
        assert "孤儿院" in d["candidates"][0]

        # 2. 润色模式（空内容应返回 400）
        res_empty = client.post("/api/novel/original/refine-field", json={
            "field_path": "protagonist.flaw",
            "mode": "polish",
            "current_value": "",
        })
        assert res_empty.status_code == 400

    # 铁律断言：执行字段级精修前后，磁盘文件数量与内容严禁发生任何变化
    files_after = set(tmp_path.glob("*"))
    assert files_before == files_after, "refine-field 必须为纯内存计算，严禁产生磁盘写盘副作用"


def test_api_deduce_endpoint(client):
    """测试 POST /api/novel/original/deduce 链式推演接口。"""
    fake_ideation = json.dumps({"logline": "一句话推演梗概", "hook": "爽点", "theme": "立意"})
    fake_world = json.dumps({"worldview": {"background": "背景"}, "protagonist": {"name": "推演主角", "want": "成仙"}})
    fake_ending = json.dumps({"climax_vision": "决胜高潮", "core_dilemma": "选择"})
    fake_stages = json.dumps({"stages": [{"stage_index": 1, "title": "第一卷", "anchors": {"stage_goal": "走出新手村"}}]})

    chat_responses = [
        (fake_ideation, "stop"),
        (fake_world, "stop"),
        (fake_ending, "stop"),
        (fake_stages, "stop"),
    ]

    with patch("original_studio.engine.chat", side_effect=chat_responses):
        res = client.post("/api/novel/original/deduce", json={
            "title": "赛博剑仙",
            "genre": "科幻修仙",
            "user_pitch": "现代九龙城寨里的剑修",
        })
        assert res.status_code == 200
        spec = res.get_json()["data"]
        assert spec["meta"]["title"] == "赛博剑仙"
        assert spec["protagonist"]["name"] == "推演主角"
        assert len(spec["stages"]) == 1


def test_api_stage_beats_lifecycle(client):
    """测试 POST /api/novel/original/stage/beats 节拍表推导与保存。"""
    spec = _sample_valid_spec()
    novel_id = "beats_test_novel"
    save_novel_spec(novel_id, spec)

    fake_beats_json = json.dumps({
        "beats": [
            {"chapter_offset": 1, "title": "第1章 不速之客", "beat_type": "setup", "summary": "相遇"},
            {"chapter_offset": 2, "title": "第2章 合约达成", "beat_type": "climax", "summary": "立约"},
        ]
    })

    with patch("original_studio.engine.chat", return_value=(fake_beats_json, "stop")):
        # 1. 生成节拍表
        r_gen = client.post("/api/novel/original/stage/beats", json={
            "novel_id": novel_id,
            "stage_index": 1,
            "action": "generate",
        })
        assert r_gen.status_code == 200
        beats = r_gen.get_json()["data"]["beats"]
        assert len(beats) == 2
        assert beats[0]["title"] == "第1章 不速之客"

        # 2. 作者手动编辑后保存
        beats[0]["title"] = "第1章 盛夏的骤雨"
        r_save = client.post("/api/novel/original/stage/beats", json={
            "novel_id": novel_id,
            "stage_index": 1,
            "action": "save",
            "beats": beats,
        })
        assert r_save.status_code == 200
        rt = load_novel_runtime(novel_id)
        assert rt["current_stage_beats"][0]["title"] == "第1章 盛夏的骤雨"


def test_api_stage_checkpoint_evaluate_and_writeback(client):
    """测试 POST /api/novel/original/stage/checkpoint 阶段偏差复盘与大纲回写。"""
    spec = _sample_valid_spec()
    novel_id = "checkpoint_novel"
    save_novel_spec(novel_id, spec)

    fake_report = json.dumps({
        "goal_achievement_pct": 95,
        "deviation_summary": "达成阶段高潮，男女主感情提前升温",
        "character_growth_notes": "女主更加信任男主",
    })

    with patch("original_studio.engine.chat", return_value=(fake_report, "stop")):
        # 1. 评估复盘
        r_eval = client.post("/api/novel/original/stage/checkpoint", json={
            "novel_id": novel_id,
            "stage_index": 1,
            "action": "evaluate",
        })
        assert r_eval.status_code == 200
        d = r_eval.get_json()["data"]
        assert d["goal_achievement_pct"] == 95

        # 2. 确认采纳回写
        new_stages = spec["stages"] + [{
            "stage_index": 2,
            "title": "第 2 卷：试探与蜜意",
            "expected_chapters": 6,
            "anchors": {
                "stage_goal": "假扮情侣进入社交圈",
                "main_obstacle": "情敌出现",
                "climax_hook": "酒会亲吻",
                "transition_springboard": "合约秘密险些曝光",
            },
        }]
        r_writeback = client.post("/api/novel/original/stage/checkpoint", json={
            "novel_id": novel_id,
            "stage_index": 1,
            "action": "accept_and_writeback",
            "spec_modifications": {"stages": new_stages},
        })
        assert r_writeback.status_code == 200
        updated_spec = load_novel_spec(novel_id)
        assert len(updated_spec["stages"]) == 2
        rt = load_novel_runtime(novel_id)
        assert rt["current_stage_index"] == 2
        assert rt["status"] == "idle"


def test_stage_runner_preserves_generated_beats_and_story_state(client):
    """P1: StageRunner 自动生成节拍并写作时，不得用旧 runtime 副本把节拍或滚动状态覆盖写空。"""
    from original_studio.engine import StageRunner

    novel_id = "节拍状态保留测试"
    spec = _sample_valid_spec()
    spec["meta"]["title"] = novel_id
    save_novel_spec(novel_id, spec)
    save_novel_runtime(novel_id, default_runtime())

    fake_beats = json.dumps({
        "beats": [
            {"chapter_offset": 1, "title": "初遇风波", "beat_type": "setup", "summary": "合租开端", "planted_clues": ["旧怀表"]},
            {"chapter_offset": 2, "title": "暗流涌动", "beat_type": "climax", "summary": "身份初露", "planted_clues": ["密码本"]},
        ]
    }, ensure_ascii=False)
    fake_delta_1 = json.dumps({
        "summary_delta": "第一章完成：两人达成合租协议。",
        "character_updates": [{"name": "陆承舟", "current_status": "书房调香", "relationship": "初识"}],
        "new_clues": ["旧怀表刻字"],
        "resolved_clues": [],
    }, ensure_ascii=False)
    fake_delta_2 = json.dumps({
        "summary_delta": "第二章完成：发现密码本线索。",
        "character_updates": [{"name": "姜幼柠", "current_status": "画室写生", "relationship": "升温"}],
        "new_clues": ["密码本编号"],
        "resolved_clues": [],
    }, ensure_ascii=False)

    runner = StageRunner(novel_id, stage_index=1)
    with patch("original_studio.engine.chat", side_effect=[(fake_beats, "stop"), (fake_delta_1, "stop"), (fake_delta_2, "stop")]), \
         patch("original_studio.engine.generate_text", side_effect=["第一章正文内容。", "第二章正文内容。"]):
        runner._run()

    rt = load_novel_runtime(novel_id)
    assert rt["status"] == "awaiting_review"
    assert rt["active_job"] is None
    assert len(rt["current_stage_beats"]) == 2
    assert all(b.get("is_generated") is True for b in rt["current_stage_beats"])
    assert "第一章完成" in rt["story_state"]["rolling_summary"]
    assert "第二章完成" in rt["story_state"]["rolling_summary"]
    assert "陆承舟" in rt["story_state"]["characters_ledger"]
    assert len(rt["story_state"]["clues_ledger"]) == 2


def test_runner_full_queue_keeps_terminal_without_blocking(client):
    import threading
    from original_studio.engine import StageRunner
    runner = StageRunner("FullQueue", 1)
    for i in range(runner.event_queue.maxsize):
        runner.emit("token", {"token": "a"})
    worker = threading.Thread(target=runner.emit, args=("stage_complete", {}), daemon=True)
    worker.start()
    worker.join(timeout=1)
    try:
        assert not worker.is_alive()
    finally:
        runner.event_queue.get_nowait()
        worker.join(timeout=1)
    assert "stage_complete" in [kind for kind, _ in runner.event_queue.queue]


def test_runner_busy_and_start_failure_do_not_leak(client):
    import app as backend
    from original_studio import engine
    assert backend.acquire_book("BusyRunner", "owner")
    try:
        with pytest.raises(RuntimeError):
            engine.start_stage_generation("BusyRunner", 1)
        assert backend.book_busy("BusyRunner")
        assert not any(r.novel_id == "BusyRunner" for r in engine.ACTIVE_RUNNERS.values())
    finally:
        backend.release_book("BusyRunner", "owner")
    with patch.object(engine.StageRunner, "start", side_effect=RuntimeError("no thread")):
        with pytest.raises(RuntimeError):
            engine.start_stage_generation("NoThread", 1)
    assert not backend.book_busy("NoThread")
    assert not any(r.novel_id == "NoThread" for r in engine.ACTIVE_RUNNERS.values())


def test_stage_switch_and_interrupted_commit(client):
    import app as backend
    from original_studio import engine
    name = "VolumeProbe"
    spec = _sample_valid_spec()
    spec["stages"].append({**spec["stages"][0], "stage_index": 2, "title": "V2"})
    save_novel_spec(name, spec)
    for stage in (2, 1):
        response = client.post("/api/novel/original/stage/beats", json={
            "novel_id": name, "stage_index": stage, "action": "save",
            "beats": [{"title": f"beat-{stage}", "chapter_offset": 1}],
        })
        assert response.status_code == 200
    failed = False

    def fail_once(novel_id, runtime):
        nonlocal failed
        if not failed and get_markdown_path(name).exists() and backend.parse_novel(get_markdown_path(name))[1]:
            failed = True
            raise OSError("interrupted after chapter commit")
        return save_novel_runtime(novel_id, runtime)

    with patch.object(engine, "generate_text", return_value="generated") as generate, \
         patch.object(engine, "chat", return_value=('{"summary_delta":"ok"}', "stop")), \
         patch.object(engine, "save_novel_runtime", side_effect=fail_once):
        engine.StageRunner(name, 2)._run()
        assert failed and load_novel_runtime(name)["status"] == "failed"
        engine.StageRunner(name, 2)._run()
        chapters = backend.parse_novel(get_markdown_path(name))[1]
        assert [(c["title"], c["volume"]) for c in chapters] == [("beat-2", "V2")]
        assert generate.call_count == 1
        assert load_novel_runtime(name)["current_stage_beats"][0]["is_generated"]
        engine.StageRunner(name, 1)._run()
        assert [c["title"] for c in backend.parse_novel(get_markdown_path(name))[1]] == ["beat-2", "beat-1"]


def test_cancel_during_last_stage_chapter(client):
    import app as backend
    from original_studio import engine
    name = "CancelLast"
    save_novel_spec(name, _sample_valid_spec())
    save_novel_runtime(name, dict(default_runtime(), current_stage_beats=[{"title": "A"}]))
    runner = engine.StageRunner(name, 1)

    def cancel(*args, **kwargs):
        runner.cancel()
        return "must not commit"

    with patch.object(engine, "generate_text", side_effect=cancel), patch.object(engine, "chat", return_value=("{}", "stop")):
        runner._run()
    assert backend.parse_novel(get_markdown_path(name))[1] == []
    assert load_novel_runtime(name)["status"] == "idle"
    assert not backend.book_busy(name)


@pytest.mark.parametrize("mode", ["rewrite", "continuation"])
def test_cancel_before_book_commit(client, mode):
    import app as backend
    name = "CancelBook"
    path = get_markdown_path(name)
    backend.write_novel(path, {"style_profile": {"test": True}}, [{"title": "A", "content": "old"}])
    job = backend.new_job(mode, 1, name)

    def cancel(*args, **kwargs):
        assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 200
        return "new"

    with patch.object(backend, "generate_text", side_effect=cancel):
        backend.run_job_safe(job, {"mode": mode, "novel_name": name, "chapter_index": 0})
    assert job["status"] == "cancelled"
    assert [c["content"] for c in backend.parse_novel(path)[1]] == ["old"]


def test_stream_cancel_propagates_and_closes(client):
    import app as backend
    with patch("app.requests.post") as post:
        response = post.return_value
        response.status_code = 200
        response.iter_lines.return_value = [b'data: {"choices":[{"delta":{"content":"x"}}]}']
        def abort(token):
            raise backend.JobCancelledError()
        with pytest.raises(backend.JobCancelledError):
            backend.chat([], provider=dict(backend.DEFAULT_PROVIDER, api_key="mock"), stream=True, on_chunk=abort)
        response.close.assert_called_once()


def test_checkpoint_requires_changes_and_preserves_next_beats(client):
    from original_studio.engine import save_stage_beats
    name = "checkpoint_patch"
    spec = _sample_valid_spec()
    spec["stages"].append(dict(spec["stages"][0], stage_index=2, title="second"))
    save_novel_spec(name, spec)
    save_stage_beats(name, 2, [{"title": "reserved"}])
    save_stage_beats(name, 1, [{"title": "current"}])
    payload = {"novel_id": name, "stage_index": 1, "action": "accept_and_writeback"}
    url = "/api/novel/original/stage/checkpoint"
    assert client.post(url, json=payload).status_code == 400
    assert load_novel_runtime(name)["current_stage_index"] == 1
    spec["stages"][1]["anchors"] = {"stage_goal": "adjusted"}
    payload["spec_modifications"] = {"stages": spec["stages"]}
    assert client.post(url, json=payload).status_code == 200
    assert load_novel_spec(name)["stages"][1]["anchors"]["stage_goal"] == "adjusted"
    assert load_novel_runtime(name)["current_stage_beats"][0]["title"] == "reserved"


def test_late_stream_replays_terminal_status(client):
    from original_studio import engine
    with patch.dict(engine._STAGE_RESULTS, {"late": {"job_id": "late", "novel_id": "late",
                    "status": "awaiting_review", "stage_index": 1, "is_active": False}}):
        res = client.get("/api/novel/original/stage/stream/late")
        assert res.status_code == 200
        assert "event: stage_complete" in res.get_data(as_text=True)


def test_replan_preserves_finished_beat(client):
    name = "plan-probe"
    save_novel_runtime(name, {"current_stage_index": 1, "current_stage_beats": [
        {"title": "done", "is_generated": True, "global_chapter_idx": 7, "summary": "locked"},
        {"title": "before"},
    ]})
    result = client.post("/api/novel/original/stage/beats", json={
        "novel_id": name, "stage_index": 1, "action": "save",
        "beats": [{"title": "changed"}, {"title": "after", "is_generated": True}]})
    assert result.status_code == 200
    saved = load_novel_runtime(name)["current_stage_beats"]
    assert result.get_json()["data"]["beats"] == saved
    assert [(b["title"], b["is_generated"]) for b in saved] == [("done", True), ("after", False)]
    assert saved[0]["global_chapter_idx"] == 7 and saved[0]["summary"] == "locked"


def test_stage_headings_reject_user_lines_and_fold_generated_lines(client):
    name = "BeatHead"
    spec = _sample_valid_spec()
    save_novel_spec(name, spec)
    with patch("original_studio.engine.chat", return_value=(json.dumps({
            "beats": [{"title": "A\n# B"}]}), "stop")):
        beats = generate_stage_beats(name, 1)
    assert beats[0]["title"] == "A # B"
    assert load_novel_runtime(name)["current_stage_beats"][0]["title"] == "A # B"
    res = client.post("/api/novel/original/stage/beats", json={
        "novel_id": name, "action": "save", "beats": [{"title": "A\n# B"}]})
    assert res.status_code == 400
    assert load_novel_runtime(name)["current_stage_beats"][0]["title"] == "A # B"


def test_spec_rejects_multiline_volume(client):
    spec = _sample_valid_spec()
    spec["stages"][0]["title"] = "V\r\n# A"
    res = client.put("/api/novel/original/spec", json={"novel_id": "VProbe", "spec": spec})
    assert res.status_code == 400
    assert not load_novel_spec("VProbe")


def test_stage_links_follow_reorder_delete_restore(client):
    from original_studio import engine
    name = "Linked"
    save_novel_spec(name, _sample_valid_spec())
    engine.save_stage_beats(name, 1, [{"title":"A"},{"title":"B"}])
    with patch.object(engine, "generate_text", return_value="sample"), patch.object(
            engine, "chat", return_value=("{}", "stop")):
        engine.StageRunner(name, 1)._run()
    def first():
        return load_novel_runtime(name)["current_stage_beats"][0]
    url = "/api/novels/" + name
    original = client.get(url + "?toc=1").json["chapters"][0]["chapter_id"]
    assert first()["chapter_id"] == original
    assert client.post(url + "/reorder-chapters", json={"order":[1,0]}).status_code == 200
    assert first()["global_chapter_idx"] == 2
    assert client.post(url + "/chapters/delete", json={"index":1}).status_code == 200
    assert first()["deleted"] and first()["chapter_id"] == original
    with patch.object(engine, "generate_text") as generate:
        engine.StageRunner(name, 1)._run()
        generate.assert_not_called()
    assert load_novel_runtime(name)["status"] == "failed"
    file = client.get("/api/trash/chapters").json[0]["file"]
    assert client.post("/api/trash/chapters/"+file+"/restore").status_code == 200
    assert not first()["deleted"] and first()["chapter_id"] == original


@pytest.mark.parametrize("raw", [b"{", b"[]", b'{"status":"broken"}', b'{"beats_by_stage":{"1":"bad"}}', b'{"current_stage_beats":[42]}'])
def test_runtime_corruption_is_not_reset(client, raw):
    from original_studio.models import get_runtime_path
    name = "RuntimeGuard"
    save_novel_spec(name, _sample_valid_spec())
    path = get_runtime_path(name)
    path.write_bytes(raw)
    r = client.post("/api/novel/original/stage/beats", json={
        "action":"save", "stage_index":1, "novel_id":name, "beats":[{"title":"after"}]})
    assert r.status_code == 409
    assert path.read_bytes() == raw
    assert client.post("/api/novel/original/stage/start", json={"novel_id":name}).status_code == 409
    assert path.read_bytes() == raw


def test_expected_chapters_optional_and_auto_beats_dynamic(client):
    """A2: 缺失 expected_chapters 不得回退 8；自动模式提示词不发固定章数命令且无 4~16 夹值。"""
    spec = _sample_valid_spec()
    spec["stages"][0]["expected_chapters"] = None
    spec["stages"].append({
        "stage_index": 2,
        "title": "第 2 卷：字符串预估",
        "expected_chapters": "12",
        "anchors": {"stage_goal": "g2"},
    })
    validated = validate_spec(spec)
    assert validated["stages"][0]["expected_chapters"] is None
    assert validated["stages"][1]["expected_chapters"] == 12

    name = "DynamicAutoBeats"
    save_novel_spec(name, validated)

    captured_prompts = []

    def fake_chat_3(messages, **kwargs):
        captured_prompts.append(messages[1]["content"])
        return json.dumps({
            "beats": [
                {"chapter_offset": 1, "title": "开篇", "summary": "s1"},
                {"chapter_offset": 2, "title": "高潮", "summary": "s2"},
                {"chapter_offset": 3, "title": "余波", "summary": "s3"},
            ]
        }), "stop"

    with patch("original_studio.engine.chat", side_effect=fake_chat_3):
        beats_short = generate_stage_beats(name, 1)

    assert len(beats_short) == 3
    p1 = captured_prompts[-1]
    assert "本卷未指定目标章节数" in p1
    assert "系统预估本卷约为" not in p1
    assert "请为本卷拟定" not in p1
    assert "预计章数：" not in p1
    assert "16" not in p1
    # 缺省类型按实际条数(3)计算默认高潮位置（第 2 章），不依赖预估 8
    assert beats_short[1]["beat_type"] == "climax"

    # 有预估 12，返回 20 条（无 4~16 夹值）
    def fake_chat_20(messages, **kwargs):
        captured_prompts.append(messages[1]["content"])
        return json.dumps({
            "beats": [
                {"chapter_offset": i, "title": f"第{i}章", "summary": f"s{i}"}
                for i in range(1, 21)
            ]
        }), "stop"

    with patch("original_studio.engine.chat", side_effect=fake_chat_20):
        beats_long = generate_stage_beats(name, 2)

    assert len(beats_long) == 20
    p2 = captured_prompts[-1]
    assert "本卷未指定目标章节数" in p2
    assert "系统预估本卷约为 12 章，仅供参考" in p2
    assert "请为本卷拟定" not in p2

    # 只有 1 章边界
    def fake_chat_1(messages, **kwargs):
        return json.dumps({
            "beats": [{"chapter_offset": 1, "title": "独章", "summary": "s1"}]
        }), "stop"

    with patch("original_studio.engine.chat", side_effect=fake_chat_1):
        beats_one = generate_stage_beats(name, 1)
    assert len(beats_one) == 1
    assert beats_one[0]["beat_type"] == "climax"


@pytest.mark.parametrize("bad_target", [0, 31, -5, 1.5, 10.0, True, False, "15", "abc", " ", [], {}])
def test_target_chapters_rejects_invalid_values(client, bad_target):
    """B05: 非法 target_chapters 必须返回 400 并定位卷号，且不覆盖已有合法设定。"""
    name = "TargetValidation"
    valid_spec = _sample_valid_spec()
    valid_spec["stages"][0]["target_chapters"] = 12
    assert client.put("/api/novel/original/spec", json={"novel_id": name, "spec": valid_spec}).status_code == 200

    bad_spec = _sample_valid_spec()
    bad_spec["stages"][0]["target_chapters"] = bad_target
    res = client.put("/api/novel/original/spec", json={"novel_id": name, "spec": bad_spec})
    assert res.status_code == 400
    assert "第 1 卷" in res.get_json()["error"]
    assert load_novel_spec(name)["stages"][0]["target_chapters"] == 12


def test_target_chapters_valid_bounds_prompts_budgets_and_legacy(client):
    """B01-B04, B07-B08, B11, B14-B16: target_chapters 存取、提示词、输出预算、历史兼容与只读 GET。"""
    from original_studio.models import get_spec_path
    from original_studio.engine import StageRunner

    # B01-B02: 缺字段、None、空字符串 -> 自动模式
    spec = _sample_valid_spec()
    spec["stages"][0].pop("target_chapters", None)
    spec["stages"].append({"stage_index": 2, "title": "V2", "expected_chapters": 12, "target_chapters": None, "anchors": {}})
    spec["stages"].append({"stage_index": 3, "title": "V3", "expected_chapters": None, "target_chapters": "", "anchors": {}})
    spec["stages"].append({"stage_index": 4, "title": "V4", "expected_chapters": 12, "target_chapters": 15, "anchors": {}})
    spec["stages"].append({"stage_index": 5, "title": "V5", "expected_chapters": 8, "target_chapters": 1, "anchors": {}})
    spec["stages"].append({"stage_index": 6, "title": "V6", "expected_chapters": 8, "target_chapters": 30, "anchors": {}})

    name = "TargetMatrix"
    assert client.put("/api/novel/original/spec", json={"novel_id": name, "spec": spec}).status_code == 200
    loaded = load_novel_spec(name)
    assert [s["target_chapters"] for s in loaded["stages"]] == [None, None, None, 15, 1, 30]
    assert loaded["stages"][1]["expected_chapters"] == 12

    # B15: 历史 spec 无新字段，GET 不写盘
    legacy_name = "LegacyNoTarget"
    legacy_path = get_spec_path(legacy_name)
    legacy_raw = json.dumps(_sample_valid_spec(), ensure_ascii=False).encode("utf-8")
    legacy_path.write_bytes(legacy_raw)
    mtime_before = legacy_path.stat().st_mtime_ns
    r_get = client.get(f"/api/novel/original/spec?novel_id={legacy_name}")
    assert r_get.status_code == 200
    assert legacy_path.read_bytes() == legacy_raw
    assert legacy_path.stat().st_mtime_ns == mtime_before

    # B07, B08, B14: 目标 15（预估 12），模拟返回 13 条，验证不冲突、不补齐、不重试、预算 5500
    calls = []

    def fake_chat_13(messages, **kwargs):
        calls.append((messages[1]["content"], kwargs.get("max_tokens")))
        return json.dumps({
            "beats": [
                {"chapter_offset": i, "title": f"章{i}", "beat_type": "setup" if i == 1 else "", "summary": f"s{i}"}
                for i in range(1, 14)
            ]
        }), "stop"

    with patch("original_studio.engine.chat", side_effect=fake_chat_13):
        beats = generate_stage_beats(name, 4)

    assert len(calls) == 1
    assert len(beats) == 13
    assert beats[0]["beat_type"] == "setup"
    assert beats[11]["beat_type"] == "climax"
    assert load_novel_spec(name)["stages"][3]["target_chapters"] == 15
    prompt, max_tokens = calls[0]
    assert "用户希望本卷共约 15 章" in prompt
    assert "系统预估本卷约为 12 章" not in prompt
    assert max_tokens == 5500

    # B03/B04 & B16: 目标 30 -> 预算 10000；目标与预估均空 -> 预算 5800；目标 1 -> 预算 3500
    calls.clear()
    for st_idx, expected_tokens in ((6, 10000), (3, 5800), (5, 3500)):
        with patch("original_studio.engine.chat", side_effect=fake_chat_13):
            generate_stage_beats(name, st_idx)
        assert calls[-1][1] == expected_tokens

    # B16: StageRunner 首次无节拍时也走 generate_stage_beats 与同一预算
    runner_name = "RunnerBudget"
    r_spec = _sample_valid_spec()
    r_spec["stages"][0]["target_chapters"] = 15
    save_novel_spec(runner_name, r_spec)
    save_novel_runtime(runner_name, default_runtime())
    runner_calls = []

    def fake_runner_chat(messages, **kwargs):
        runner_calls.append((messages[1]["content"], kwargs.get("max_tokens")))
        if len(runner_calls) == 1:
            return json.dumps({"beats": [{"chapter_offset": 1, "title": "起", "summary": "s1"}]}), "stop"
        return json.dumps({"summary_delta": "ok"}), "stop"

    with patch("original_studio.engine.chat", side_effect=fake_runner_chat), \
         patch("original_studio.engine.generate_text", return_value="正文内容。"):
        StageRunner(runner_name, 1)._run()

    assert "用户希望本卷共约 15 章" in runner_calls[0][0]
    assert runner_calls[0][1] == 5500


def test_target_chapters_completed_protection_and_error_guards(client):
    """B12-B13: 已完成节拍保护与整卷目标传递；空/非法/截断 JSON 不覆盖旧节拍。"""
    name = "ProtectBeats"
    spec = _sample_valid_spec()
    spec["stages"][0]["target_chapters"] = 15
    save_novel_spec(name, spec)
    old_beats = [
        {"chapter_offset": 1, "global_chapter_idx": 1, "title": "已写1", "summary": "事实1", "is_generated": True, "chapter_id": "c1"},
        {"chapter_offset": 2, "global_chapter_idx": 2, "title": "已写2", "summary": "事实2", "is_generated": True, "chapter_id": "c2"},
        {"chapter_offset": 3, "global_chapter_idx": 3, "title": "已写3", "summary": "事实3", "is_generated": True, "chapter_id": "c3"},
        {"chapter_offset": 4, "global_chapter_idx": 4, "title": "待写4", "summary": "计划4", "is_generated": False},
    ]
    save_novel_runtime(name, {"current_stage_index": 1, "current_stage_beats": old_beats})

    captured = []

    def fake_regen(messages, **kwargs):
        captured.append(messages[1]["content"])
        return json.dumps({
            "beats": [
                {"chapter_offset": i, "title": f"新{i}", "summary": f"ns{i}"}
                for i in range(1, 6)
            ]
        }), "stop"

    with patch("original_studio.engine.chat", side_effect=fake_regen):
        saved = generate_stage_beats(name, 1)

    assert "用户希望本卷共约 15 章" in captured[0]
    assert "共约 12 章" not in captured[0]
    assert "已写1" in captured[0] and "事实3" in captured[0]
    assert [b["title"] for b in saved[:3]] == ["已写1", "已写2", "已写3"]
    assert [b["is_generated"] for b in saved[:3]] == [True, True, True]
    assert saved[3]["title"] == "新4"

    # 目标低于已完成数(2 < 3)也允许保存与重推，已完成节拍全部保留
    spec["stages"][0]["target_chapters"] = 2
    save_novel_spec(name, spec)
    with patch("original_studio.engine.chat", return_value=(json.dumps({
        "beats": [{"chapter_offset": 1, "title": "改1", "summary": "s1"}]
    }), "stop")):
        saved2 = generate_stage_beats(name, 1)
    assert len(saved2) == 3
    assert [b["title"] for b in saved2] == ["已写1", "已写2", "已写3"]

    # B13: 空列表、非法 JSON、截断 JSON、length 截断、超时均保留原节拍
    before_err = load_novel_runtime(name)["current_stage_beats"]
    for resp in (
        (json.dumps({"beats": []}), "stop"),
        ("not json", "stop"),
        ('{"beats": [{"chapter_offset": 1, "title": "半截"', "stop"),
        (json.dumps({"beats": [{"chapter_offset": 1, "title": "被截断"}]}), "length"),
    ):
        with patch("original_studio.engine.chat", return_value=resp):
            with pytest.raises(ValueError):
                generate_stage_beats(name, 1)
        assert load_novel_runtime(name)["current_stage_beats"] == before_err

    with patch("original_studio.engine.chat", side_effect=RuntimeError("timeout")):
        with pytest.raises(RuntimeError):
            generate_stage_beats(name, 1)
    assert load_novel_runtime(name)["current_stage_beats"] == before_err


def test_deduce_strips_model_target_and_does_not_inherit_old_target(client):
    """B2: 全案推演去掉模型自填 target_chapters，且即使锁定 stages 也不继承旧目标、不原地改旧 spec。"""
    from original_studio.engine import deduce_creative_pipeline

    existing = _sample_valid_spec()
    existing["stages"][0]["target_chapters"] = 18
    existing_snapshot = json.loads(json.dumps(existing))

    chat_responses = [
        (json.dumps({"logline": "梗概", "hook": "钩子", "theme": "主题"}), "stop"),
        (json.dumps({"worldview": {"background": "背景"}, "protagonist": {"name": "主角A"}}), "stop"),
        (json.dumps({"climax_vision": "终局"}), "stop"),
        (json.dumps({"stages": [
            {"stage_index": 1, "title": "第一卷", "expected_chapters": 11, "target_chapters": 999, "anchors": {}},
            {"stage_index": 2, "title": "第二卷", "expected_chapters": 14, "target_chapters": "bad", "anchors": {}},
        ]}), "stop"),
    ]
    with patch("original_studio.engine.chat", side_effect=chat_responses):
        res = deduce_creative_pipeline(
            title="新书",
            genre="都市言情",
            existing_spec=existing,
            locked_fields=["stages"],
        )
    assert [s["target_chapters"] for s in res["stages"]] == [None]
    assert existing == existing_snapshot

    chat_responses2 = [
        (json.dumps({"logline": "梗概", "hook": "钩子", "theme": "主题"}), "stop"),
        (json.dumps({"worldview": {"background": "背景"}, "protagonist": {"name": "主角A"}}), "stop"),
        (json.dumps({"climax_vision": "终局"}), "stop"),
        (json.dumps({"stages": [
            {"stage_index": 1, "title": "第一卷", "expected_chapters": 11, "target_chapters": 999, "anchors": {}},
            {"stage_index": 2, "title": "第二卷", "expected_chapters": 14, "target_chapters": "bad", "anchors": {}},
        ]}), "stop"),
    ]
    with patch("original_studio.engine.chat", side_effect=chat_responses2):
        res2 = deduce_creative_pipeline(
            title="新书",
            genre="都市言情",
            existing_spec=existing,
            locked_fields=[],
        )
    assert [s["expected_chapters"] for s in res2["stages"]] == [11, 14]
    assert [s["target_chapters"] for s in res2["stages"]] == [None, None]
    assert existing == existing_snapshot


