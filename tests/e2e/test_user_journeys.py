"""作者旅程。真实页面、路由、任务与临时文件，仅替换模型。"""
import json
import threading
import urllib.parse

import pytest
from playwright.sync_api import expect

from tests.e2e.test_smoke import ensure_sample_novel


@pytest.fixture
def author(page, live_server, monkeypatch, test_env_setup):
    backend = test_env_setup["app_module"]
    state = {"texts": [], "requests": [], "blocked": threading.Event(), "release": threading.Event()}
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(12000)
    page.set_viewport_size({"width": 1540, "height": 950})
    def model(messages, **opts):
        system = messages[0]["content"]
        prompt = "\n".join(m["content"] for m in messages)
        state["requests"].append(prompt)
        if "只返回 JSON 数组" in system:
            return "[]", "stop"
        if "剧情小样" in system:
            return json.dumps({"variants": [{"id": i, "title": "方向"+i, "preview":"改走"+i}
                                             for i in ("A","B")]}), "stop"
        if not opts.get("stream"):
            return json.dumps({"文风":"平实", "人物表":[], "当前剧情状态":"船入港"}), "stop"
        n = len(state["texts"]) + 1
        state["texts"].append(prompt)
        if n == state.get("block"):
            state["blocked"].set()
            assert state["release"].wait(25), "取消请求没有到达"
        if n == state.get("fail"):
            raise RuntimeError("合成模型暂时不可用")
        body = ("山海雨灯雪船"[n-1] * 90) + f"完成标记{n}"
        text = f"第{n}章 风向{n}\n{body}"
        opts["on_chunk"](text)
        return text, "stop"
    monkeypatch.setattr(backend, "chat", model)
    page.goto(live_server + "/#continuation")
    yield state
    state["release"].set()
    assert not errors, errors


def source(page, name):
    page.fill("#ct_source_title", name)
    page.fill("#ct_source_text", "旧信抵港。\n\n船长失踪。\n\n隐藏结局XYZ")
    page.fill("#ct_start_para", "2")
    page.fill("#ct_chapters", "1")


def completed(page):
    expect(page.locator("#ct_progress_text")).to_have_text("生成完成", timeout=20000)
    expect(page.locator("#rm_start")).to_be_enabled()
    page.click("#rm_cancel")
    page.click("#ct_open_reader")
    expect(page.locator("#rd_main")).to_be_visible()


def test_u02_file_variants_continue_rewrite(author, page):
    page.fill("#ct_source_title", "雾港远航")
    page.set_input_files("#ct_file", {"name":"雾港.md","mimeType":"text/markdown",
                                    "buffer":"旧信抵港。\n\n船长失踪。\n\n隐藏结局XYZ".encode()})
    expect(page.locator("#ct_source_text")).to_have_value("旧信抵港。\n\n船长失踪。\n\n隐藏结局XYZ")
    page.fill("#ct_start_para","2")
    page.fill("#ct_chapters","1")
    page.click("#btn_analyze")
    expect(page.locator("#ct_style_card")).to_be_visible()
    page.fill("#ct_bible_setting", "潮汐城")
    page.click("#btn_continue_variants")
    page.locator("#ct_variants_cards .variant-select-btn").nth(1).click()
    completed(page)
    page.select_option("#rd_chapter_sel", "1")
    expect(page.locator("#rd_content")).to_contain_text("完成标记1")
    assert "改走B" in author["texts"][0] and "潮汐城" in author["texts"][0]
    page.click("#rd_continue")
    page.fill("#rm_instruction", "追踪旧信")
    page.click("#rm_start")
    expect(page.locator("#round_modal")).to_be_hidden(timeout=20000)
    expect(page.locator("#rd_chapter_sel option")).to_have_count(3)
    page.select_option("#rd_chapter_sel","2")
    expect(page.locator("#rd_content")).to_contain_text("完成标记2")
    page.click("#rd_more_toggle")
    page.click("#rd_rewrite_m")
    page.fill("#rm_instruction","切换视角")
    page.click("#rm_start")
    expect(page.locator("#round_modal")).to_be_hidden(timeout=20000)
    expect(page.locator("#rd_content")).to_contain_text("完成标记3")
    page.reload()
    expect(page.locator("#rd_content")).to_contain_text("完成标记3")
    assert "追踪旧信" in author["texts"][1]
    assert "切换视角" in author["texts"][2] and "完成标记2" not in author["texts"][2]
    assert all("隐藏结局XYZ" not in m for m in author["requests"])


