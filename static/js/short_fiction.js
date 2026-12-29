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
    $('sf_count').textContent = '第 ' + (current + 1) + ' 章正文　' + number(count(chapters[current].body)) + ' 字';
  }

  function selectChapter(i) {
    current = i;
    $('sf_chapters').value = String(i);
    $('sf_next').disabled = i === chapters.length - 1;
    $('sf_beat').value = chapters[i].beat;
    $('sf_body').value = chapters[i].body;
    updateCounts();
  }

  function render(index) {
    $('sf_chapters').replaceChildren(...chapters.map((chapter, i) =>
      new Option('第 ' + (i + 1) + ' 章 · ' + chapter.label + '　' + number(budget(i)) + ' 字', String(i))));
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
    draft.chapters?.forEach((chapter, i) => Object.assign(chapters[i], chapter));
    render(0);
    $('sf_status').textContent = draft === example ? '示例稿，可直接改写' : '';
  }

  function replaceDraft(draft) {
    if (!window.confirm('这会替换当前稿件，请先保留需要的正文。继续吗？')) return;
    openDraft(draft);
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
    if (chapters.some(c => c.beat) && !window.confirm('重新分配章纲？将保留各章正文，替换本章情节。')) return;
    goal = target;
    chapters = outline(size).map((c, i) => ({...c, body: chapters[i]?.body || ''}));
    render(Math.min(current, size - 1));
    $('sf_status').textContent = '已按 ' + size + ' 章分配字数';
  });
  on('sf_chapters', 'change', () => selectChapter($('sf_chapters').selectedIndex));
  on('sf_next', () => selectChapter(current + 1));
  on('sf_beat', 'input', () => { chapters[current].beat = $('sf_beat').value; });
  on('sf_body', 'input', () => {
    chapters[current].body = $('sf_body').value;
    updateCounts();
  });
  openDraft(example);
})();
