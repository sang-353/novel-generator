# -*- coding: utf-8 -*-
"""
tests/e2e/test_og_redesigned_buttons.py

针对重新设计的「稿纸工坊」#view-original 进行逐项按钮级真浏览器测试，
覆盖工位导航、预设切换、题材与灵感、SpecField AI工具条（重写/润色/指令/锁/历史/保留/撤回）、
人物增删精修、分卷锚点编辑与增删、节拍抽屉、推演弹窗、阶段写作台与检查点回写。
"""

import json
import re
from playwright.sync_api import expect


def _attach_error_listeners(page):
    errors = []

    def on_console(msg):
        if msg.type == "error":
            errors.append(f"console.error: {msg.text}")

    def on_pageerror(err):
        errors.append(f"pageerror: {err}")

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    return errors


def test_redesigned_original_studio_every_button(page, live_server):
    errors = _attach_error_listeners(page)

    # 拦截长耗时/多阶段 LLM 组合接口以做确定性测试，其余如 /api/suggest-tropes 与 /api/novel/original/refine-field 走真实后端 + FakeLLMServer
    def handle_deduce(route):
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({
                "code": 200,
                "msg": "推演成功",
                "data": {
                    "schema_version": "2.0.0",
                    "locked_fields": [],
                    "meta": {"title": "推演星海契约", "genre": "科幻未来", "selected_trope": "星际遗迹"},
                    "ideation": {
                        "logline": "星际矿工拾获远古星图芯片，开启星海逃亡。",
                        "hook": "硬核星舰改装",
                        "reader_expectation": "爽快节奏",
                        "theme": "逆境求生",
                        "tone": "冷峻明快",
                    },
                    "worldview": {"background": "外星殖民废墟", "special_rules": "跃迁消耗灵魂晶石"},
                    "protagonist": {
                        "id": "char_protagonist",
                        "name": "林星河",
                        "want": "修复跃迁引擎逃离死星",
                        "need": "学会信任流亡船员",
                        "flaw": "极度多疑",
                        "arc": "成为星海领航员",
                    },
                    "characters": [
                        {
                            "id": "char_key_1",
                            "name": "艾琳",
                            "relation_type": "ally_friend",
                            "role_desc": "机械师，寻回失踪哥哥",
                            "bond_or_conflict": "掌握引擎核心钥匙",
                        },
                        {
                            "id": "char_key_2",
                            "name": "雷欧",
                            "relation_type": "rival_antagonist",
                            "role_desc": "星盗首领",
                            "bond_or_conflict": "追杀主角团夺取星图",
                        }
                    ],
                    "ending": {"climax_vision": "舰队冲破引力锁跃迁至新星域。"},
                    "stages": [
                        {
                            "stage_index": 1,
                            "title": "第一卷：死星潜逃",
                            "expected_chapters": 6,
                            "anchors": {
                                "stage_goal": "集齐跃迁核心零件",
                                "main_obstacle": "星盗围剿",
                                "climax_hook": "引擎超频强行起飞",
                                "transition_springboard": "发现第二份星图坐标",
                            },
                        },
                        {
                            "stage_index": 2,
                            "title": "第二卷：深空暗流",
                            "expected_chapters": 8,
                            "anchors": {
                                "stage_goal": "潜入中立空间站补给",
                                "climax_hook": "空间站叛变爆发",
                            },
                        },
                        {
                            "stage_index": 3,
                            "title": "第三卷：星海终章",
                            "expected_chapters": 10,
                            "anchors": {
                                "stage_goal": "摧毁黑洞跃迁干扰塔",
                                "climax_hook": "星舰群齐射破封锁",
                            },
                        },
                    ],
                },
            }),
        )

    captured_stage_requests = {"beats": [], "start": [], "checkpoint": []}

    def handle_beats(route):
        req_data = route.request.post_data_json or {}
        st_idx = req_data.get("stage_index", 1)
        captured_stage_requests["beats"].append((req_data.get("action"), st_idx))
        if req_data.get("action") == "save":
            route.continue_()
            return
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({
                "code": 200,
                "data": {
                    "stage_index": st_idx,
                    "beats": [
                        {"chapter_offset": 1, "title": f"第{st_idx}卷-废墟拾荒夜", "beat_type": "setup", "summary": "发现古老星图芯片"},
                        {"chapter_offset": 2, "title": f"第{st_idx}卷-引擎点火爆发", "beat_type": "climax", "summary": "击退追兵突破封锁"},
                        {"chapter_offset": 3, "title": f"第{st_idx}卷-深空坐标显影", "beat_type": "transition", "summary": "指向未知星域"},
                    ],
                },
            }),
        )

    def handle_stage_start(route):
        req_data = route.request.post_data_json or {}
        st_idx = req_data.get("stage_index", 1)
        captured_stage_requests["start"].append(st_idx)
        route.fulfill(
            status=202,
            content_type="application/json",
            body=json.dumps({
                "code": 202,
                "data": {"job_id": f"mock_stage_job_{st_idx}", "stream_url": f"/api/novel/original/stage/stream/mock_stage_job_{st_idx}"},
            }),
        )

    def handle_stage_stream(route):
        sse_body = (
            'event: chapter_start\ndata: {"global_chapter_idx": 1, "title": "废墟拾荒夜"}\n\n'
            'event: token\ndata: {"token": "星舰引擎发出了沉闷的轰鸣，\\n舱门在真空中缓缓合拢。"}\n\n'
            'event: stage_complete\ndata: {"stage_index": 1}\n\n'
        )
        route.fulfill(status=200, content_type="text/event-stream", body=sse_body)

    def handle_checkpoint(route):
        req_data = route.request.post_data_json or {}
        st_idx = req_data.get("stage_index", 1)
        captured_stage_requests["checkpoint"].append((req_data.get("action"), st_idx))
        if req_data.get("action") == "evaluate":
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({
                    "code": 200,
                    "data": {
                        "goal_achievement_pct": 95,
                        "deviation_summary": "主线节奏紧凑，高潮燃点顺利落位。",
                        "character_growth_notes": "主角完成从独狼到船长的蜕变。",
                        "suggested_next_stage_adjustments": {"advice": "第二卷增加反派空间站势力的压迫感"},
                    },
                }),
            )
        else:
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"code": 200, "data": {"next_stage_index": st_idx + 1}}),
            )

    page.route("**/api/novel/original/deduce", handle_deduce)
    page.route("**/api/novel/original/stage/beats", handle_beats)
    page.route("**/api/novel/original/stage/start", handle_stage_start)
    page.route("**/api/novel/original/stage/stream/**", handle_stage_stream)
    page.route("**/api/novel/original/stage/checkpoint", handle_checkpoint)

    page.goto(live_server)
    page.wait_for_selector("#view-original.active")

    # =========================================================================
    # 1. 左侧栏按钮：设定速览、演示预设、工位标签、模型配置跳转
    # =========================================================================
    # 设定速览开关 + 关闭按钮
    page.locator("button:has-text('设定速览')").click()
    expect(page.locator("#og_shell")).to_have_class(re.compile("aside-off"))
    page.locator("button:has-text('设定速览')").click()
    expect(page.locator("#og_shell")).not_to_have_class(re.compile("aside-off"))
    page.locator("#og_aside button[aria-label='收起速览']").click()
    expect(page.locator("#og_shell")).to_have_class(re.compile("aside-off"))
    page.locator("button:has-text('设定速览')").click()

    # 演示预设切换：赛博修真 -> 都市言情（验证全工位字段同步刷新）
    page.locator("#btn_demo_fantasy").click()
    expect(page.locator("#val_title")).to_have_value("赛博道祖")
    expect(page.locator("#c1_name_badge")).to_have_text("陈拙")
    expect(page.locator("#c1_mono")).to_have_text("陈")
    expect(page.locator("#c2_name_badge")).to_have_text("司徒渊")
    expect(page.locator("#st1_title")).to_have_text("第一卷：铁锈城寨与走私符箓")

    page.locator("#btn_demo_romance").click()
    expect(page.locator("#val_title")).to_have_value("微醺心跳定律")
    expect(page.locator("#c1_name_badge")).to_have_text("陆承舟")
    expect(page.locator("#c2_name_badge")).to_have_text("姜幼柠")
    expect(page.locator("#st1_title")).to_have_text("第一卷：试探同居与薄荷微风")

    # =========================================================================
    # 2. 工位 1 按钮：题材药丸、灵感脑洞（不使用/随机/换一批）、SpecField 工具条
    # =========================================================================
    page.locator("#station_1 .og-chip:has-text('科幻未来')").click()
    expect(page.locator("#val_genre")).to_have_value("科幻未来")
    expect(page.locator("#sum_genre")).to_have_text("科幻未来")

    page.locator("#station_1 .og-chip:has-text('都市言情')").click()
    expect(page.locator("#val_genre")).to_have_value("都市言情")

    # 灵感脑洞：点击卡片 -> 不使用灵感 -> 随机选用 -> 换一批（真实走后端 + FakeLLMServer）
    page.locator("#trope_cards_container .og-trope").nth(1).click()
    expect(page.locator("#trope_cards_container .og-trope").nth(1)).to_have_class(re.compile("active"))
    expect(page.locator("#selected_trope_val")).not_to_have_value("")

    page.locator("#btn_clear_trope").click()
    expect(page.locator("#trope_cards_container .og-trope.active")).to_have_count(0)
    expect(page.locator("#selected_trope_val")).to_have_value("")

    page.locator("button[onclick='randomTrope()']").click()
    expect(page.locator("#trope_cards_container .og-trope.active")).to_have_count(1)

    page.locator("#btn_refresh_tropes").click()
    expect(page.locator("#trope_cards_container .og-trope")).to_have_count(3)

    # SpecField：+ 指令 -> 按此方向重写 -> 保留此版 -> 锁定 -> 历史 -> 解锁 -> 润色 -> 撤回
    page.locator("[data-act='directive'][data-field='logline']").click()
    expect(page.locator("#dir_logline")).to_be_visible()
    page.fill("#dir_input_logline", "突出气味通感与暧昧拉扯")
    page.locator("[data-act='submit-directive'][data-field='logline']").click()
    expect(page.locator("#review_logline")).to_be_visible()
    expect(page.locator("#proposal_text_logline")).to_be_visible(timeout=10000)

    proposal_txt = page.locator("#proposal_text_logline").text_content().strip()
    page.locator("#review_logline [data-act='accept'][data-field='logline']").click()
    expect(page.locator("#val_logline")).to_have_value(proposal_txt)
    expect(page.locator("#review_logline")).to_be_hidden()

    # 锁定按钮 & 历史按钮
    page.locator("#lock_logline").click()
    expect(page.locator("#lock_logline")).to_have_attribute("aria-pressed", "true")
    page.locator("[data-act='history'][data-field='logline']").click()
    page.locator("#lock_logline").click()
    expect(page.locator("#lock_logline")).to_have_attribute("aria-pressed", "false")

    # 其余工位 1 字段按钮（title / hook / reader / theme / tone）测试润色与撤回
    for fld in ("title", "hook", "reader", "theme", "tone"):
        page.locator(f"#station_1 [data-act='polish'][data-field='{fld}']").click()
        expect(page.locator(f"#proposal_text_{fld}")).to_be_visible(timeout=10000)
        page.locator(f"#review_{fld} [data-act='reject'][data-field='{fld}']").click()
        expect(page.locator(f"#review_{fld}")).to_be_hidden()

    # 进入工位 2
    page.locator("#station_1 button:has-text('舞台与群像')").click()
    expect(page.locator("#station_2")).to_be_visible()

    # =========================================================================
    # 3. 工位 2 按钮：rules/micro 重写润色、添加人物/移除、人物重写/润色
    # =========================================================================
    page.locator("#station_2 [data-act='rewrite'][data-field='rules']").click()
    expect(page.locator("#proposal_text_rules")).to_be_visible(timeout=10000)
    page.locator("#review_rules [data-act='reject'][data-field='rules']").click()

    page.locator("#station_2 [data-act='polish'][data-field='micro']").click()
    expect(page.locator("#proposal_text_micro")).to_be_visible(timeout=10000)
    page.locator("#review_micro [data-act='accept'][data-field='micro']").click()

    # 添加人物 & 移除人物
    page.locator("#btn_add_og_char").click()
    expect(page.locator("#station_2 .og-extra-char")).to_have_count(1)
    page.locator("#station_2 .og-extra-char [data-act='remove-char']").click()
    expect(page.locator("#station_2 .og-extra-char")).to_have_count(0)

    # 人物整卡重写 / 润色
    page.locator("#station_2 [data-act='refine-char'][data-field='char1'][data-mode='polish']").click()
    page.locator("#station_2 [data-act='refine-char'][data-field='char2'][data-mode='rewrite']").click()

    # 进入工位 3
    page.locator("#station_2 button:has-text('航线路标')").click()
    expect(page.locator("#station_3")).to_be_visible()

    # =========================================================================
    # 4. 工位 3 按钮：ending 重写、增加一卷/移除、重写锚点、编辑锚点
    # =========================================================================
    page.locator("#station_3 [data-act='rewrite'][data-field='ending']").click()
    expect(page.locator("#proposal_text_ending")).to_be_visible(timeout=10000)
    page.locator("#review_ending [data-act='reject'][data-field='ending']").click()

    page.locator("#btn_add_og_vol").click()
    expect(page.locator("#og_route_list .og-extra-vol")).to_have_count(1)
    page.locator("#og_route_list .og-extra-vol [data-act='remove-vol']").click()
    expect(page.locator("#og_route_list .og-extra-vol")).to_have_count(0)

    page.locator("#station_3 [data-act='rewrite-vol'][data-stage='1']").click()
    edit_btn = page.locator("#station_3 [data-act='edit-vol'][data-stage='2']")
    edit_btn.click()
    expect(edit_btn).to_have_text("完成编辑")
    edit_btn.click()
    expect(edit_btn).to_have_text("编辑锚点")

    # 去写作台（工位 4）
    page.locator("#station_3 [data-stage='1'] button:has-text('去写作台')").click()
    expect(page.locator("#station_4")).to_be_visible()

    # =========================================================================
    # 5. 工位 4 与三大浮层：节拍表抽屉、重新推演、一键推演全案、开始本卷写作与检查点
    # =========================================================================
    # 打开节拍表抽屉 -> 重新推演节拍 -> 确认节拍
    page.locator("#station_4 button:has-text('在抽屉中编辑')").click()
    expect(page.locator("#beat_drawer")).to_be_visible()
    expect(page.locator("#beat_items_list .og-beat")).to_have_count(3, timeout=10000)
    page.locator("#beat_drawer button:has-text('重新推演节拍')").click()
    page.locator("#beat_drawer button:has-text('确认节拍')").click()
    expect(page.locator("#beat_drawer")).to_be_hidden()

    # 工位 4 重新推演按钮
    page.locator("#btn_regen_beats").click()
    expect(page.locator("#beats_list li")).to_have_count(3, timeout=10000)

    # 一键推演全案弹窗（同时验证 3 个角色 + 3 卷大纲完整回显）
    page.locator("button:has-text('一键推演全案')").click()
    expect(page.locator("#chained_modal")).to_be_visible()
    expect(page.locator("#chained_modal")).to_be_hidden(timeout=10000)
    expect(page.locator("#val_title")).to_have_value("推演星海契约")
    expect(page.locator("#station_2 .og-extra-char")).to_have_count(1)
    expect(page.locator("#og_route_list .og-extra-vol")).to_have_count(1)
    expect(page.locator("#st4_stage_sel option")).to_have_count(3)

    # 验证主角名称可直接改写，联动首字徽章与设定速览
    page.locator("#step_tab_2").click()
    c1_badge = page.locator("#c1_name_badge")
    c1_badge.click()
    c1_badge.fill("顾青崖")
    expect(page.locator("#c1_mono")).to_have_text("顾")
    expect(page.locator("#ov_protagonist")).to_contain_text("顾青崖")

    # 切回工位 4 并启动本卷写作
    page.locator("#step_tab_4").click()
    page.locator("#btn_run_stage").click()
    expect(page.locator("#stage_runner_view")).to_be_visible()
    expect(page.locator("#box_checkpoint")).to_be_visible(timeout=10000)
    expect(page.locator("#checkpoint_modal")).to_be_visible(timeout=10000)

    # 检查点弹窗关闭 & 回写（第 1 卷回写后应自动切换至第 2 卷）
    page.locator("#checkpoint_modal button:has-text('稍后处理')").click()
    expect(page.locator("#checkpoint_modal")).to_be_hidden()
    page.locator("#box_checkpoint [data-act='writeback']").click()
    expect(page.locator("#st4_stage_sel")).to_have_value("2", timeout=5000)
    expect(page.locator("#st4_cur_title")).to_contain_text("第二卷")

    # 多卷切换验证：在工位 4 触发第 2 卷节拍重新推演与启动写作，验证 stage_index == 2 传递正确
    page.locator("#btn_regen_beats").click()
    expect(page.locator("#beats_list li").first).to_contain_text("第2卷-废墟拾荒夜", timeout=10000)
    page.locator("#btn_run_stage").click()
    expect(page.locator("#checkpoint_modal")).to_be_visible(timeout=10000)
    page.locator("#checkpoint_modal button:has-text('稍后处理')").click()

    # 下拉框切回第 1 卷再切到第 2 卷
    page.select_option("#st4_stage_sel", "1")
    expect(page.locator("#st4_cur_title")).to_contain_text("第一卷")
    page.select_option("#st4_stage_sel", "2")
    expect(page.locator("#st4_cur_title")).to_contain_text("第二卷")

    assert ("generate", 2) in captured_stage_requests["beats"], f"未记录第2卷节拍生成请求: {captured_stage_requests}"
    assert 2 in captured_stage_requests["start"], f"未记录第2卷启动写作请求: {captured_stage_requests}"
    assert ("evaluate", 2) in captured_stage_requests["checkpoint"], f"未记录第2卷检查点评估请求: {captured_stage_requests}"

    # 切回演示预设，确认之前动态生成的多余人物/分卷卡片被彻底清理
    page.locator("#btn_demo_romance").click()
    expect(page.locator("#station_2 .og-extra-char")).to_have_count(0)
    expect(page.locator("#og_route_list .og-extra-vol")).to_have_count(0)
    expect(page.locator("#st4_stage_sel option")).to_have_count(2)

    # 管理模型跳转按钮
    page.locator("#btn_manage_og").click()
    expect(page.locator("#view-settings")).to_be_visible()

    assert len(errors) == 0, f"发现前端控制台或脚本错误: {errors}"


