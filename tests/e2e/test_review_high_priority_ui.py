"""高优先级复审浏览器用例，仅使用隔离服务。"""


def open_probe(page, live_server, test_env_setup):
    backend = test_env_setup["app_module"]
    path = backend.NOVELS_DIR / "Probe.md"
    backend.write_novel(path, {}, [{"title": "A", "content": "sample"}])
    page.goto(live_server + "/#read/Probe/0")
    page.wait_for_function("readerData?.chapters[0]?.content")
    return backend.read_meta_only(path)["snapshot_book_id"]


def test_round_keeps_book_identity(page, live_server, test_env_setup):
    book = open_probe(page, live_server, test_env_setup)
    page.route("**/api/generate*", lambda r: r.fulfill(status=409, json={"error":"changed"}))
    page.evaluate("openContinueCard('Probe', 'continuation')")
    with page.expect_request("**/api/generate*") as req:
        page.click("#rm_start")
    assert req.value.post_data_json.get("book_id") == book


def test_rewrite_uses_saved_content_revision(page, live_server, test_env_setup):
    open_probe(page, live_server, test_env_setup)
    page.locator("#rd_edit_btn").evaluate("b=>b.click()")
    page.fill("#rd_edit_body_inp", "saved")
    with page.expect_response("**/api/novels/Probe/chapter/0*") as saved:
        page.click("#rd_edit_save_btn")
    page.wait_for_function("!isEditingChapter")
    page.route("**/chapters/rewrite*", lambda r: r.fulfill(status=409, json={"error":"changed"}))
    page.evaluate("openRewriteCard('Probe', 0)")
    with page.expect_request("**/chapters/rewrite*") as req:
        page.click("#rm_start")
    assert req.value.post_data_json["content_revision"] == saved.value.json()["content_revision"]


def test_renamed_beats_need_confirmation_before_generation(page, live_server, test_env_setup, monkeypatch):
    from original_studio import engine
    monkeypatch.setattr(engine, "generate_text", lambda *a, **k: "body")
    monkeypatch.setattr(engine, "chat", lambda *a, **k: ("{}", "stop"))
    monkeypatch.setattr("original_studio.routes.generate_stage_beats", lambda *a, **k: [{"title": "before"}])
    page.goto(live_server)
    page.wait_for_selector("#view-original.active")
    page.fill("#val_title", "BeforeProbe")
    page.evaluate("goToStep(4,1)")
    page.evaluate("openBeatDrawer(1)")
    page.locator(".og-beat-title-inp").first.fill("confirmed")
    page.locator(".og-beat-title-inp").first.blur()
    page.evaluate("confirmBeatDrawer()")
    assert engine.load_novel_runtime("BeforeProbe")["beats_by_stage"]["1"][0]["title"] == "confirmed"
    assert page.evaluate("JSON.parse(localStorage.novel_og_studio_draft_v2).dirtyBeats") == {}
    page.evaluate("goToStep(1)")
    page.fill("#val_title", "AfterProbe")
    page.evaluate("goToStep(4,1)")
    starts = []
    page.on("request", lambda r: starts.append(r.url) if "/stage/start" in r.url else None)
    page.evaluate("startStageExecution(1)")
    assert starts == []
    page.reload()
    page.wait_for_function("document.querySelector('#beats_list').textContent.includes('confirmed')")
    page.evaluate("startStageExecution(1)")
    assert starts == []
    page.evaluate("openBeatDrawer(1)")
    assert page.locator(".og-beat-title-inp").first.input_value() == "confirmed"
    page.evaluate("confirmBeatDrawer()")
    assert engine.load_novel_runtime("AfterProbe")["beats_by_stage"]["1"][0]["title"] == "confirmed"
    page.evaluate("startStageExecution(1)")
    page.wait_for_function("!Object.keys(JSON.parse(localStorage.novel_og_studio_draft_v2).dirtyBeats).length")
    assert len(starts) == 1
    page.wait_for_function("""async () => {
        const res = await fetch('/api/novels/AfterProbe?toc=1');
        return res.ok && (await res.json()).chapters[0]?.title === 'confirmed';
    }""", timeout=10000)


def test_search_rejects_late_results(page, live_server, test_env_setup):
    open_probe(page, live_server, test_env_setup)
    checks = page.evaluate("""async () => {
      const orig = window.api, list = $('rd_toc_list'), initial = readerData;
      const results = [];
      try {
        for (const action of ['new', 'switch', 'lock', 'filter', 'error']) {
          readerData = initial;
          let resolve, reject;
          window.api = () => new Promise((ok, fail) => {resolve = ok; reject = fail});
          const old = searchNovel('old');
          const finish = resolve;
          if (action === 'new') {
            const latest = searchNovel('fresh');
            resolve({results: [{index:0,snippet:'fresh'}]});
            await latest;
          } else if (action === 'switch') {
            readerData = {...initial, name:'Other'};
            list.textContent = 'Other';
          } else if (action === 'lock') {
            clearPrivateReader(initial.name);
          } else {
            $('rd_toc_filter').dispatchEvent(new Event('input'));
          }
          const expected = list.innerHTML;
          if (action === 'error') reject(new Error('late'));
          else finish({results:[{index:0,snippet:'late'}]});
          await old;
          results.push([action, list.innerHTML === expected]);
        }
      } finally {window.api = orig}
      return results;
    }""")
    assert [action for action, ok in checks if not ok] == []
