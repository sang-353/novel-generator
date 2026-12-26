import urllib.parse

import pytest
from playwright.sync_api import expect
from tests.e2e.test_smoke import ensure_sample_novel


def open_sample(page, live_server, title):
    name = ensure_sample_novel(page, live_server, title)
    page.goto(live_server + "/#read/" + urllib.parse.quote(name) + "/0")
    expect(page.locator("#rd_main")).to_be_visible()
    page.wait_for_function("() => !!readerData?.chapters[0]?.content")
    return name


@pytest.mark.parametrize("same", [True, False])
def test_bible_late_response(page, live_server, same):
    other = ensure_sample_novel(page, live_server, "另一作品")
    first = open_sample(page, live_server, "设定隔离")
    name = first if same else other
    page.evaluate("""async name => {
      const raw = window.api;
      let first = true;
      window.api = async (url, method, data) => {
        if (url.endsWith('/bible') && !method) {
          if (first) {
            first = false;
            return new Promise(resolve => window.answer = resolve);
          }
          return {bible:{setting:'新设定'}};
        }
        return raw(url, method, data);
      };
      const pending = openReaderBibleModal();
      closeModal('bible_modal');
      if (name !== readerData.name) await openReader(name, 0);
      await openReaderBibleModal();
      answer({bible:{setting:'迟到设定'}});
      await pending;
    }""", name)
    expect(page.locator("#bm_setting")).to_have_value("新设定")
    with page.expect_response(lambda r: r.url.endswith("/bible") and r.request.method == "POST") as saved:
        page.click("#bm_save")
    assert saved.value.ok
    assert page.request.get(live_server+"/api/novels/"+urllib.parse.quote(name)+"/bible").json()["bible"]["setting"] == "新设定"


def test_failed_toc_after_replace_blocks_stale_writes(page, live_server):
    name = open_sample(page, live_server, "失效目录")
    result = page.evaluate("""async () => {
      const raw = window.api;
      window.confirm = () => true;
      $('sr_find_input').value = '青石';
      $('sr_replace_input').value = '白石';
      window.api = async (url,...args) => {
        if(url.includes('?toc=1')) throw Error('offline');
        return raw(url,...args);
      };
      await runSearchReplace(false);
      window.api = raw;
      try {directoryIdentity(readerData, 0);return 'unprotected';} catch(e) {return e.message;}
    }""")
    url = live_server + "/api/novels/" + urllib.parse.quote(name)
    assert "白石" in page.request.get(url+"/chapter/0").json()["content"]
    assert "刷新" in result
    assert page.request.post(url+"/chapter/0", data={"content":"另一窗口的修改"}).ok
    page.evaluate("() => $('rd_del_chapter_m').click()")
    assert page.request.get(url+"/chapter/0").json()["content"] == "另一窗口的修改"
    page.evaluate("() => openReader(readerData.name,0,{reload:true})")
    assert page.evaluate("() => !!directoryIdentity(readerData,0).content_revision")


@pytest.mark.parametrize("button", ["rd_toc_realign_btn", "rd_del_chapter_m", "rd_toc_batch_del"])
def test_cancel_dirty_directory_change(page, live_server, button):
    name = open_sample(page, live_server, "目录确认"+button)
    page.evaluate("""async button => {
      if (button === 'rd_toc_batch_del') {
        setTocBatchMode(true); tocSelectedIndices.add(1); updateTocBatchCount();
      }
      await enterChapterEdit();
      $('rd_edit_body_inp').value='留在原章';
      window.answers = [true,false];
      window.confirm=()=>answers.shift();
      window.mutations=[];
      const raw=window.api;
      window.api=async (url,method,...args)=>{
        if(method==='POST') mutations.push(url);
        return raw(url,method,...args);
      };
      $(button).click();
    }""", button)
    page.wait_for_function("() => !answers.length || mutations.length > 0")
    assert page.evaluate("mutations") == []
    expect(page.locator("#rd_edit_body_inp")).to_have_value("留在原章")
    url = live_server+"/api/novels/"+urllib.parse.quote(name)+"/chapter/0"
    page.evaluate("() => silentAutoSave()")
    assert page.request.get(url).json()["content"] == "留在原章"
    page.evaluate("async () => { $('rd_edit_body_inp').value='手动保存'; await saveChapterEdit(); }")
    assert page.request.get(url).json()["content"] == "手动保存"