def test_stage_runner_pause_resume_cancel_and_sse_payload(page, live_server):
    """验证运行中暂停、继续写作、取消按钮及真实后端 SSE payload.data 解包。"""
    errors = _attach_error_listeners(page)
    control_actions = []

    page.route("**/api/novel/original/stage/start", lambda route: route.fulfill(
        status=202,
        content_type="application/json",
        body=json.dumps({
            "code": 202,
            "data": {"job_id": "mock_ctrl_job_1", "stream_url": "/api/novel/original/stage/stream/mock_ctrl_job_1"},
        }),
    ))

    def handle_stream(route):
        # 使用真实后端格式：{"job_id": "...", "data": {...}}，只推送 init/chapter_start/token 不立刻完结以便测试暂停取消
        sse_body = (
            'event: init\ndata: {"job_id":"mock_ctrl_job_1","data":{"total_chapters":4}}\n\n'
            'event: chapter_start\ndata: {"job_id":"mock_ctrl_job_1","data":{"chapter_offset":1,"global_chapter_idx":1,"title":"初试风波"}}\n\n'
            'event: token\ndata: {"job_id":"mock_ctrl_job_1","data":{"token":"细雨落在青石巷口。"}}\n\n'
        )
        route.fulfill(status=200, content_type="text/event-stream", body=sse_body)

    def handle_control(route):
        req_data = route.request.post_data_json or {}
        control_actions.append((req_data.get("job_id"), req_data.get("action")))
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"code": 200, "msg": "ok"}),
        )

    page.route("**/api/novel/original/stage/stream/**", handle_stream)
    page.route("**/api/novel/original/stage/control", handle_control)

    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.locator("#step_tab_4").click()

    page.locator("#btn_run_stage").click()
    expect(page.locator("#stage_runner_view")).to_be_visible()
    expect(page.locator("#runner_current_title")).to_contain_text("第 1 章《初试风波》", timeout=5000)
    expect(page.locator("#runner_typewriter_content")).to_contain_text("细雨落在青石巷口。")

    # 暂停 -> 继续 -> 取消
    pause_btn = page.locator("#btn_runner_pause")
    cancel_btn = page.locator("#btn_runner_cancel")
    expect(pause_btn).to_be_visible()
    expect(pause_btn).to_have_text("暂停")
    pause_btn.click()
    expect(pause_btn).to_have_text("继续写作")
    expect(page.locator("#runner_progress_text")).to_have_text("已暂停")

    pause_btn.click()
    expect(pause_btn).to_have_text("暂停")
    expect(page.locator("#runner_progress_text")).to_have_text("继续写作中…")

    cancel_btn.click()
    expect(page.locator("#stage_runner_view")).to_be_hidden()
    expect(page.locator("#btn_run_stage")).to_be_visible()

    assert control_actions == [
        ("mock_ctrl_job_1", "pause"),
        ("mock_ctrl_job_1", "resume"),
        ("mock_ctrl_job_1", "cancel"),
    ], f"实际控制调用与预期不符: {control_actions}"
    assert len(errors) == 0, f"发现前端控制台或脚本错误: {errors}"


