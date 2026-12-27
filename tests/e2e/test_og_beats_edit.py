"""E2E tests for Original Studio beat drawer caching and manual editing."""

import json
from playwright.sync_api import expect

from tests.e2e.conftest import PageMonitor


def test_beat_drawer_no_redundant_regen_and_manual_edit(page, live_server):
    """验证：1) 首次打开生成1次，二次打开不重推；2) 支持手动编辑/增删并保存；3) 点重新推演才再次生成。"""
    monitor = PageMonitor(page, "og_beats_edit")
    beat_calls = []

    def handle_beats(route):
        req = route.request
        data = req.post_data_json or {}
        action = data.get("action") or "generate"
        st_idx = int(data.get("stage_index") or 1)
        beat_calls.append((action, st_idx))
        if action == "save":
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({
                    "code": 200,
                    "msg": "beats saved",
                    "data": {"stage_index": st_idx, "beats": data.get("beats") or []},
                }),
            )
            return
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({
                "code": 200,
                "msg": "beats generated",
                "data": {
                    "stage_index": st_idx,
                    "beats": [
                        {"chapter_offset": 1, "title": "第1章 原有节拍", "beat_type": "setup", "summary": "初始梗概", "planted_clues": []},
                        {"chapter_offset": 2, "title": "第2章 阶段爆发", "beat_type": "climax", "summary": "高潮梗概", "planted_clues": []},
                    ],
                },
            }),
        )

    page.route("**/api/novel/original/stage/beats", handle_beats)
    page.goto(live_server)
    page.wait_for_load_state("networkidle")

    page.locator("#step_tab_4").click()
    page.wait_for_timeout(200)

    # 1. 首次打开抽屉 -> 触发 1 次 generate
    page.locator("#station_4 button:has-text('在抽屉中编辑')").click()
    expect(page.locator("#beat_drawer")).to_be_visible()
    expect(page.locator("#beat_items_list .og-beat")).to_have_count(2)
    assert [c for c in beat_calls if c[0] == "generate"] == [("generate", 1)]

    # 2. 关闭后再次打开 -> 命中缓存，不触发 generate
    page.locator("#beat_drawer button[aria-label='关闭']").click()
    expect(page.locator("#beat_drawer")).to_be_hidden()
    page.locator("#station_4 button:has-text('在抽屉中编辑')").click()
    expect(page.locator("#beat_drawer")).to_be_visible()
    expect(page.locator("#beat_items_list .og-beat")).to_have_count(2)
    assert [c for c in beat_calls if c[0] == "generate"] == [("generate", 1)]

    # 3. 手动修改第 1 章标题与梗概，并新增一章，然后点确认节拍
    first_card = page.locator("#beat_items_list .og-beat").first
    first_card.locator(".og-beat-title-inp").fill("第1章 手动修改标题")
    first_card.locator(".og-beat-summary-inp").fill("手动填写的章节梗概")
    page.locator("#btn_add_beat_item").click()
    expect(page.locator("#beat_items_list .og-beat")).to_have_count(3)

    page.locator("#beat_drawer button:has-text('确认节拍')").click()
    expect(page.locator("#beat_drawer")).to_be_hidden()
    assert any(c[0] == "save" for c in beat_calls)
    expect(page.locator("#beats_list li")).to_have_count(3)
    expect(page.locator("#beats_list li").first).to_contain_text("第1章 手动修改标题")

    # 4. 再次打开抽屉并点击「重新推演节拍」-> 显式触发第 2 次 generate
    page.locator("#station_4 button:has-text('在抽屉中编辑')").click()
    page.locator("#beat_drawer button:has-text('重新推演节拍')").click()
    expect(page.locator("#beat_items_list .og-beat")).to_have_count(2)
    assert len([c for c in beat_calls if c[0] == "generate"]) == 2

    monitor.assert_no_errors("og_beats_edit")


def test_target_below_completed_beats_warns_and_preserves(page, live_server):
    """C2: 已完成 10 章而目标设为 6 时允许保存，重推前给非阻断提示并保留已完成节拍，按实际列表计数。"""
    monitor = PageMonitor(page, "og_beats_completed_target")
    toast_messages = []

    def handle_spec(route):
        if route.request.method == "PUT":
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"code": 200, "data": {}}))
            return
        route.continue_()

    def handle_beats(route):
        completed = [
            {"chapter_offset": i, "title": f"已写{i}", "beat_type": "setup", "summary": f"事实{i}", "is_generated": True}
            for i in range(1, 11)
        ]
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "code": 200, "data": {"stage_index": 1, "beats": completed}
        }))

    page.route("**/api/novel/original/spec", handle_spec)
    page.route("**/api/novel/original/stage/beats", handle_beats)
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")

    page.evaluate("""() => {
      window.__toasts = [];
      const orig = window.toast;
      window.toast = (msg) => { window.__toasts.push(String(msg)); if (orig) orig(msg); };
      const d = {
        novelId: '已写保护验证',
        activeStation: 3,
        currentStageIndex: 1,
        beatsByStage: {
          '1': Array.from({ length: 10 }, (_, i) => ({
            chapter_offset: i + 1, title: '已写' + (i + 1), beat_type: 'setup', summary: '事实' + (i + 1), is_generated: true
          }))
        },
        spec: {
          schema_version: '2.0.0',
          locked_fields: [],
          meta: { title: '已写保护验证', genre: '都市言情' },
          ideation: { logline: '测试' },
          worldview: {},
          protagonist: { name: '主角' },
          characters: [],
          ending: { climax_vision: '结局' },
          stages: [{ stage_index: 1, title: '第一卷', expected_chapters: 12, target_chapters: null, anchors: {} }],
        },
      };
      localStorage.setItem('novel_og_studio_draft_v2', JSON.stringify(d));
    }""")
    page.reload()
    page.wait_for_selector("#view-original.active")
    page.evaluate("""() => {
      window.__toasts = [];
      const orig = window.toast;
      window.toast = (msg) => { window.__toasts.push(String(msg)); if (orig) orig(msg); };
      goToStep(3);
    }""")

    inp = page.locator(".og-vol[data-stage='1'] .og-chapter-target-inp")
    inp.fill("6")
    expect(page.locator(".og-vol[data-stage='1'] .og-chapter-target-hint")).to_contain_text("已完成 10 章")

    page.evaluate("goToStep(4, 1)")
    expect(page.locator("#st4_beats_count")).to_have_text("共 10 章")
    page.locator("#btn_regen_beats").click()
    page.wait_for_timeout(300)

    toast_messages = page.evaluate("window.__toasts || []")
    assert any("已完成 10 章" in m and "保留" in m for m in toast_messages), f"未看到非阻断保护提示: {toast_messages}"
    expect(page.locator("#st4_beats_count")).to_have_text("共 10 章")
    expect(page.locator("#beats_list li").first).to_contain_text("已写1")
    monitor.assert_no_errors("og_beats_completed_target")

