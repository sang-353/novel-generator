"""原创计划工作台。页面运行在隔离 Flask 服务，规划接口使用合成结果。"""
from playwright.sync_api import expect


def test_plan_approval_and_recovery(page, live_server):
    calls = []

    def plan(route):
        body = route.request.post_data_json if route.request.method == "POST" else {}
        calls.append(body)
        data = {"version": 0, "progress": {"compact": 16000, "expanded": 29000}}
        if body.get("action") == "approve":
            data.update(version=1, approved=body["spec"], spec=body["spec"],
                        pending_drafts={"original": "卷首原稿", "rewrite": "卷首改稿",
                                        "issues": ["身份揭露过早"], "token": "demo"})
        route.fulfill(json={"data": data})

    page.route("**/api/novel/original/plan*", plan)
    page.goto(live_server)
    page.wait_for_load_state("networkidle")
    page.fill("#val_title", "临时雪山")
    page.click("#step_tab_3")
    page.click("#np_open", timeout=3000)
    page.locator("#np_plan").get_by_label("支线边界").fill("只写登山队")
    page.get_by_role("button", name="确认初稿").click()
    page.click("#step_tab_4")
    expect(page.locator("#np_recovery")).to_contain_text("身份揭露过早")
    assert calls[-1]["spec"]["ideation"]["subplot_boundary"] == "只写登山队"
    assert calls[-1]["confirm"] is True
    page.get_by_role("button", name="采用改稿").click()
    expect(page.locator("#np_recovery")).to_be_empty()
    assert calls[-1]["choice"] == "rewrite" and calls[-1]["token"] == "demo"


def test_plan_approved_beats_and_preview(page, live_server):
    page.goto(live_server)
    page.wait_for_load_state("networkidle")
    page.fill("#val_title", "临时雪山第二册")
    page.click("#step_tab_3")
    page.click("#np_open")
    with page.expect_response(lambda r: r.url.endswith("/original/plan") and r.request.method == "POST") as approved:
        page.locator("#np_plan [data-np=approve]").click()
    assert approved.value.ok, approved.value.text()
    page.click("#step_tab_4")
    page.route("**/api/novel/original/stage/beats", lambda r: r.fulfill(json={"data": {"beats": [
        {"title": "登顶", "summary": "队长登顶", "events": ["攀岩"], "emotion": "释然", "focus": "登山", "clues": []},
    ]}}))
    page.evaluate("openBeatDrawer(1)")
    page.locator("#np_clues [data-np=add]").click()
    page.fill(".np-clue", "雪莲")
    with page.expect_response(lambda r: r.url.endswith("/original/plan")) as approved:
        page.click("#np_clues [data-np=confirm]")
    assert approved.value.ok, approved.value.text()
    expect(page.locator('[data-np-beat="events"]')).to_have_value("攀岩")
    page.fill('[data-np-beat="clues"]', "雪莲")
    with page.expect_request("**/api/novel/original/stage/beats") as saved:
        page.evaluate("confirmBeatDrawer()")
    payload = saved.value.post_data_json
    assert payload["beats"][0]["clues"] == ["雪莲"]
    assert payload["confirm"] is True and payload["version"] == 2
    page.evaluate("openCheckpointModal(1)")
    expect(page.locator("#np_review")).to_be_visible()
    page.locator("#np_review .np-change input").first.check()
    page.locator("#np_review .np-change textarea").first.fill("修改后的衔接")
    page.locator("#np_review [name=mode]").select_option("adapt")
    page.locator("#np_review [data-np=preview]").click()
    expect(page.locator("#np_review .np-preview")).to_contain_text("修改后的衔接")
    page.locator("#np_review [data-np=accept]").click()
    expect(page.locator("#checkpoint_modal")).to_be_hidden()
    expect(page.locator("#st2_a1")).to_have_text("修改后的衔接")
    page.evaluate("openCheckpointModal(2)")
    page.locator("#np_review [name=mode]").select_option("epilogue")
    page.fill('#np_review [name="title"]', "雪山归途")
    page.locator("#np_review [data-np=preview]").click()
    expect(page.locator("#np_review .np-preview")).to_contain_text("雪山归途")
    page.locator("#np_review [data-np=accept]").click()
    expect(page.locator("#checkpoint_modal")).to_be_hidden()
    expect(page.locator("#st4_stage_sel")).to_have_value("3")


def test_diagnose_and_switch_to_fork(page, live_server, test_env_setup):
    backend = test_env_setup["app_module"]
    source = backend.NOVELS_DIR / "小岛.md"
    backend.write_novel(source, {"title": "小岛"}, [{"title": "浅滩", "content": "傍晚，海风掀起木筏。"}])
    untouched = source.read_bytes()
    page.goto(live_server)
    page.wait_for_load_state("networkidle")
    page.click("#step_tab_4")
    page.click("#np_diagnose")
    page.locator("#np_routes select").select_option("小岛")
    page.click("#np_routes [data-np=diagnose]")
    expect(page.locator("#np_routes [name=np-route]")).to_have_count(3)
    page.locator('#np_routes [value="adapt"]').check()
    page.fill('#np_routes [name="copy"]', "小岛新稿")
    page.click("#np_routes [data-np=fork]")
    expect(page.locator("#np_routes [role=status]")).to_contain_text("小岛新稿")
    assert source.read_bytes() == untouched
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#np_routes [data-np=switch]")
    expect(page.locator("#val_title")).to_have_value("小岛新稿")