def test_og_draft_persistence_across_reload(page, live_server):
    """P2-1: 验证原创工作台草稿写入 localStorage 并在刷新后完整恢复，且切换示例时重置动态卡片"""
    errors = []
    page.on("pageerror", lambda err: errors.append(f"PAGEERROR: {err}"))
    page.on(
        "console",
        lambda msg: errors.append(f"CONSOLE_ERR: {msg.text}")
        if msg.type == "error"
        else None,
    )

    page.goto(f"{live_server}/", wait_until="domcontentloaded")
    page.wait_for_selector("#view-original.active", timeout=10000)

    # Step 1: 修改书名与题材
    page.fill("#val_title", "星际回响草稿")
    page.locator("#station_1 .og-chips .og-chip", has_text="科幻未来").click()

    # Step 2: 修改主角徽章并新增角色卡
    page.locator("#step_tab_2").click()
    c1_badge = page.locator("#c1_name_badge")
    c1_badge.click()
    c1_badge.fill("顾青崖")
    page.fill("#c1_want", "在真空中倾听时间余烬的声呐技师")
    page.locator("#btn_add_og_char").click()
    expect(page.locator(".og-extra-char")).to_have_count(1)

    # Step 3: 新增分卷卡片（停留在第 3 站）
    page.locator("#step_tab_3").click()
    page.locator("#btn_add_og_vol").click()
    expect(page.locator(".og-extra-vol")).to_have_count(1)
    page.wait_for_timeout(120)

    # 刷新页面并验证草稿完整恢复
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#view-original.active", timeout=10000)

    expect(page.locator("#step_tab_3")).to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator("#station_3")).to_be_visible()
    expect(page.locator("#val_title")).to_have_value("星际回响草稿")
    expect(page.locator("#val_genre")).to_have_value("科幻未来")
    expect(page.locator("#c1_name_badge")).to_have_text("顾青崖")
    expect(page.locator("#c1_mono")).to_have_text("顾")
    expect(page.locator("#c1_want")).to_have_value("在真空中倾听时间余烬的声呐技师")
    expect(page.locator(".og-extra-char")).to_have_count(1)
    expect(page.locator(".og-extra-vol")).to_have_count(1)

    # 切换预设示例应清理扩展卡片并覆写草稿
    page.locator("#step_tab_1").click()
    page.locator("#btn_demo_romance").click()
    expect(page.locator(".og-extra-char")).to_have_count(0)
    expect(page.locator(".og-extra-vol")).to_have_count(0)
    expect(page.locator("#val_title")).to_have_value("微醺心跳定律")

    assert len(errors) == 0, f"发现前端控制台或脚本错误: {errors}"