def test_u03_fanfic_next_round(author, page):
    source(page,"雾港分歧")
    page.select_option("#ct_mode","fanfic")
    page.fill("#ct_twist","船长从未失踪")
    page.click("#btn_continue")
    expect(page.locator("#rm_title")).to_contain_text("本轮续写完成",timeout=18000)
    page.fill("#rm_instruction","继续调查")
    page.click("#rm_start")
    expect(page.locator("#round_modal")).to_be_hidden(timeout=20000)
    page.click("#ct_open_reader")
    expect(page.locator("#rd_chapter_sel option")).to_have_count(3)
    assert len(author["texts"]) == 2
    assert all("隐藏结局XYZ" not in m for m in author["requests"])
    assert all("船长从未失踪" in m for m in author["texts"])


@pytest.mark.parametrize("cause", ["block", "fail"])
def test_u04_resume_from_shelf(author, page, cause):
    name = "再启航" + cause
    source(page, name)
    page.fill("#ct_chapters", "2")
    author[cause] = 2
    page.click("#btn_continue")
    if cause == "block":
        try:
            assert author["blocked"].wait(12)
            with page.expect_response(lambda r: r.url.endswith("/cancel")) as cancel:
                page.click("#ct_cancel_job")
            assert cancel.value.ok
        finally:
            author["release"].set()
        expect(page.locator("#ct_progress_text")).to_contain_text("取消")
    else:
        expect(page.locator("#ct_progress_text")).to_contain_text("失败")
    page.click(".nav[data-view=library]")
    page.locator(".book-card").filter(has_text=name).locator("[data-act=read]").click()
    expect(page.locator("#rd_chapter_sel option")).to_have_count(2)
    page.once("dialog",lambda d:d.accept())
    page.click("#rd_resume")
    expect(page.locator("#rm_title")).to_contain_text("本轮续写完成",timeout=18000)
    page.click("#rm_cancel")
    page.reload()
    expect(page.locator("#rd_chapter_sel option")).to_have_count(3)
    for index, tag in (("1","完成标记1"),("2","完成标记3")):
        page.select_option("#rd_chapter_sel",index)
        expect(page.locator("#rd_content")).to_contain_text(tag)
    assert len(author["texts"]) == 3


def test_u05_saved_style_reaches_generation(author, page):
    page.click(".nav[data-view=settings]")
    expect(page.locator("#prompt_template_pills .active")).to_be_visible()
    page.click("#btn_test")
    expect(page.locator("#st_status")).to_contain_text("连接正常")
    page.fill("#prompt_custom_instruction","用短句写潮汐_J5")
    page.click("#btn_save_prompt_settings")
    expect(page.locator("#prompt_settings_status")).to_have_text("已保存！")
    page.once("dialog",lambda d:d.accept())
    page.click("#btn_clear_cache")
    expect(page.locator("#cache_stats")).to_contain_text("0 项")
    page.click(".nav[data-view=continuation]")
    source(page, "模板效力")
    page.click("#btn_continue")
    completed(page)
    assert "用短句写潮汐_J5" in author["texts"][0]


def import_pair(page, live_server, name):
    page.set_default_timeout(12000)
    page.goto(live_server+"/#library")
    page.click("#lib_import_btn")
    page.fill("#im_title_inp", name)
    page.fill("#im_text_inp","第一章 小径\n青石有雨。\n\n第二章 风灯\n破庙有灯。")
    page.click("#im_confirm_btn")
    expect(page.locator("#rd_main")).to_be_visible()
    expect(page.locator("#rd_chapter_sel option")).to_have_count(2)


