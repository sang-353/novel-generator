"""修改分支起点时废弃旧分析与小样。"""
from playwright.sync_api import expect


def test_source_cutoff_invalidates_profile_and_reaches_variants(page, live_server, test_env_setup, monkeypatch):
    # 本地通用模型替身对风格请求返回正文，此处提供有效的分析响应。
    def fake_chat(messages, **kwargs):
        return ('{"文风":"简洁","variants":[{"title":"甲"},{"title":"乙"}]}', "stop")
    monkeypatch.setattr(test_env_setup["app_module"], "chat", fake_chat)
    page.goto(live_server + "/#continuation")
    page.fill("#ct_source_title", "分支样例")
    page.fill("#ct_source_text", "第一段\n\n第二段\n\nFUTURE_ONLY")
    page.click("#btn_analyze")
    expect(page.locator("#ct_style_card")).to_be_visible(timeout=15000)
    page.fill("#ct_start_para", "2")
    expect(page.locator("#ct_style_card")).to_be_hidden()
    with page.expect_request("**/api/analyze") as request:
        page.click("#btn_analyze")
    assert request.value.post_data_json["start_para"] == 2
    expect(page.locator("#ct_style_card")).to_be_visible(timeout=15000)
    with page.expect_request("**/api/generate-variants") as variant:
        page.click("#btn_continue_variants")
    assert variant.value.post_data_json["start_para"] == 2
    page.fill("#ct_start_para", "1")
    expect(page.locator("#ct_variants_wrap")).to_be_hidden()