def test_og_manual_title_updates_novel_id(page, live_server):
    """P2-2: 验证手动修改 #val_title 后，refine/spec/stage/start 均携带新书名作为 novel_id"""
    errors = []
    page.on("pageerror", lambda err: errors.append(f"PAGEERROR: {err}"))
    page.on(
        "console",
        lambda msg: errors.append(f"CONSOLE_ERR: {msg.text}")
        if msg.type == "error"
        else None,
    )

    captured = {"refine": [], "spec": [], "start": []}

    def handle_refine(route):
        body = route.request.post_data_json or {}
        captured["refine"].append(body.get("novel_id"))
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"code": 200, "data": {"candidates": ["新卖点润色方案"]}}),
        )

    def handle_spec(route):
        if route.request.method == "PUT":
            body = route.request.post_data_json or {}
            captured["spec"].append(body.get("novel_id"))
        route.continue_()

    def handle_stage_start(route):
        body = route.request.post_data_json or {}
        captured["start"].append(body.get("novel_id"))
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "code": 200,
                    "data": {
                        "job_id": "mock_title_job",
                        "stream_url": f"{live_server}/api/novel/original/stage/stream/mock_title_job",
                    },
                }
            ),
        )

    def handle_stream(route):
        sse_body = 'event: done\ndata: {"job_id": "mock_title_job"}\n\n'
        route.fulfill(
            status=200,
            headers={"Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache"},
            body=sse_body,
        )

    page.route("**/api/novel/original/refine-field", handle_refine)
    page.route("**/api/novel/original/spec", handle_spec)
    page.route("**/api/novel/original/stage/start", handle_stage_start)
    page.route("**/api/novel/original/stage/stream/**", handle_stream)

    page.goto(f"{live_server}/", wait_until="domcontentloaded")
    page.wait_for_selector("#view-original.active", timeout=10000)

    # 先处于默认预设（微醺心跳定律），再手工修改书名
    expect(page.locator("#val_title")).to_have_value("微醺心跳定律")
    page.fill("#val_title", "月光实验室")

    # 1) 触发局部 AI 润色，验证 novel_id 已切换为新书名
    page.locator(".og-field[data-field='hook'] button[data-act='polish']").click()
    expect(page.locator("#review_hook")).to_be_visible()

    # 2) 切换到第 4 站启动写作，验证 PUT /spec 与 POST /stage/start 的 novel_id
    page.locator("#step_tab_4").click()
    page.locator("#btn_run_stage").click()
    for _ in range(50):
        if captured["start"]:
            break
        page.wait_for_timeout(100)

    assert captured["refine"] == ["月光实验室"], f"refine novel_id 未更新: {captured}"
    assert captured["spec"] == ["月光实验室"], f"spec novel_id 未更新: {captured}"
    assert captured["start"] == ["月光实验室"], f"stage/start novel_id 未更新: {captured}"
    assert len(errors) == 0, f"发现前端控制台或脚本错误: {errors}"