def test_u06_reader_options_volume_and_batch(page, live_server):
    import_pair(page, live_server, "分卷练习")
    expect(page.locator("#rd_content")).to_contain_text("青石")
    page.click("#rd_settings_toggle")
    current = int(page.input_value("#rd_font_range"))
    page.click("#rd_font_plus")
    expect(page.locator("#rd_font_range")).to_have_value(str(current+1))
    page.reload()
    page.click("#rd_settings_toggle")
    expect(page.locator("#rd_font_range")).to_have_value(str(current+1))
    page.click("#rd_reset_btn")
    expect(page.locator("#rd_font_range")).to_have_value(str(current))
    page.keyboard.press("Escape")
    page.select_option("#rd_chapter_sel","1")
    expect(page.locator("#rd_content")).to_contain_text("破庙")
    page.click("#rd_toc_add_vol_btn")
    page.fill("#rd_inline_input","第二卷 渡口")
    page.click("#rd_inline_confirm_btn")
    expect(page.locator("#rd_toc_list")).to_contain_text("渡口")
    page.reload()
    expect(page.locator("#rd_toc_list")).to_contain_text("渡口")
    page.once("dialog",lambda d:d.accept())
    page.click("#rd_toc_realign_btn")
    page.wait_for_load_state("networkidle")
    page.click("#rd_toc_batch_btn")
    page.click("#rd_toc_batch_all")
    page.click("#rd_toc_batch_inv")
    expect(page.locator("#rd_toc_batch_del")).to_be_disabled()
    page.locator("#rd_toc_list input[type=checkbox]").last.check()
    page.once("dialog",lambda d:d.accept())
    page.click("#rd_toc_batch_del")
    expect(page.locator("#rd_chapter_sel option")).to_have_count(1)
    page.reload()
    expect(page.locator("#rd_chapter_sel option")).to_have_count(1)


def test_u07_find_and_sidebar(author, page, live_server):
    import_pair(page, live_server, "追风旅程")
    expect(page.locator("#rd_content")).to_contain_text("青石")
    page.fill("#rd_toc_filter", "破庙")
    page.click("#rd_toc_search")
    page.click("#rd_toc_list .toc-hit")
    expect(page.locator("#rd_content")).to_contain_text("破庙")
    page.click("#rd_ast_tab_continue")
    page.fill("#ast_ct_chapters","1")
    page.fill("#ast_ct_instruction","找回佩剑")
    page.click("#btn_ast_trigger_variants")
    page.locator("#ast_variants_cards .variant-choose-btn").first.click()
    expect(page.locator("#ast_ct_instruction")).to_have_value("找回佩剑\n【选用剧情走向】：方向A。改走A")
    page.click("#btn_ast_start_continue")
    expect(page.locator("#rd_chapter_sel option")).to_have_count(3,timeout=20000)
    page.select_option("#rd_chapter_sel","2")
    expect(page.locator("#rd_content")).to_contain_text("完成标记1")
    assert "改走A" in author["texts"][0]


def test_u08_existing_fanfic_and_rewrite(author, page):
    source(page, "同人旧书")
    page.select_option("#ct_mode","fanfic")
    page.fill("#ct_twist","主人公改为船医")
    page.click("#btn_continue")
    completed(page)
    name = page.locator("#ct_open_reader").get_attribute("data-novel")
    page.click("#rd_back")
    page.click(".nav[data-view=continuation]")
    page.select_option("#ct_existing_sel",name)
    page.click("#ct_open_round_btn")
    page.fill("#rm_instruction","出海")
    page.click("#rm_start")
    expect(page.locator("#round_modal")).to_be_hidden(timeout=20000)
    page.click(".nav[data-view=library]")
    page.locator(".book-card").filter(has_text=name).locator("[data-act=read]").click()
    expect(page.locator("#rd_chapter_sel option")).to_have_count(3)
    page.select_option("#rd_chapter_sel","2")
    page.click("#rd_more_toggle")
    page.click("#rd_rewrite_m")
    page.click("#rm_start")
    expect(page.locator("#round_modal")).to_be_hidden(timeout=20000)
    expect(page.locator("#rd_content")).to_contain_text("完成标记3")
    assert len(author["texts"]) == 3
    assert all("主人公改为船医" in m and "同人创作" in m for m in author["texts"])


