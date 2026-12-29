// 中短篇按整篇目标分配章节，正文和章节提要独立编辑。
(() => {
  const root = $('view-short');
  if (!root) return;

  const fields = ['title', 'hook', 'conflict', 'end', 'goal'];
  const example = {
    title: '失物招领处的明天', goal: 12000,
    hook: '我刚把一把红伞登记入库，电脑上就跳出了明天的签领记录。签名是我妈的。',
    conflict: '我妈失踪七年了。要见她，我得在天亮前交出七年前那晚的值班簿。',
    end: '伞柄里的录音揭穿了伪造的失踪案。我替母亲签下她的新名字，换她自由。',
    chapters: [
      {beat: '红伞提前被签收。监控里，母亲用左手写字。', body: '我在车站失物招领处上夜班，最怕有人来领伞。\n\n一百把黑伞能有九十九个失主，剩下那个专挑最贵的拿。\n\n所以那晚收到一把红伞时，我松了口气。直到扫码枪响了两声。\n\n「物品已领取。领取时间：明天，早上七点。」\n\n电子回执上的签名，我在小学家长联系册上见过六年。'},
      {beat: '有人拿值班簿换见面机会，旧同事却否认当年下过雨。', body: ''},
      {beat: '我交出假账本，顺着对方的反应找到伞柄内的录音。', body: ''},
      {beat: '广播响起母亲的声音。我补上七年前缺失的一笔签名。', body: ''},
    ],
  };
  let chapters, current, goal;
  const count = text => Array.from(text.replace(/\s/g, '')).length;
  const number = n => n.toLocaleString('zh-CN');
  const budget = i => Math.floor(goal / chapters.length) + Number(i < goal % chapters.length);

  function updateCounts() {
    const total = chapters.reduce((sum, chapter) => sum + count(chapter.body), 0);
    $('sf_total').textContent = '全篇 ' + number(total) + ' / ' + number(goal) + ' 字';
    $('sf_meter').max = goal;
    $('sf_meter').value = total;
    $('sf_count').textContent = '第 ' + (current + 1) + ' 章正文　' + number(count(chapters[current].body)) + ' / ' + number(budget(current)) + ' 字';
  }

  function selectChapter(i) {
    current = i;
    $('sf_chapters').value = String(i);
    $('sf_next').disabled = i === chapters.length - 1;
    $('sf_beat').value = chapters[i].beat;
    $('sf_body').value = chapters[i].body;
    updateCounts();
  }

  function chapterCaption(i) {
    const chapter = chapters[i];
    const label = Array.from(chapter.beat.trim()).slice(0, 12).join('') || chapter.label;
    return '第 ' + (i + 1) + ' 章　' + number(budget(i)) + ' 字 · ' + label;
  }

  function render(index) {
    $('sf_chapters').replaceChildren(...chapters.map((chapter, i) =>
      new Option(chapterCaption(i), String(i))));
    selectChapter(index);
  }

  function outline(size) {
    const labels = ['破题', '入局', '加压', '反转', '抉择', '回扣'];
    return Array.from({length: size}, (_, i) => {
      const k = Math.round(i * (labels.length - 1) / (size - 1));
      const cues = [$('sf_hook').value, '让主角不得不采取行动。', $('sf_conflict').value,
        '让前面的证据出现第二种解释。', '让主角为选择付出代价。', $('sf_end').value];
      return { label: labels[k], beat: cues[k], body: '' };
    });
  }

  function openDraft(draft) {
    for (const field of fields) $('sf_' + field).value = draft[field] ?? '';
    goal = draft.goal;
    chapters = outline(Math.ceil(goal / 3000));
    if (draft.chapters) {
      draft.chapters.forEach((chapter, i) => Object.assign(chapters[i], chapter));
    } else {
      for (const chapter of chapters) chapter.beat = '';
    }
    render(0);
    $('sf_status').textContent = draft === example ? '示例稿，可直接改写' : '';
  }

  function replaceDraft(draft) {
    if (!window.confirm('这会替换当前稿件，请先保留需要的正文。继续吗？')) return;
    openDraft(draft);
    saveDraft();
  }

  on('sf_new', () => replaceDraft({goal: 10000}));
  on('sf_example', () => replaceDraft(example));
  on('sf_split', () => {
    if (!$('sf_goal').reportValidity()) return;
    const target = $('sf_goal').valueAsNumber;
    const size = Math.ceil(target / 3000);
    if (chapters.slice(size).some(c => c.body.trim())) {
      toast('缩短篇幅会移除有正文的章节，请先整理尾章');
      $('sf_goal').value = goal;
      return;
    }
    if (chapters.some(c => c.beat) && !window.confirm('分章会重设各章情节，保留正文。继续吗？')) {
      $('sf_goal').value = goal;
      return;
    }
    goal = target;
    chapters = outline(size).map((c, i) => ({...c, body: chapters[i]?.body || ''}));
    render(Math.min(current, size - 1));
    saveDraft();
    $('sf_status').textContent = '已按 ' + size + ' 章分配字数';
  });
  on('sf_chapters', 'change', () => selectChapter($('sf_chapters').selectedIndex));
  on('sf_next', () => {
    selectChapter(current + 1);
    saveDraft();
  });
  on('sf_beat', 'input', () => {
    chapters[current].beat = $('sf_beat').value;
    $('sf_chapters').options[current].text = chapterCaption(current);
  });
  on('sf_body', 'input', () => {
    chapters[current].body = $('sf_body').value;
    updateCounts();
  });
  // 只保留当前浏览器的一份工作稿。候选内容必须经作者确认才能进入正文。
  const draftKey = 'novel.short-fiction.v1';
  let pending = null;
  function saveDraft() {
    try {
      const draft = { goal, chapters, current };
      for (const key of fields) if (key !== 'goal') draft[key] = $('sf_' + key).value;
      localStorage.setItem(draftKey, JSON.stringify(draft));
      $('sf_saved').textContent = '已自动保存到此浏览器 · 仅保留当前稿';
    } catch {
      $('sf_saved').textContent = '保存失败，请先导出正文，再检查浏览器存储空间';
    }
  }

  function restoreDraft() {
    try {
      const draft = JSON.parse(localStorage.getItem(draftKey));
      if (!draft) return;
      const valid = Number.isInteger(draft.goal) && draft.goal >= 10000 && draft.goal <= 100000 &&
        Array.isArray(draft.chapters) && draft.chapters.length === Math.ceil(draft.goal / 3000) &&
        draft.chapters.every(c => typeof c?.beat === 'string' && typeof c.body === 'string') &&
        Number.isInteger(draft.current) && draft.chapters[draft.current];
      if (!valid) throw new Error();
      openDraft(draft);
      selectChapter(draft.current);
      $('sf_saved').textContent = '已恢复此浏览器的草稿';
    } catch {
      $('sf_saved').textContent = '本机草稿读取失败，请检查浏览器存储';
    }
  }

  function exportStory() {
    const title = $('sf_title').value.trim() || '未命名故事';
    const parts = chapters.flatMap((c, i) => c.body.trim() ? ['第 ' + (i + 1) + ' 章', c.body] : []);
    if (!parts.length) return toast('写下正文后即可导出');
    const blob = new Blob([[title, ...parts].join('\n\n')], {type: 'text/plain;charset=utf-8'});
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = title.replace(/[\\/:*?"<>|]/g, '_') + '.txt';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  function lockEditor(locked) {
    for (const el of root.querySelectorAll('input, textarea, button, select')) {
      if (!el.closest('#sf_review') && el.id !== 'sf_export') el.disabled = locked;
    }
    if (!locked) $('sf_next').disabled = current === chapters.length - 1;
  }

  function closeReview() {
    pending = null;
    $('sf_preview').value = '';
    $('sf_review').hidden = true;
    $('sf_status').textContent = '';
    lockEditor(false);
  }

  async function suggest(planning) {
    const status = $('sf_status');
    if (!$('sf_goal').reportValidity()) return;
    if ($('sf_goal').valueAsNumber !== goal) {
      status.textContent = '请先按篇幅分章，应用新字数';
      return;
    }
    const payload = {action: planning ? 'plan' : 'write', goal};
    for (const key of fields) if (key !== 'goal') payload[key] = $('sf_' + key).value.trim();
    if (!payload.hook) {
      $('sf_hook').focus();
      return toast('请先填写开场钩子');
    }
    if (!planning) {
      payload.index = current;
      payload.beats = chapters.map(c => c.beat);
      const previous = chapters[current].body.trim() || chapters[current - 1]?.body || '';
      payload.tail = Array.from(previous).slice(-1800).join('');
    }
    lockEditor(true);
    status.textContent = planning ? '正在拟章纲…' : '正在试写…';
    try {
      const result = await api('/api/novel/original/short', 'POST', payload);
      const preview = $('sf_preview');
      preview.value = planning ? result.beats.map((s, i) => '第 ' + (i + 1) + ' 章　' + s).join('\n\n') : result.text;
      $('sf_review_title').textContent = planning ? '候选章纲 · 采用后替换各章情节，保留正文' : '候选正文 · 第 ' + (current + 1) + ' 章';
      $('sf_accept').textContent = planning ? '采用章纲' : '追加到本章';
      pending = result;
      status.textContent = '请审阅候选稿';
      $('sf_review').hidden = false;
      if (root.classList.contains('active')) preview.focus();
    } catch (err) {
      lockEditor(false);
      status.textContent = err.message;
    }
  }

  on('sf_plan', () => suggest(true));
  on('sf_write', () => suggest(false));
  on('sf_discard', closeReview);
  on('sf_accept', () => {
    if (!pending) return;
    if (pending.beats) {
      chapters.forEach((c, i) => { c.beat = pending.beats[i]; });
    } else {
      const chapter = chapters[current];
      chapter.body += (chapter.body.trim() ? '\n\n' : '') + pending.text;
    }
    closeReview();
    render(current);
    saveDraft();
  });
  on('sf_export', exportStory);
  on('view-short', 'input', saveDraft);
  on('sf_chapters', 'change', saveDraft);
  openDraft(example);
  restoreDraft();
})();