def test_stage_runner_caret_and_live_metrics(page, live_server):
    """P2-3: 验证阶段写作流式期间 .og-caret 跟随与实时字数刷新、暂停冻结、完成清理与再次启动重置复盘卡"""
    errors = _attach_error_listeners(page)

    # 注入受控 EventSource 桩以便在流持续开启期间逐帧检验光标与实时字数
    page.add_init_script("""
      window.__mockSseSources = [];
      window.EventSource = function(url) {
        const listeners = {};
        const es = {
          url,
          addEventListener(type, cb) { (listeners[type] = listeners[type] || []).push(cb); },
          close() { es.closed = true; },
          _emit(type, payload) {
            (listeners[type] || []).forEach(cb => cb({ data: JSON.stringify(payload) }));
          }
        };
        window.__mockSseSources.push(es);
        return es;
      };
    """)

    page.route("**/api/novel/original/stage/start", lambda route: route.fulfill(
        status=202,
        content_type="application/json",
        body=json.dumps({
            "code": 202,
            "data": {"job_id": "mock_caret_job", "stream_url": "/api/novel/original/stage/stream/mock_caret_job"},
        }),
    ))
    page.route("**/api/novel/original/stage/control", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"code": 200, "msg": "ok"}),
    ))
    page.route("**/api/novel/original/stage/checkpoint", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"code": 200, "data": {"goal_achievement_pct": 95, "deviation_summary": "按计划推进", "character_growth_notes": "羁绊加深", "suggested_next_stage_adjustments": "保持节奏"}}),
    ))

    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.locator("#step_tab_4").click()
    page.locator("#btn_run_stage").click()

    expect(page.locator("#stage_runner_view")).to_be_visible()
    page.wait_for_function("() => window.__mockSseSources.length === 1")

    # 1) 推送 init -> chapter_start -> 分片 token，验证单个 .og-caret 跟随末尾且字数实时递增
    page.evaluate("""() => {
      const es = window.__mockSseSources[0];
      es._emit('init', { data: { total_chapters: 2 } });
      es._emit('chapter_start', { data: { chapter_offset: 1, global_chapter_idx: 1, title: '雨夜序曲' } });
      es._emit('token', { data: { token: '雨滴敲打着窗棂。' } });
    }""")
    expect(page.locator("#runner_typewriter_content .og-caret")).to_have_count(1)
    expect(page.locator("#runner_progress_text")).to_have_text("第 1/2 章 · 已写 8 字")

    page.evaluate("""() => {
      window.__mockSseSources[0]._emit('token', { data: { token: '\\n她推开了门。' } });
    }""")
    expect(page.locator("#runner_typewriter_content .og-caret")).to_have_count(1)
    expect(page.locator("#runner_typewriter_content")).to_contain_text("雨滴敲打着窗棂。")
    expect(page.locator("#runner_typewriter_content")).to_contain_text("她推开了门。")
    expect(page.locator("#runner_progress_text")).to_have_text("第 1/2 章 · 已写 14 字")

    # 2) 暂停 -> 光标进入 is-paused；恢复 -> 移除 is-paused
    page.locator("#btn_runner_pause").click()
    expect(page.locator("#runner_typewriter_content .og-caret")).to_have_class(re.compile(r"\bis-paused\b"))
    page.locator("#btn_runner_pause").click()
    expect(page.locator("#runner_typewriter_content .og-caret")).not_to_have_class(re.compile(r"\bis-paused\b"))

    # 3) 本卷完成后，.og-caret 被清理，复盘卡显示
    page.evaluate("""() => {
      window.__mockSseSources[0]._emit('stage_complete', { data: {} });
    }""")
    expect(page.locator("#runner_typewriter_content .og-caret")).to_have_count(0)
    expect(page.locator("#runner_progress_text")).to_have_text("本卷完成")
    expect(page.locator("#box_checkpoint")).to_be_visible()

    # 4) 重启新一次写作时，旧复盘卡 #box_checkpoint 应先隐藏；触发取消后，运行区与光标均清理
    page.locator("#checkpoint_modal button:has-text('稍后处理')").click()
    page.evaluate("""() => { window.startStageExecution(1); }""")
    expect(page.locator("#box_checkpoint")).to_be_hidden()
    page.wait_for_function("() => window.__mockSseSources.length === 2")
    page.locator("#btn_runner_cancel").click()
    expect(page.locator("#stage_runner_view")).to_be_hidden()
    expect(page.locator("#runner_typewriter_content .og-caret")).to_have_count(0)

    assert len(errors) == 0, f"发现前端控制台或脚本错误: {errors}"


def test_og_zero_emoji_in_view_original(page, live_server):
    """扫描新版 #view-original 4 个工位及运行态文本，断言无 emoji 残留"""
    emoji_pattern = re.compile(r"[\U00010000-\U0010ffff]|[\u2600-\u27bf]")
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")

    for step in (1, 2, 3, 4):
        page.locator(f"#step_tab_{step}").click()
        text = page.locator("#view-original").inner_text()
        found = emoji_pattern.findall(text)
        assert len(found) == 0, f"工位 {step} 下 #view-original 发现 emoji 残留: {found}"


def test_og_refresh_reconnects_active_stage_runner(page, live_server):
    """P2/P3-1: 验证阶段写作中途刷新页面后自动查询任务状态、恢复运行面板并重连 SSE 流。"""
    errors = _attach_error_listeners(page)
    stream_hits = []

    page.route("**/api/novel/original/stage/start", lambda route: route.fulfill(
        status=202,
        content_type="application/json",
        body=json.dumps({
            "code": 202,
            "data": {"job_id": "mock_reconn_job", "stream_url": "/api/novel/original/stage/stream/mock_reconn_job"},
        }),
    ))
    page.route("**/api/novel/original/stage/status/mock_reconn_job", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "code": 200,
            "data": {"job_id": "mock_reconn_job", "stage_index": 1, "status": "writing", "is_active": True},
        }),
    ))

    def handle_stream(route):
        stream_hits.append(route.request.url)
        if len(stream_hits) == 1:
            # 首次启动推送第 1 章片段，未发 stage_complete
            sse_body = (
                'event: init\ndata: {"job_id":"mock_reconn_job","data":{"total_chapters":2}}\n\n'
                'event: chapter_start\ndata: {"job_id":"mock_reconn_job","data":{"chapter_offset":1,"global_chapter_idx":1,"title":"初章"}}\n\n'
                'event: token\ndata: {"job_id":"mock_reconn_job","data":{"token":"第一段内容。"}}\n\n'
            )
        else:
            # 刷新重连后推送第 2 章与 stage_complete
            sse_body = (
                'event: chapter_start\ndata: {"job_id":"mock_reconn_job","data":{"chapter_offset":2,"global_chapter_idx":2,"title":"重连续章"}}\n\n'
                'event: token\ndata: {"job_id":"mock_reconn_job","data":{"token":"重连后继续写入的正文。"}}\n\n'
                'event: stage_complete\ndata: {"job_id":"mock_reconn_job","data":{"stage_index":1}}\n\n'
            )
        route.fulfill(status=200, content_type="text/event-stream", body=sse_body)

    page.route("**/api/novel/original/stage/stream/**", handle_stream)
    page.route("**/api/novel/original/stage/checkpoint", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"code": 200, "data": {"goal_achievement_pct": 92, "deviation_summary": "正常", "character_growth_notes": "稳定", "suggested_next_stage_adjustments": "无"}}),
    ))

    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.locator("#step_tab_4").click()
    page.locator("#btn_run_stage").click()
    expect(page.locator("#stage_runner_view")).to_be_visible()
    expect(page.locator("#runner_typewriter_content")).to_contain_text("第一段内容。")

    # 刷新页面 -> 应自动切回第 4 站、打开运行区并重连 SSE 完成第 2 章与检查点
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#view-original.active", timeout=10000)
    expect(page.locator("#stage_runner_view")).to_be_visible(timeout=5000)
    expect(page.locator("#runner_typewriter_content")).to_contain_text("重连后继续写入的正文。", timeout=5000)
    expect(page.locator("#box_checkpoint")).to_be_visible(timeout=5000)
    assert len(stream_hits) >= 2, f"刷新后未发起 SSE 重连请求: {stream_hits}"
    assert len(errors) == 0, f"发现前端控制台或脚本错误: {errors}"


def test_og_enter_reader_guards_unsaved_novel(page, live_server):
    """P2/P3-2: 验证尚未生成正文的书名点击「进入 Studio 精修」弹出友好提示且无 404 报错。"""
    errors = _attach_error_listeners(page)
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")

    page.fill("#val_title", "尚未落盘的新书名")
    page.evaluate("window.enterStudioReader()")
    page.wait_for_timeout(400)

    expect(page.locator("#toast")).to_contain_text("尚未生成正文")
    expect(page.locator("#view-original")).to_be_visible()
    assert len(errors) == 0, f"未生成正文拦截进入阅读器不应引发 404/脚本报错: {errors}"


