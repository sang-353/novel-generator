"""中短篇写作台。隔离数据目录，无需真实书稿或模型。"""
from playwright.sync_api import expect


def test_short_fiction_offline(page, live_server):
    page.goto(live_server)
    page.locator('[data-view="short"]').click()
    expect(page.locator("#view-short")).to_be_visible()
    expect(page.locator("#sf_chapters option")).to_have_count(4)
    assert page.input_value("#sf_body").startswith("我在车站失物招领处")
    page.fill("#sf_body", "新 稿\n两字")
    page.click("#sf_next")
    expect(page.locator("#sf_body")).to_have_value("")
    page.fill("#sf_body", "次章")
    page.select_option("#sf_chapters", "0")
    expect(page.locator("#sf_body")).to_have_value("新 稿\n两字")
    expect(page.locator("#sf_total")).to_contain_text("6 / 12,000 字")

    page.fill("#sf_goal", "9999")
    page.click("#sf_split")
    expect(page.locator("#sf_chapters option")).to_have_count(4)
    page.fill("#sf_goal", "100000")
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#sf_split")
    expect(page.locator("#sf_chapters option")).to_have_count(34)
    expect(page.locator("#sf_body")).to_have_value("新 稿\n两字")
    page.select_option("#sf_chapters", "33")
    expect(page.locator("#sf_next")).to_be_disabled()
    page.fill("#sf_body", "结局")
    page.fill("#sf_goal", "10000")
    page.click("#sf_split")
    expect(page.locator("#sf_body")).to_have_value("结局")
    expect(page.locator("#sf_chapters option")).to_have_count(34)

    page.once("dialog", lambda dialog: dialog.dismiss())
    page.click("#sf_new")
    expect(page.locator("#sf_body")).to_have_value("结局")
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#sf_new")
    expect(page.locator("#sf_body")).to_have_value("")
    expect(page.locator("#sf_title")).to_have_value("")
    expect(page.locator("#sf_chapters option")).to_have_count(4)
    page.locator('[data-view="original"]').click()
    expect(page.locator("#view-original")).to_be_visible()


def test_short_fiction_preview_restore_and_export(page, live_server):
    calls = []
    outline = ["来电", "登车", "查证", "告别"]

    def respond(route):
        data = route.request.post_data_json
        calls.append(data)
        if data["action"] == "plan":
            route.fulfill(json={"beats": outline})
        elif len(calls) == 4:
            route.fulfill(status=502, json={"error": "临时失败，请重试"})
        else:
            route.fulfill(json={"text": "她只说了一句。<em>别回头。</em>"})

    page.route("**/api/novel/original/short*", respond)
    page.goto(live_server + "/#short")
    expect(page.locator("#view-short")).to_be_visible()
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#sf_new")
    page.fill("#sf_title", "值班簿")
    page.fill("#sf_hook", "明天的电话")
    page.fill("#sf_end", "电话来自另一个人")
    page.fill("#sf_body", "原文")
    page.click("#sf_plan")
    expect(page.locator("#sf_preview")).to_have_value("第 1 章　来电\n\n第 2 章　登车\n\n第 3 章　查证\n\n第 4 章　告别")
    expect(page.locator("#sf_body")).to_be_disabled()
    page.click("#sf_accept")
    expect(page.locator("#sf_beat")).to_have_value("来电")
    expect(page.locator("#sf_body")).to_have_value("原文")

    page.click("#sf_next")
    page.click("#sf_write")
    expect(page.locator("#sf_review")).to_be_visible()
    assert calls[-1]["tail"] == "原文"
    assert calls[-1]["beats"] == outline
    assert calls[-1]["index"] == 1
    page.click("#sf_discard")
    expect(page.locator("#sf_body")).to_have_value("")
    page.fill("#sf_body", "车门开了。")
    page.click("#sf_write")
    page.click("#sf_accept")
    assert calls[-1]["tail"] == "车门开了。"
    body = "车门开了。\n\n她只说了一句。<em>别回头。</em>"
    expect(page.locator("#sf_body")).to_have_value(body)
    page.reload()
    expect(page.locator("#sf_body")).to_have_value(body)
    expect(page.locator("#sf_chapters")).to_have_value("1")
    expect(page.locator("#sf_beat")).to_have_value("登车")
    expect(page.locator("#sf_title")).to_have_value("值班簿")
    page.click("#sf_write")
    expect(page.locator("#sf_status")).to_contain_text("临时失败")
    expect(page.locator("#sf_body")).to_be_editable()
    expect(page.locator("#sf_body")).to_have_value(body)
    with page.expect_download() as download:
        page.click("#sf_export")
    assert download.value.suggested_filename == "值班簿.txt"
    assert download.value.path().read_text(encoding="utf-8") == "值班簿\n\n第 1 章\n\n原文\n\n第 2 章\n\n" + body


def test_short_fiction_mobile_flow(page, live_server):
    page.set_viewport_size({"width": 375, "height": 810})
    page.goto(live_server + "/#short")
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#sf_new")
    expect(page.locator("#sf_beat")).to_have_value("")
    page.fill("#sf_goal", "12001")
    page.click("#sf_split")
    expect(page.locator("#sf_chapters option")).to_have_count(5)
    assert sum(int(s.split("　")[1].split(" ")[0].replace(",", ""))
               for s in page.locator("#sf_chapters option").all_text_contents()) == 12001
    assert page.locator("#view-short").evaluate("el => el.scrollWidth <= el.clientWidth")
    expect(page.locator("#sf_total")).to_contain_text("12,001")
    page.click("#sf_write")
    expect(page.locator("#sf_hook")).to_be_focused()
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#sf_example")
    expect(page.locator("#sf_chapters option")).to_have_count(4)