def test_u09_settings_direct_and_reload(page, live_server):
    page.goto(live_server+"/#settings")
    expect(page.locator("#prompt_template_pills .active")).to_be_visible()
    page.locator("#prompt_template_pills button").last.click()
    page.fill("#prompt_custom_instruction", "重载后保留J9")
    page.click("#btn_save_prompt_settings")
    expect(page.locator("#prompt_settings_status")).to_have_text("已保存！")
    page.reload()
    expect(page.locator("#prompt_custom_instruction")).to_have_value("重载后保留J9")


def test_u10_reading_preferences(page, live_server):
    name = ensure_sample_novel(page, live_server, "夜读练习")
    page.goto(live_server+"/#read/"+urllib.parse.quote(name)+"/0")
    page.click("#rd_settings_toggle")
    for control in ("#rd_lh_range", "#rd_gap_range", "#rd_measure_range"):
        slider = page.locator(control)
        slider.press("Home")
        expect(slider).to_have_value(slider.get_attribute("min"))
    for button in ("[data-rd-font=serif]", "[data-rd-indent='0']", "[data-rd-theme-btn=night]"):
        page.click(button)
    page.reload()
    page.click("#rd_settings_toggle")
    for control in ("#rd_lh_range", "#rd_gap_range", "#rd_measure_range"):
        slider = page.locator(control)
        expect(slider).to_have_value(slider.get_attribute("min"))
    for button in ("[data-rd-font=serif]", "[data-rd-indent='0']", "[data-rd-theme-btn=night]"):
        assert "on" in page.locator(button).get_attribute("class").split()
    page.click("#rd_immersive_btn")
    assert "rd-immersive" in page.locator("body").get_attribute("class").split()


def test_u11_cancel_analysis_and_retry(author, page, test_env_setup, monkeypatch):
    backend = test_env_setup["app_module"]
    real = backend.chat
    def slow(*args, **kwargs):
        author["blocked"].set()
        assert author["release"].wait(15)
        return real(*args, **kwargs)
    monkeypatch.setattr(backend, "chat", slow)
    source(page, "停读")
    page.fill("#ct_source_text", "旧信新稿第一段。\n\n无人知道明日。\n\n后文")
    page.click("#btn_analyze")
    try:
        assert author["blocked"].wait(10)
        with page.expect_response("**/cancel") as response:
            page.click("#ct_analyze_cancel")
        assert response.value.ok
    finally:
        author["release"].set()
    expect(page.locator("#ct_status")).to_contain_text("已取消", timeout=8000)
    expect(page.locator("#ct_style_card")).to_be_hidden()
    assert len(author["requests"]) == 1
    page.click("#btn_analyze")
    expect(page.locator("#ct_style_card")).to_be_visible()
    assert len(author["requests"]) == 2
    page.click("#btn_reanalyze")
    expect(page.locator("#ct_status")).to_contain_text("缓存")
    page.click("#btn_add_ct_bible_char")
    page.locator("#ct_bible_card .char-name").last.fill("长风")
    page.click("#btn_toggle_ct_bible_raw")
    assert "长风" in page.input_value("#ct_bible_raw")
    page.locator("#ct_bible_card [data-act=del-char]").last.click()
    assert "长风" not in page.input_value("#ct_bible_raw")


def test_u12_customize_selection_and_restore(page, live_server):
    import_pair(page,live_server,"划词验收")
    body = page.locator("#rd_content .chapter-body")
    for action in ("expand","concise","style","custom"):
        # 上次精修关闭后原选区仍在，从原选区拖动会触发浏览器原生拖拽。
        body.click(position={"x": 220, "y": 12})
        body.scroll_into_view_if_needed()
        x, y, end = body.evaluate("""el => {
            const node = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
            while (node.nextNode()) {
                if (!node.currentNode.textContent.includes('青石有雨')) continue;
                const range = document.createRange();
                range.selectNodeContents(node.currentNode);
                const r = range.getBoundingClientRect();
                return [r.left+1, r.top+r.height/2, r.right-1];
            }
            throw Error('没有找到测试正文');
        }""")
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(end, y, steps=8)
        page.mouse.up()
        expect(page.locator("#rd_selection_toolbar")).to_be_visible()
        page.click(f".rd-sel-btn[data-act={action}]")
        expect(page.locator("#rd_assist_modal")).to_be_visible()
        if action == "style":
            page.click("[data-style=古风文雅]")
        if action == "custom":
            page.fill("#rd_assist_custom_input","去掉修饰词")
            page.click("#rd_assist_run_btn")
        expect(page.locator("#rd_assist_result_wrap")).to_be_visible()
        if action != "custom":
            page.click("#rd_assist_close")
    page.click("#rd_assist_retry_btn")
    expect(page.locator("#rd_assist_result_wrap")).to_be_visible()
    page.fill("#rd_assist_result_text","雨停了。")
    page.click("#rd_assist_apply_btn")
    expect(body).to_contain_text("雨停了")
    page.reload()
    expect(body).to_contain_text("雨停了")
    page.click("#rd_history_btn")
    page.once("dialog",lambda d:d.accept())
    page.locator(".snap-restore-btn").first.click()
    expect(body).to_contain_text("青石有雨")
    page.reload()
    expect(body).to_contain_text("青石有雨")