def test_og_localstorage_quota_degradation(page, live_server):
    """P2/P3-3a: 验证 localStorage 写入抛 QuotaExceededError 时工坊核心交互无报错且正常可用。"""
    errors = _attach_error_listeners(page)
    page.add_init_script("""
      const _origSetItem = Storage.prototype.setItem;
      Storage.prototype.setItem = function(k, v) {
        if (k === 'novel_og_studio_draft_v2') {
          const err = new Error('QuotaExceededError');
          err.name = 'QuotaExceededError';
          throw err;
        }
        return _origSetItem.apply(this, arguments);
      };
    """)

    page.goto(live_server)
    page.wait_for_selector("#view-original.active")

    page.fill("#val_title", "存储受限测试书")
    page.locator("#station_1 .og-chip", has_text="科幻未来").click()
    page.locator("#step_tab_2").click()
    expect(page.locator("#station_2")).to_be_visible()
    page.locator("#btn_add_og_char").click()
    expect(page.locator(".og-extra-char")).to_have_count(1)
    assert len(errors) == 0, f"localStorage 配额受限降级出现错误: {errors}"


def test_og_manual_title_persist_and_enter_reader(page, live_server):
    """P2/P3-3b: 验证手工改书名后真实写作落盘并点击「进入 Studio 精修」成功跳转阅读器展示正文。"""
    errors = _attach_error_listeners(page)
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")

    page.fill("#val_title", "星海手札")
    page.locator("#station_1 .og-chip", has_text="科幻未来").click()
    page.fill("#val_logline", "跨越星海寻找远古信号源的旅程。")

    page.locator("#step_tab_4").click()
    page.locator("#btn_run_stage").click()
    expect(page.locator("#box_checkpoint")).to_be_visible(timeout=30000)
    page.locator("#checkpoint_modal button:has-text('稍后处理')").click()

    page.locator("#box_checkpoint [data-act='enter-reader']").click()
    expect(page.locator("#rd_main")).to_be_visible(timeout=10000)
    expect(page.locator("#rd_content")).not_to_be_empty()
    # 过滤正常 SSE 结束的 ERR_ABORTED
    non_sse_errors = [e for e in errors if not ("/stage/stream/" in e and "ERR_ABORTED" in e)]
    assert len(non_sse_errors) == 0, f"改名落盘跳转阅读器出现错误: {non_sse_errors}"


def test_og_choose_trope_updates_story_core(page, live_server):
    """验证切换灵感脑洞卡片及换一批后，同步更新书名、一句话创意、题材与设定速览，且尊重字段锁定。"""
    errors = _attach_error_listeners(page)
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")

    expect(page.locator("#val_title")).to_have_value("微醺心跳定律")

    # 1. 选择第 2 张静态脑洞卡，书名、一句话创意与设定速览应立即切换
    page.locator("#trope_cards_container .og-trope").nth(1).click()
    expect(page.locator("#val_title")).to_have_value("年少暗恋者的逆袭重逢")
    expect(page.locator("#val_logline")).to_have_value(re.compile("学生时代默默守护的小透明"))
    expect(page.locator("#ov_logline")).to_contain_text("学生时代默默守护的小透明")

    # 2. 锁定一句话创意后点击换一批，书名与题材切换但已锁定创意保留
    page.locator("#lock_logline").click()
    page.locator("#btn_refresh_tropes").click()
    expect(page.locator("#val_title")).to_have_value("深空守望者", timeout=10000)
    expect(page.locator("#val_genre")).to_have_value("科幻未来")
    expect(page.locator("#val_logline")).to_have_value(re.compile("学生时代默默守护的小透明"))

    # 3. 解锁后点击换一批后的第 2 张卡，创意随之更新
    page.locator("#lock_logline").click()
    page.locator("#trope_cards_container .og-trope").nth(1).click()
    expect(page.locator("#val_title")).to_have_value("错位温度")
    expect(page.locator("#val_logline")).to_have_value(re.compile("因家族联姻协议同住屋檐下"))
    assert len(errors) == 0, f"切换灵感脑洞出现错误: {errors}"









def test_checkpoint_zero_and_actual_anchors(page, live_server):
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.evaluate("""() => {
      window.actions = [];
      window.api = async (url, method, body) => {
        if (body?.action === 'evaluate') return { data: { goal_achievement_pct: 0,
          suggested_next_stage_adjustments: { recommended_stage_goal: 'goal2',
          recommended_main_obstacle: 'obstacle2', recommended_climax_hook: 'hook2',
          recommended_transition: 'transition2' } } };
        if (body?.action === 'accept_and_writeback') actions.push(body);
        return { data: { next_stage_index: 2 } };
      };
      return openCheckpointModal(1);
    }""")
    assert page.locator("#checkpoint_report_body strong").text_content() == "0%"
    page.evaluate("acceptCheckpointWriteback()")
    next_vol = page.evaluate("actions[0].spec_modifications.stages[1]")
    assert next_vol["anchors"] == {"stage_goal": "goal2", "main_obstacle": "obstacle2",
                                   "climax_hook": "hook2", "transition_springboard": "transition2"}
    assert page.locator("#st2_a4").text_content() == "transition2"
    page.evaluate("openCheckpointModal(2)")
    page.evaluate("acceptCheckpointWriteback()")
    assert page.evaluate("actions.length") == 1


def _start_disconnected_stage(page, live_server):
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.evaluate("""async () => {
      window.goToStep(4, 1);
      window.hits = 0;
      window.sources = [];
      window.EventSource = class {
        constructor() { this.handlers = {}; sources.push(this) }
        addEventListener(type, fn) { this.handlers[type] = fn }
        close() { this.closed = true }
      };
      window.api = async url => {
        if (url.endsWith('/start')) return {data:{job_id:'retry1',stream_url:'/stream'}};
        if (url.includes('/status/')) {
          if (++hits === 1) throw Error('offline');
          return {data:{job_id:'retry1',stage_index:1,is_active:true,status:'writing'}};
        }
        return {data:{}};
      };
      await startStageExecution(1);
    }""")


def test_running_stage_switch_keeps_control(page, live_server):
    _start_disconnected_stage(page, live_server)
    page.select_option("#st4_stage_sel", "2")
    assert page.locator("#st4_stage_sel").input_value() == "1"
    assert page.evaluate("!sources[0].closed")
    page.evaluate("sources[0].handlers.error({data:JSON.stringify({data:{error:'stop'}})})")
    assert page.evaluate("JSON.parse(localStorage.novel_og_studio_draft_v2).activeJobId") is None
    expect(page.locator("#runner_progress_text")).to_contain_text("失败")
    page.select_option("#st4_stage_sel", "2")
    assert page.locator("#st4_stage_sel").input_value() == "2"


def test_stage_disconnect_retries_and_finishes(page, live_server):
    _start_disconnected_stage(page, live_server)
    page.evaluate("sources[0].handlers.error({})")
    page.wait_for_function("sources.length === 2", timeout=6500)
    page.evaluate("sources[0].handlers.cancelled({})")
    assert page.evaluate("JSON.parse(localStorage.novel_og_studio_draft_v2).activeJobId") == "retry1"
    page.evaluate("sources[1].handlers.stage_complete({})")
    expect(page.locator("#box_checkpoint")).to_be_visible()
    assert page.evaluate("JSON.parse(localStorage.novel_og_studio_draft_v2).activeJobId") is None


