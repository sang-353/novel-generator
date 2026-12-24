
def test_new_reader_submits_stable_identity(page, live_server, test_env_setup):
    backend = test_env_setup["app_module"]
    p = backend.NOVELS_DIR / "IdReader.md"
    backend.write_novel(p, {}, [{"title":"A","content":"body"}])
    page.goto(live_server + "/#read/IdReader/0")
    page.wait_for_function("readerData?.chapters[0]?.content")
    page.locator("#rd_edit_btn").evaluate("b=>b.click()")
    page.fill("#rd_edit_body_inp", "updated")
    with page.expect_request("**/api/novels/IdReader/chapter/0") as req:
        page.click("#rd_edit_save_btn")
    meta = backend.read_meta_only(p)
    assert req.value.post_data_json["chapter_id"] == meta["snapshot_chapters"]["0"]
    assert req.value.post_data_json["book_id"] == meta["snapshot_book_id"]


def test_manual_beats_survive_rename_and_draft_save(page, live_server):
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.route("**/stage/beats", lambda route: route.fulfill(json={"data":{"beats":[{"title":"before"}]}}))
    page.evaluate("goToStep(4,1)")
    page.evaluate("openBeatDrawer(1)")
    page.locator(".og-beat-title-inp").first.fill("manual")
    page.evaluate("closeBeatDrawer(); goToStep(1)")
    page.fill("#val_title","Renamed")
    cache = page.evaluate("JSON.parse(localStorage.novel_og_studio_draft_v2)")
    assert cache["beatsByStage"]["1"][0]["title"] == "manual"
    page.evaluate("saveOgDraftToBox(true)")
    draft = page.evaluate("JSON.parse(localStorage.novel_og_studio_draft_v2).draftId")
    saved = page.request.get(live_server + "/api/novel/original/drafts/" + draft).json()["data"]
    assert saved["beatsByStage"]["1"][0]["title"] == "manual"
    page.reload()
    page.wait_for_function("document.querySelector('#beats_list').textContent.includes('manual')")


def test_beat_save_error_and_empty_keep_drawer_open(page, live_server):
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.evaluate("""async () => {
      const orig = window.api;
      window.attempts = 0;
      window.api = (url,method,body) => {
        if (!url.endsWith('/stage/beats')) return orig(url,method,body);
        if (body.action === 'generate') return Promise.resolve({data:{beats:[{title:'A'}]}});
        attempts++;
        return Promise.reject(Error('busy'));
      };
      goToStep(4,1);
      await openBeatDrawer(1);
    }""")
    page.fill(".og-beat-title-inp", "edit")
    page.evaluate("confirmBeatDrawer()")
    assert page.locator("#beat_drawer").is_visible()
    assert page.input_value(".og-beat-title-inp") == "edit"
    page.locator("[data-beat-act=remove]").click()
    page.evaluate("confirmBeatDrawer()")
    assert page.locator("#beat_drawer").is_visible()
    assert page.evaluate("attempts") == 1


def test_late_variant_request_cannot_replace_new_choice(page, live_server):
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.evaluate("""async () => {
      const orig = window.api;
      const answers = [];
      window.api = (path,...args) => path.endsWith('generate-variants') ?
        new Promise(resolve => answers.push(resolve)) : orig(path,...args);
      roundNovelName = 'first';
      const old = runRoundVariantsFlow();
      cleanupRoundModalState();
      roundNovelName = 'next';
      const fresh = runRoundVariantsFlow();
      answers[1]({variants:[{title:'fresh',preview:'new'}]});
      await fresh;
      answers[0]({variants:[{title:'late',preview:'old'}]});
      await old;
    }""")
    text = page.locator("#rm_variants_cards").text_content()
    assert "fresh" in text and "late" not in text


def test_replace_ui_checks_preview_version(page, live_server):
    url = live_server + "/api/novels/PreviewGuard"
    assert page.request.post(live_server + "/api/novels/import-txt", data={
        "title":"PreviewGuard", "text":"old"}).ok
    page.goto(live_server + "/#read/PreviewGuard/0")
    page.wait_for_function("readerData?.chapters[0]?.content")
    page.click("#rd_search_replace_btn")
    page.fill("#sr_find_input","old")
    page.fill("#sr_replace_input","new")
    page.evaluate("runSearchReplace(true)")
    assert page.request.post(url+"/chapter/0", data={"content":"old edited"}).ok
    page.once("dialog",lambda dialog:dialog.accept())
    with page.expect_response(url + "/search-replace") as result:
        page.evaluate("runSearchReplace(false)")
    assert result.value.status == 409
    assert page.request.get(url).json()["chapters"][0]["content"] == "old edited"