def test_u13_private_roundtrip(page, live_server, test_env_setup, tmp_path, monkeypatch):
    # 只切换本次模拟服务器的配置文件，其他链路的口令状态不受影响。
    backend = test_env_setup["app_module"]
    config = dict(backend.load_config(), privacy={})
    private_config = tmp_path / "isolated.json"
    private_config.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(backend, "CONFIG_FILE", private_config)
    name = "暗夜日记"
    import_pair(page, live_server, name)
    page.click("#rd_back")
    page.click(".nav[data-view=settings]")
    for key in ("pv_new","pv_new2"):
        page.fill("#"+key, "test-only-secret")
    page.click("#pv_save")
    expect(page.locator("#pv_save_status")).to_have_text("已保存")
    page.click(".nav[data-view=library]")
    page.click("#lib_view_table_btn")
    public = page.locator("#lib_tbody tr").filter(has_text=name)
    private = page.locator("#pv_tbody tr").filter(has_text=name)
    def unlock():
        page.fill("#pv_password","test-only-secret")
        page.click("#pv_unlock")
        expect(page.locator("#pv_lock")).to_be_visible()
    unlock()
    public.locator("[data-act=priv]").click()
    expect(public).to_have_count(0)
    expect(private).to_have_count(1)
    page.click("#pv_lock")
    expect(private).to_have_count(0)
    page.reload()
    expect(page.locator("#pv_unlock")).to_be_visible()
    expect(page.locator("#view-library")).not_to_contain_text(name)
    unlock()
    private.locator("[data-act=unpriv]").click()
    expect(private).to_have_count(0)
    page.click("#lib_view_table_btn")
    public.locator("[data-act=open]").click()
    expect(page.locator("#rd_content")).to_contain_text("青石")


def test_u20_draft_json_and_settings_shortcut(page, live_server):
    from tests.test_original_studio_backend import _sample_valid_spec
    spec = _sample_valid_spec()
    spec["meta"]["title"] = "航海草稿恢复"
    page.goto(live_server + "/#original")
    page.click("#btn_og_draft_box")
    page.set_input_files("#og_drafts_import_file", {
        "name":"backup.json", "mimeType":"application/json",
        "buffer": json.dumps({"title":spec["meta"]["title"],"spec":spec}).encode()})
    expect(page.locator("#og_drafts_list")).to_contain_text("航海草稿恢复")
    page.click("#og_drafts_close")
    expect(page.locator("#val_title")).to_have_value("航海草稿恢复")
    page.click("#btn_manage_og")
    expect(page.locator("#view-settings")).to_be_visible()