def test_stage_cache_follows_title_stage_and_reload(page, live_server):
    page.route("**/api/novel/original/stage/beats", lambda r: r.fulfill(json={
        "data": {"beats": [{"title": "stage-" + str(r.request.post_data_json["stage_index"])}]}}))
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.evaluate("goToStep(4,1)")
    page.evaluate("regenerateStageBeats(1)")
    assert "stage-1" in page.locator("#beats_list").text_content()
    page.evaluate("selectStage(2)")
    assert page.locator("#beats_list li").count() == 0
    page.evaluate("regenerateStageBeats(2)")
    page.evaluate("selectStage(1)")
    assert "stage-1" in page.locator("#beats_list").text_content()
    page.reload()
    expect(page.locator("#beats_list")).to_contain_text("stage-1")
    page.evaluate("goToStep(1)")
    page.fill("#val_title", "Different")
    assert page.locator("#beats_list li").count() == 0
    assert page.evaluate("JSON.parse(localStorage.novel_og_studio_draft_v2).beatsByStage") == {}


def test_late_beats_do_not_cross_stages(page, live_server):
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.evaluate("""() => {
      const orig = window.api;
      window.api = (url,...args) => url.endsWith('/stage/beats') ?
        new Promise(r=>{ window.finishBeats = r; }) : orig(url,...args);
      goToStep(4,1);
      window.pendingBeats = regenerateStageBeats(1);
    }""")
    page.wait_for_function("typeof finishBeats === 'function'")
    page.evaluate("""async () => {
      selectStage(2);
      finishBeats({data:{beats:[{title:'stale-probe'}]}});
      await pendingBeats;
    }""")
    assert "stale-probe" not in page.locator("#beats_list").text_content()


def test_runner_keeps_own_draft_identity(page, live_server):
    _start_disconnected_stage(page, live_server)
    title = page.input_value("#val_title")
    page.evaluate("""() => {
      loadDemo('fantasy');
      document.getElementById('og_drafts_new_btn').click();
      const field = document.getElementById('val_title');
      field.value = 'Other';
      field.dispatchEvent(new Event('input', {bubbles:true}));
    }""")
    assert page.input_value("#val_title") == title
    assert page.evaluate("JSON.parse(localStorage.novel_og_studio_draft_v2).activeJobId") == "retry1"
    page.evaluate("sources[0].handlers.cancelled({})")
    page.evaluate("loadDemo('fantasy')")
    assert page.input_value("#val_title") != title


def test_stage_expected_chapters_display_and_put_sync(page, live_server):
    """A1: 分卷预估章数在页面显示、本地草稿与 PUT /spec 载荷中必须保持一致，不得被硬编码 6/8 覆盖。"""
    captured_puts = []

    def handle_spec(route):
        if route.request.method == "PUT":
            captured_puts.append(route.request.post_data_json)
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"code": 200, "data": {}}))
            return
        route.continue_()

    page.route("**/api/novel/original/spec", handle_spec)
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")

    # 载入合成大纲：第 1 卷 9 章、第 2 卷 12 章、第 3 卷 14 章、第 4 卷无预估
    page.evaluate("""() => {
      const draft = {
        novelId: '预估一致性验证',
        activeStation: 3,
        currentStageIndex: 1,
        spec: {
          schema_version: '2.0.0',
          locked_fields: [],
          meta: { title: '预估一致性验证', genre: '都市言情' },
          ideation: { logline: '测试预估章数一致性' },
          worldview: {},
          protagonist: { name: '林舟' },
          characters: [],
          ending: { climax_vision: '圆满收尾' },
          stages: [
            { stage_index: 1, title: '第一卷：开篇', expected_chapters: 9, anchors: { stage_goal: 'g1' } },
            { stage_index: 2, title: '第二卷：升温', expected_chapters: 12, anchors: { stage_goal: 'g2' } },
            { stage_index: 3, title: '第三卷：转折', expected_chapters: '14', anchors: { stage_goal: 'g3' } },
            { stage_index: 4, title: '第四卷：留白', expected_chapters: null, anchors: { stage_goal: 'g4' } },
          ],
        },
      };
      localStorage.setItem('novel_og_studio_draft_v2', JSON.stringify(draft));
    }""")
    page.reload()
    page.wait_for_selector("#view-original.active")

    expect(page.locator(".og-vol[data-stage='1'] .og-vol-meta")).to_contain_text("预估 9 章")
    expect(page.locator(".og-vol[data-stage='2'] .og-vol-meta")).to_contain_text("预估 12 章")
    expect(page.locator(".og-vol[data-stage='3'] .og-vol-meta")).to_contain_text("预估 14 章")
    expect(page.locator(".og-vol[data-stage='4'] .og-vol-meta")).to_contain_text("暂无预估")

    # 触发真实 PUT /api/novel/original/spec
    page.evaluate("goToStep(4, 1); openBeatDrawer(1, false);")
    page.wait_for_function("() => document.querySelectorAll('#beat_drawer').length === 1")
    page.wait_for_timeout(400)
    assert len(captured_puts) >= 1, "应触发 PUT /api/novel/original/spec"
    stages = captured_puts[-1]["spec"]["stages"]
    assert [s["expected_chapters"] for s in stages] == [9, 12, 14, None]

    # 新建空白草稿不得伪造 6/8
    page.evaluate("document.getElementById('og_drafts_new_btn').click()")
    blank_draft = page.evaluate("JSON.parse(localStorage.getItem('novel_og_studio_draft_v2'))")
    assert [s["expected_chapters"] for s in blank_draft["spec"]["stages"]] == [None, None]
    expect(page.locator(".og-vol[data-stage='1'] .og-vol-meta")).to_contain_text("暂无预估")
    expect(page.locator(".og-vol[data-stage='2'] .og-vol-meta")).to_contain_text("暂无预估")