def test_u21_bible_cross_editor(author, page, live_server):
    name = "设定往返"
    import_pair(page, live_server, name)
    page.click("#rd_more_toggle")
    page.click("#rd_bible_btn_m")
    expect(page.locator("#bm_save")).to_be_enabled()
    page.click("#btn_add_bm_char")
    for field, value in (("name","程雨"),("role","引航员"),("desc","惜字如金"),("goal","找到弟弟")):
        page.locator("#bm_chars .char-"+field).last.fill(value)
    with page.expect_response("**/bible") as saved:
        page.click("#bm_save")
    assert saved.value.ok
    page.reload()
    expect(page.locator("#ast_bible_chars")).to_contain_text("程雨")
    page.click("#btn_add_ast_char")
    page.fill("#cb_name_inp","冬青")
    page.fill("#cb_desc_inp","负责修船")
    page.click("#cb_save_btn")
    page.fill("#ast_bible_setting","临港")
    page.fill("#ast_bible_conflict","风暴")
    page.fill("#ast_bible_tone","简短")
    with page.expect_response("**/bible") as updated:
        page.click("#btn_save_ast_bible")
    assert updated.value.ok
    page.reload()
    page.click("#rd_more_toggle")
    page.click("#rd_bible_btn_m")
    expect(page.locator("#bm_save")).to_be_enabled()
    expect(page.locator("#bm_setting")).to_have_value("临港")
    values = page.locator("#bm_chars input").evaluate_all("inputs=>inputs.map(i=>i.value)")
    assert {"程雨","引航员","惜字如金","找到弟弟","冬青","负责修船"} <= set(values)
    page.click("#bm_cancel")
    page.keyboard.press("Escape")
    page.click("#rd_continue")
    page.click("#rm_start")
    expect(page.locator("#round_modal")).to_be_hidden(timeout=20000)
    assert all(word in author["texts"][-1] for word in ("惜字如金","找到弟弟","负责修船"))


def test_u22_regex_download_navigation(page, live_server):
    import_pair(page, live_server, "正则测试")
    page.click("#rd_next_d")
    expect(page.locator("#rd_content")).to_contain_text("破庙")
    page.click("#rd_prev_d")
    expect(page.locator("#rd_content")).to_contain_text("青石")
    page.click("#rd_toc_tab_outline")
    expect(page.locator("#rd_toc_panel_outline")).to_be_visible()
    page.click("#rd_toc_tab_dirs")
    page.click("#rd_ast_tab_search")
    page.fill("#sr_find_input", "有[雨灯]")
    page.fill("#sr_replace_input","风起")
    page.check("#sr_case_sensitive")
    page.check("#sr_regex")
    page.click("#sr_preview_btn")
    expect(page.locator("#sr_status")).to_contain_text("2 处")
    page.once("dialog",lambda d:d.accept())
    page.click("#sr_execute_btn")
    expect(page.locator("#rd_content")).to_contain_text("青石风起")
    page.click("#rd_more_toggle")
    for suffix in ("txt","md","epub"):
        with page.expect_download() as event:
            page.click("#rd_export_"+suffix+"_m")
        download = event.value
        assert download.suggested_filename.lower().endswith("."+suffix)
        raw = download.path().read_bytes()
        if suffix == "epub":
            assert raw.startswith(b"PK")
        else:
            assert "青石风起".encode() in raw and "破庙风起".encode() in raw


def test_u23_disable_auth_via_password_modal(page, live_server, test_env_setup, tmp_path, monkeypatch):
    backend = test_env_setup["app_module"]
    config = dict(backend.load_config(), web_auth={})
    local = tmp_path / "test-auth.json"
    local.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(backend, "CONFIG_FILE", local)
    page.set_default_timeout(10000)
    page.goto(live_server + "/#settings")
    page.fill("#web_auth_new", "journey-only")
    page.fill("#web_auth_new2", "journey-only")
    page.click("#web_auth_save_btn")
    expect(page.locator("#web_auth_disable_btn")).to_be_visible()
    for action in ("cancel", "confirm"):
        # 关闭自动化兼容的原生提示框，验证普通用户使用的应用内确认路径。
        page.once("dialog", lambda d: d.dismiss())
        page.click("#web_auth_disable_btn")
        expect(page.locator("#security_pwd_modal")).to_be_visible()
        page.fill("#sec_pwd_input", "journey-only")
        page.click("#sec_pwd_toggle_vis")
        expect(page.locator("#sec_pwd_input")).to_have_attribute("type","text")
        page.click("#sec_pwd_"+action+"_btn")
        expect(page.locator("#security_pwd_modal")).to_be_hidden()
        if action == "cancel":
            expect(page.locator("#web_auth_disable_btn")).to_be_visible()
    expect(page.locator("#web_auth_state")).to_contain_text("尚未启用")
    assert not page.request.get(live_server + "/api/auth/status").json()["enabled"]