def test_stage_target_chapters_ui_lifecycle(page, live_server):
    """C1/C2 (F01-F23): 目标章节数输入、恢复自动、校验、生效提示、重推同步、全案重置与小屏可用性。"""
    errors = _attach_error_listeners(page)
    captured_puts = []
    beat_actions = []
    beat_mode = {"fail": False, "count": 13}

    def handle_spec(route):
        if route.request.method == "PUT":
            captured_puts.append(route.request.post_data_json)
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"code": 200, "data": {}}))
            return
        route.continue_()

    def handle_beats(route):
        data = route.request.post_data_json or {}
        beat_actions.append((data.get("action"), data.get("stage_index")))
        if beat_mode["fail"]:
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"code": 500, "error": "模拟超时"}))
            return
        beats = [
            {"chapter_offset": i, "title": f"节拍{i}", "beat_type": "setup", "summary": f"s{i}"}
            for i in range(1, beat_mode["count"] + 1)
        ]
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "code": 200, "data": {"stage_index": data.get("stage_index", 1), "beats": beats}
        }))

    deduce_mode = {"fail": False}

    def handle_deduce(route):
        if deduce_mode["fail"]:
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"code": 500, "error": "推演失败"}))
            return
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "code": 200,
            "data": {
                "schema_version": "2.0.0",
                "locked_fields": [],
                "meta": {"title": "全案新书", "genre": "都市言情"},
                "ideation": {"logline": "新梗概"},
                "worldview": {},
                "protagonist": {"name": "新主角"},
                "characters": [],
                "ending": {"climax_vision": "结局"},
                "stages": [
                    {"stage_index": 1, "title": "第一卷：新", "expected_chapters": 9, "target_chapters": None, "anchors": {"stage_goal": "ng1"}},
                    {"stage_index": 2, "title": "第二卷：新", "expected_chapters": 14, "target_chapters": None, "anchors": {"stage_goal": "ng2"}},
                ],
            },
        }))

    page.route("**/api/novel/original/spec", handle_spec)
    page.route("**/api/novel/original/stage/beats", handle_beats)
    page.route("**/api/novel/original/deduce", handle_deduce)

    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.evaluate("goToStep(3)")

    # F01: 默认每卷一个输入框，空值（自动），恢复自动按钮隐藏
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-inp")).to_have_count(1)
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-inp")).to_have_count(1)
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-inp")).to_have_value("")
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-reset")).to_be_hidden()

    # F04-F05: 两卷分别设 10、15，互不影响，保留预估，恢复第 1 卷自动
    v1_inp = page.locator(".og-vol[data-stage='1'] .og-chapter-target-inp")
    v2_inp = page.locator(".og-vol[data-stage='2'] .og-chapter-target-inp")
    v1_inp.fill("10")
    v2_inp.fill("15")
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-reset")).to_be_visible()
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-hint")).to_contain_text("AI 将优先参考此数量规划章节")
    page.locator(".og-vol[data-stage='1'] .og-chapter-target-reset").click()
    expect(v1_inp).to_have_value("")
    expect(v2_inp).to_have_value("15")
    expect(page.locator(".og-vol[data-stage='2'] .og-vol-meta")).to_contain_text("预估 12 章")

    # F06-F07: 新增第三卷 + 重复回填不重复挂载
    page.locator("#btn_add_og_vol").click()
    expect(page.locator(".og-vol[data-stage='3'] .og-chapter-target-inp")).to_have_count(1)
    expect(page.locator(".og-vol[data-stage='3'] .og-chapter-target-inp")).to_have_value("")

    # F08: 刷新后恢复第 2 卷目标 15
    page.reload()
    page.wait_for_selector("#view-original.active")
    page.evaluate("goToStep(3)")
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-inp")).to_have_value("")
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-inp")).to_have_value("15")

    # F18/F22: 改标题、编辑锚点保留目标
    page.evaluate("goToStep(1)")
    page.fill("#val_title", "保留目标测试书")
    page.evaluate("goToStep(3)")
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-inp")).to_have_value("15")
    page.locator(".og-vol[data-stage='2'] [data-act='edit-vol']").click()
    page.locator(".og-vol[data-stage='2'] [data-act='edit-vol']").click()
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-inp")).to_have_value("15")

    # F10-F13: 注入 8 章既有节拍后修改目标 -> 不自动重推、提示下次生效；重推返回 13 章后清除待生效提示
    page.evaluate("""() => {
      const d = JSON.parse(localStorage.getItem('novel_og_studio_draft_v2'));
      d.beatsByStage = { '2': Array.from({ length: 8 }, (_, i) => ({ chapter_offset: i + 1, title: '旧' + (i + 1), summary: 's' })) };
      localStorage.setItem('novel_og_studio_draft_v2', JSON.stringify(d));
    }""")
    page.reload()
    page.wait_for_selector("#view-original.active")
    page.evaluate("goToStep(3)")
    v2_inp = page.locator(".og-vol[data-stage='2'] .og-chapter-target-inp")
    v2_inp.fill("18")
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-hint")).to_contain_text("当前节拍共 8 章，新目标将在下次重新推演时生效")
    page.evaluate("goToStep(4, 2)")
    expect(page.locator("#st4_beats_count")).to_have_text("共 8 章")
    assert beat_actions == []

    # 主动重推失败时保留旧 8 章与待生效提示
    beat_mode["fail"] = True
    page.locator("#btn_regen_beats").click()
    page.wait_for_timeout(300)
    expect(page.locator("#st4_beats_count")).to_have_text("共 8 章")
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-hint")).to_contain_text("新目标将在下次重新推演时生效")

    # 主动重推成功返回 13 章，同步 PUT 包含 target_chapters: 18，提示清除
    beat_mode["fail"] = False
    beat_mode["count"] = 13
    page.locator("#btn_regen_beats").click()
    expect(page.locator("#st4_beats_count")).to_have_text("共 13 章")
    assert captured_puts[-1]["spec"]["stages"][1]["target_chapters"] == 18
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-hint")).not_to_contain_text("新目标将在下次重新推演时生效")
    page.evaluate("goToStep(3)")
    expect(v2_inp).to_have_value("18")

    # 恢复自动 -> 出现待生效提示
    page.locator(".og-vol[data-stage='2'] .og-chapter-target-reset").click()
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-hint")).to_contain_text("已恢复自动模式，将在下次重新推演时生效")

    # F14: 非法值 31 与小数 12.5 显示错误并保留上一有效值，阻止同步
    v1_inp = page.locator(".og-vol[data-stage='1'] .og-chapter-target-inp")
    v1_inp.fill("10")
    v1_inp.fill("31")
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-hint")).to_contain_text("请输入 1～30 的整数")
    draft_after_bad = page.evaluate("JSON.parse(localStorage.getItem('novel_og_studio_draft_v2'))")
    assert draft_after_bad["spec"]["stages"][0]["target_chapters"] == 10
    v1_inp.fill("12.5")
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-hint")).to_contain_text("请输入 1～30 的整数")
    puts_before_block = len(captured_puts)
    page.evaluate("goToStep(4, 1)")
    page.locator("#btn_regen_beats").click()
    page.wait_for_timeout(200)
    assert len(captured_puts) == puts_before_block

    # 恢复合法值 10 用于全案失败/成功验证
    page.evaluate("goToStep(3)")
    v1_inp.fill("10")
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-hint")).not_to_contain_text("请输入 1～30")

    # F19: 全案失败保留旧目标
    deduce_mode["fail"] = True
    page.evaluate("openChainedModal()")
    page.wait_for_timeout(300)
    page.evaluate("closeChainedModal()")
    expect(v1_inp).to_have_value("10")

    # F17/F20: 全案成功恢复自动，保留新预估
    deduce_mode["fail"] = False
    page.evaluate("openChainedModal()")
    page.wait_for_timeout(900)
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-inp")).to_have_value("")
    expect(page.locator(".og-vol[data-stage='2'] .og-chapter-target-inp")).to_have_value("")
    expect(page.locator(".og-vol[data-stage='1'] .og-vol-meta")).to_contain_text("预估 9 章")
    expect(page.locator(".og-vol[data-stage='2'] .og-vol-meta")).to_contain_text("预估 14 章")

    # F23: 小屏视口可用性
    page.set_viewport_size({"width": 390, "height": 844})
    page.evaluate("goToStep(3)")
    v1_inp.fill("7")
    expect(v1_inp).to_be_visible()
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-reset")).to_be_visible()

    # 校验 badInput 与主动清空区分（仅预期两个主动模拟的 500 控制台记录）
    v1_inp.fill("")
    v1_inp.focus()
    page.keyboard.type("e")
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-hint")).to_contain_text("请输入 1～30 的整数")
    page.locator(".og-vol[data-stage='1'] .og-chapter-target-reset").click()
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-hint")).to_contain_text("留空由 AI 根据剧情自主规划")

    unexpected_errors = [e for e in errors if "status of 500 (Internal Server Error)" not in e]
    assert unexpected_errors == [], f"Unexpected console/page errors: {unexpected_errors}"
    assert len(errors) == 2, f"Expected exactly 2 simulated 500 errors, got: {errors}"


