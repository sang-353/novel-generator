(() => {
  'use strict';
  const endpoint = '/api/novel/original/plan';
  const book = () => $('val_title')?.value.trim() || 'current_novel';
  const h = value => escapeHtml(String(value ?? ''));
  const control = (key, label, primary = false) =>
    `<button type="button" class="og-btn sm ${primary ? 'is-ink' : ''}" data-np="${key}">${h(label)}</button>`;
  const field = (key, label, value, numeric = false) =>
    `<label class="np-field">${label}<input class="og-input np-input" name="${key}" value="${h(value)}"
      ${numeric ? 'type="number" required min="1" step="1"' : ''}></label>`;
  const panel = $('np_plan');
  let studio, data = {}, owner, requestId = 0;

  function bind(root, handler) {
    if (!root) return;
    root.onclick = async e => {
      const btn = e.target.closest('button[data-np]');
      if (!btn || btn.disabled) return;
      btn.disabled = true;
      try {
        await handler(btn.dataset.np, btn);
      } catch (err) {
        toast(err.message);
      } finally {
        btn.disabled = false;
      }
    };
  }

  function commit(id, info) {
    if (id !== book()) throw Error('已切换作品，请重新读取计划');
    owner = id;
    data = info;
    renderProgress();
    showRecovery();
    return data;
  }

  async function refresh() {
    const id = book();
    const seq = ++requestId;
    try {
      const res = await api(`${endpoint}?optional=1&novel_id=${encodeURIComponent(id)}`);
      if (seq === requestId && id === book()) return commit(id, res.data);
    } catch (err) {
      if (seq !== requestId || id !== book()) return;
      if (err.status === 404) return commit(id, {version: 0});
      $('np_progress').textContent = err.message;
      throw err;
    }
  }

  async function post(action, params = {}) {
    if (book() !== owner) throw Error('作品已切换，请刷新计划');
    const id = owner;
    const seq = ++requestId;
    const res = await api(endpoint, 'POST', {
      novel_id: id, version: data.version, provider_id: studio.provider(), action, ...params,
    });
    if (seq !== requestId) throw Error('计划状态已更新，请重新读取');
    return commit(id, res.data);
  }

  function renderProgress() {
    const p = data.progress;
    const box = $('np_progress');
    if (!p) {
      box.innerHTML = '<div class="np-note">在航线路标确认全书计划后，可查看篇幅预测与剧情进度。</div>';
      return;
    }
    const done = p.fulfilled || [];
    const pending = (data.approved?.stages || []).flatMap(s =>
      [s.anchors.stage_goal, ...(s.clues || []).map(c => c.text)]).filter(t => t && !done.includes(t));
    box.innerHTML = `<div class="np-stats">已写 ${h(p.chapters)} 章 · ${h(p.words)} 字　距结局约 ${h(p.remaining_chapters)} 章 ·
      ${h(Math.max(0, p.projected_words - p.words))} 字</div>
      <div class="np-note">目标 ${h(p.target_chapters)} 章 / ${h(p.target_words)} 字　预计 ${h(p.projected_words)} 字
      ${p.projected_words > p.target_words ? '<span class="np-warn">预计超出目标，可继续写作</span>' : ''}</div>
      <details><summary>已兑现 ${done.length} 项 · 待兑现 ${pending.length} 项</summary>
      <p>已兑现　${h(done.join('；') || '暂无')}</p><p>待兑现　${h(pending.join('；') || '暂无')}</p></details>`;
  }

  function outline(spec) {
    if (!spec) return '尚未保存';
    return [spec.ideation?.logline, spec.ideation?.subplot_boundary, spec.ending?.climax_vision,
      ...(spec.stages || []).map(s => `${s.title}\n${Object.values(s.anchors).filter(Boolean).join(' · ')}`)]
      .filter(Boolean).map(line => `<p class="np-text">${h(line)}</p>`).join('');
  }

  function formSpec() {
    const spec = studio.collect();
    const base = data.draft || data.approved || data.spec;
    for (const stage of spec.stages) {
      const previous = base?.stages?.find(s => s.stage_index === stage.stage_index);
      stage.clues = previous?.clues || [];
      stage.anchors = {...previous?.anchors, ...stage.anchors};
    }
    return spec;
  }

  async function openPlan() {
    panel.hidden = false;
    panel.textContent = '正在读取计划…';
    try {
      if (!await refresh()) return;
      const source = formSpec();
      const plan = data.draft || data.approved || data.spec || source;
      const p = data.progress;
      panel.innerHTML = `<div class="np-section">
        <div class="np-grid"><details><summary>开书初稿</summary>${outline(data.initial || source)}</details>
        <details><summary>已批准 · 版本 ${h(data.version)}</summary>${outline(data.approved)}</details></div>
        <div class="np-line">${control('load', '载入服务器计划到表单')}${control('draft','保存待审稿')}</div>
        <div class="np-grid">${field('total','全书目标字数',plan.meta.target_total_words,true)}
        ${field('per','每章参考字数',plan.meta.target_words_per_chapter,true)}</div>
        <div class="np-note" data-estimate></div>
        ${field('boundary','支线边界',plan.ideation?.subplot_boundary)}
        ${source.stages.map((stage, i) => `<details class="np-volume" ${i ? '' : 'open'}>
          <summary>${h(stage.title)}</summary>
          ${field('events'+i,'关键剧情',stage.anchors.key_events)}
          ${field('relations'+i,'人物关系变化',stage.anchors.relationships)}
          ${field('limit'+i,'本卷边界',stage.anchors.boundary)}
        </details>`).join('')}
        <details><summary>确认前核对全书大纲</summary><div data-outline>${outline(source)}</div></details>
        <div class="np-line">${control('approve',data.initial ? '批准当前计划' : '确认初稿', true)}
        ${control('close','收起')}</div></div>`;
      const input = key => panel.querySelector(`[name="${key}"]`);
      function read() {
        if (book() !== owner) throw Error('请重新打开计划');
        const spec = formSpec();
        spec.meta.target_total_words = Number(input('total').value);
        spec.meta.target_words_per_chapter = Number(input('per').value);
        spec.ideation.subplot_boundary = input('boundary').value;
        spec.stages.forEach(({anchors}, i) => {
          anchors.key_events = input('events'+i).value;
          anchors.relationships = input('relations'+i).value;
          anchors.boundary = input('limit'+i).value;
        });
        return spec;
      }
      const estimate = () => {
        const spec = read();
        const per = spec.meta.target_words_per_chapter;
        const chapters = spec.stages.reduce((sum, s) => sum + (s.target_chapters || s.expected_chapters ||
          Math.ceil(spec.meta.target_total_words / per / spec.stages.length)), 0);
        const rest = Math.max(0, chapters - (p?.chapters || 0)) * per;
        const count = ratio => (p?.words || 0) + Math.round(rest * ratio);
        panel.querySelector('[data-estimate]').textContent = per > 0 ?
          `紧凑版约 ${count(.8)} 字　·　展开版约 ${count(1.2)} 字（按剩余章数 ±20%）` : '请输入每章字数';
        panel.querySelector('[data-outline]').innerHTML = outline(spec);
      };
      estimate();
      panel.oninput = estimate;
      bind(panel, async action => {
        if (action === 'close') return panel.hidden = true;
        if (action === 'load') {
          if (window.confirm('用服务器计划替换当前表单和节拍缓存？')) {
            studio.apply(plan, data.beats_by_stage);
            await openPlan();
          }
          return;
        }
        if (![...panel.querySelectorAll('input')].every(el => el.reportValidity())) return;
        const result = await post(action, {spec: read(), confirm: action === 'approve'});
        panel.hidden = true;
        if (action === 'approve') {
          toast('计划已批准');
          toast('已保存，可前往阶段写作台');
        } else toast('待审稿已保存');
      });
    } catch (err) {
      panel.textContent = err.message;
    }
  }

  function showRecovery() {
    const box = $('np_recovery');
    const d = data.pending_drafts;
    const conflicts = data.dependency_conflicts || [];
    if (d) {
      const before = String(d.original || '').split('\n');
      const after = String(d.rewrite || '').split('\n');
      const draft = (lines, other) => lines.map(line => other.includes(line) ? h(line) :
        `<mark class="np-highlight">${h(line)}</mark>`).join('\n');
      const stage = data.approved?.stages?.[d.stage_index - 1];
      const beat = data.beats_by_stage?.[d.stage_index]?.[d.chapter_offset - 1];
      box.innerHTML = `<div class="np-section"><b>${h(d.title)} · 一次重写后仍有冲突</b>
        <div class="np-warn">${h(d.issues.join('；'))}</div>
        <details><summary>本章对应计划与边界</summary>
        ${h([stage?.anchors.stage_goal, stage?.anchors.boundary, beat?.summary, ...(beat?.events || [])].filter(Boolean).join(' · '))}</details>
        <div class="np-grid"><div><b>原稿</b><p class="np-paper np-text">${draft(before,after)}</p>${control('original','采用原稿')}</div>
        <div><b>改稿</b><p class="np-paper np-text">${draft(after,before)}</p>${control('rewrite','采用改稿',true)}</div></div></div>`;
    } else box.innerHTML = '';
    if (data.memory_pending) {
      box.insertAdjacentHTML('beforeend', `<div class="np-section">《${h(data.memory_pending.title)}》已写入，章节记忆待补。
        <div class="np-line">${control('retry','重试记忆并续写')}${control('manual','手动补记忆')}</div>
        <div class="np-manual" hidden><p class="np-note">从本章复制连续原句，至少填写一项。</p>${field('facts','本章事实','')}${field('relations','关系变化','')}
        ${field('threads','待回收伏笔','')}${control('repair','确认补记忆')}</div></div>`);
    }
    if (conflicts.length) box.insertAdjacentHTML('beforeend',`<p class="np-warn">待核对　${h(conflicts.join('；'))}</p>`);
    bind(box, resolveDraft);
  }

  async function resolveDraft(action) {
    if (action === 'manual') return $('np_recovery').querySelector('.np-manual').hidden = false;
    if (action === 'retry') {
      const {rebuild} = await post('rebuild');
      if (rebuild.missing.length) throw Error('记忆仍缺失，请手动补记忆');
      return startStageExecution(data.current_stage_index || 1);
    }
    if (action === 'repair') {
      const fieldValue = key => $('np_recovery').querySelector(`[name="${key}"]`).value.trim();
      await post('memory',{index: data.memory_pending.index, facts: fieldValue('facts'),
        relationships: fieldValue('relations'), clues: fieldValue('threads')});
    } else {
      await post('choose', {choice: action, token: data.pending_drafts.token});
    }
    toast('已保存，可继续本卷写作');
  }

  function enter() {
    if (owner !== book()) refresh().catch(err => toast(err.message));
  }

  async function useApproved(id) {
    if (owner !== id || !data.approved) await refresh();
    if (owner !== id) throw Error('请刷新计划后重试');
    if (data.version && !data.approved) throw Error('请先确认初稿，再开始写作');
    return !!data.approved;
  }

  function editBeats(beat, locked) {
    return [['focus','主戏'],['events','关键事件（顿号分隔）'],['emotion','情绪转折'],['clues','本章揭示的关键线索（顿号分隔）']]
      .map(([key, label]) => `<label class="np-field">${label}
        <input class="og-input np-input" data-np-beat="${key}"${locked}
          value="${h(Array.isArray(beat[key]) ? beat[key].join('、') : beat[key])}"></label>`).join('');
  }

  function readBeat(card) {
    const fields = {};
    card.querySelectorAll('[data-np-beat]').forEach(el => {
      const key = el.dataset.npBeat;
      fields[key] = ['events','clues'].includes(key)
        ? el.value.split(/[、，,]/).map(v => v.trim()).filter(Boolean) : el.value.trim();
    });
    return fields;
  }

  function clueRow(clue) {
    return `<div class="np-line np-row">
      <input class="og-input np-clue" aria-label="线索内容" placeholder="关键线索" required value="${h(clue.text)}">
      最早第 <input class="og-input np-first" type="number" min="1" max="30" required aria-label="最早出现章"
        value="${h(clue.earliest)}"> 章 ${control('remove','删除')}</div>`;
  }

  async function openClues(stage) {
    const box = $('np_clues');
    box.hidden = true;
    const result = owner === book() && data.approved ? data : await refresh();
    const current = result?.approved?.stages[stage - 1];
    if (!current) return;
    box.hidden = false;
    box.dataset.modified = '';
    box.oninput = () => box.dataset.modified = '1';
    box.onchange = box.oninput;
    box.innerHTML = `<div class="np-line"><b>线索首次出现限制</b>${control('add','新增线索')}</div>
      <div class="np-list">${(current.clues || []).map(clueRow).join('')}</div>
      <div class="np-note">修改后先批准新边界，再确认本卷节拍。线索不能提前揭示。</div>
      ${control('confirm','批准线索调整')}`;
    bind(box, async (key, btn) => {
      if (key !== 'confirm') box.dataset.modified = '1';
      if (key === 'add') return box.querySelector('.np-list').insertAdjacentHTML('beforeend',clueRow({earliest:1}));
      if (key === 'remove') return btn.closest('.np-row').remove();
      if (![...box.querySelectorAll('input')].every(el => el.reportValidity())) return;
      const spec = structuredClone(result.approved);
      spec.stages[stage-1].clues = Array.from(box.querySelectorAll('.np-row'), row => ({
        text: row.querySelector('.np-clue').value.trim(), earliest: Number(row.querySelector('.np-first').value),
      }));
      if (result !== data) throw Error('计划已变化，请再次打开节拍表核对');
      await post('approve',{spec, confirm:true});
      box.hidden = true;
      toast('线索边界已批准，请核对节拍');
    });
  }

  function beatPayload(action) {
    if (!data.approved || owner !== book()) return {};
    const box = $('np_clues');
    if (action === 'save' && !box.hidden && box.dataset.modified === '1') throw Error('请先批准线索调整');
    return {version: data.version, confirm: action === 'save'};
  }

  function resetReview() {
    const report = $('checkpoint_report_body');
    const review = $('np_review');
    report.hidden = false;
    review.hidden = true;
    review.replaceChildren();
    $('checkpoint_modal').querySelector('.og-dialog-foot button:last-child').hidden = false;
  }

  function evidence(report) {
    return `<div class="np-section"><b>正文证据 · ${h(report.chapter_count ?? report.chapters)} 章</b>
      <div class="np-note">${h(report.warning)}</div>
      ${report.evidence.map(e => `<details open><summary>第 ${h(e.chapter)} 章 · ${h(e.title)}　${h(e.goal)}</summary>
        <p class="np-paper np-text">${h(e.text)}</p><p class="np-note">${h(e.reason)}</p></details>`).join('')}
      ${report.uncovered?.length ? '尚未覆盖的章节 · ' + h(report.uncovered.join('、')) : ''}
      <b>缺少正文证据</b>${h(report.unknown.join('；') || '无')} </div>`;
  }

  async function reviewChanges(stage, current) {
    const id = book();
    const result = await post('review', {stage_index: stage, revision:data.revision});
    if (!current() || book() !== id) return;
    const review = result.review;
    const end = result.completion;
    const root = $('np_review');
    $('checkpoint_report_body').replaceChildren();
    $('checkpoint_report_body').hidden = true;
    $('checkpoint_modal').querySelector('.og-dialog-foot button:last-child').hidden = true;
    root.hidden = false;
    const final = stage === result.final_stage;
    const changes = review.suggestions;
    root.innerHTML = `<div class="np-review">
      <details><summary>本卷批准目标</summary>${outline({stages:[result.approved.stages[stage-1]]})}</details>
      ${evidence(review)}
      <details><summary>终局核对与后续大纲</summary>
      <p>${h(Object.values(review.approved).filter(Boolean).join(' · '))}</p>
      ${review.next_stage ? outline({stages:[review.next_stage]}) : '已到终卷'}</details>
      <details><summary>相对初稿累计偏移 · ${review.drift.length} 项</summary>
        ${review.drift.map(t => `<p>${h(t)}</p>`).join('')}
        <div class="np-grid"><div><b>开书初稿</b>${outline(result.initial)}</div><div><b>批准版</b>${outline(result.approved)}</div></div>
      </details>
      <div class="np-section"><b>${final ? '收尾与延长' : '调整下一卷'}</b>
        ${changes.map((s,i) => `<div class="np-change">
          <div class="np-note">第 ${h(s.chapter)} 章 · ${h(s.evidence)}</div>
          <label><input type="checkbox" class="np-check">${h(s.label)}</label>
          <div class="np-note">原计划　${h(s.before || '空')} ${s.requires.length ?
            ' · 依赖 ' + h(s.requires.map(id => changes.find(c => c.id === id)?.label).join('、')) : ''}</div>
          <textarea class="og-input np-input" rows="3" aria-label="修订建议 ${i+1}">${h(s.text)}</textarea></div>`).join('')}
        <label>处理方式　<select class="og-select-inline" name="mode">
        ${!final ? '<option value="preserve">保留原目标，补足衔接</option><option value="adapt">按正文调整后续大纲</option>' : ''}
        <option value="revise">回改本卷，保留目标</option>
        ${final ? '<option value="epilogue">尾声 · 一章回收余波</option><option value="append">加卷 · 展开未决冲突</option>' : ''}
        </select></label>
        <div class="np-new" hidden>${field('title','正式卷名（留空自动拟定）','')}
        ${field('goal','本卷目标（留空按结局推导）','')}${field('size','加卷章数',3,true)}</div>
        ${control('preview','预览合并大纲',true)}
        <div class="np-preview" aria-live="polite"></div>
      </div>
      ${final ? `<div class="np-section"><b>完结核对</b>
        ${end.gaps.map(g => `<label><input class="np-check np-open" type="checkbox">接受留白 · ${h(g)}</label>`).join('') || '目标与线索已核对'}
        ${end.completed ? '已完结' : end.ready ? control('complete','确认完结') : '请先完成本卷正文并补齐章节记忆'}</div>` : ''}
      <div class="np-warn" role="alert"></div></div>`;
    const mode = root.querySelector('[name="mode"]');
    const merged = root.querySelector('.np-preview');
    const error = root.querySelector('.np-warn');
    root.oninput = () => {
      root.querySelector('.np-new').hidden = !['epilogue','append'].includes(mode.value);
      root.querySelector('[name="size"]').disabled = mode.value !== 'append';
      merged.replaceChildren();
    };
    root.oninput();
    bind(root, async action => {
      try {
        if (result.review !== data.review && data.review?.revision !== review.revision)
          throw Error('复盘已过期，请重新核对');
        if (action === 'preview') {
          const selected = [], edits = {};
          root.querySelectorAll('.np-change').forEach((row,i) => {
            if (row.querySelector('input').checked) {
              selected.push(changes[i].id);
              edits[changes[i].id] = row.querySelector('textarea').value;
            }
          });
          const value = key => root.querySelector(`[name="${key}"]`).value.trim();
          const extra = ['epilogue','append'].includes(mode.value)
            ? {title:value('title'), goal:value('goal'), target_chapters:Number(value('size'))} : {};
          const {preview} = await post('preview',{stage_index:stage, mode:mode.value, selected, edits, ...extra});
          if (!current()) return;
          merged.innerHTML = `<b>合并预览</b><p>${h(preview.changes.join('；') || '沿用当前大纲')}</p>
            <div class="np-paper">${outline(preview.spec)}</div>${control('accept','确认应用此版',true)}`;
          merged.scrollIntoView({block:'nearest'});
          return;
        }
        if (action === 'complete') {
          const open = end.gaps.filter((g,i) => root.querySelectorAll('.np-open')[i].checked);
          if (open.length !== end.gaps.length) throw Error('请逐项确认留白，或选择回改、尾声、加卷');
          await post(action, {confirm:true, open});
          toast('全书已完结');
        } else {
          const next = data.preview.mode === 'revise' ? stage : stage + 1;
          const info = await post('accept',{token:data.preview.token, confirm:true});
          if (!current()) return;
          studio.apply(info.approved,info.beats_by_stage);
          selectStage(next);
          toast('新版计划已批准，请重新确认节拍');
        }
        closeCheckpointModal();
      } catch (err) {
        error.textContent = err.message;
        error.scrollIntoView({block:'nearest'});
      }
    });
  }

  async function diagnose() {
    const root = $('np_routes');
    const id = book();
    try {
      const res = await api('/api/novels');
      if (id !== book()) return;
      const books = (Array.isArray(res) ? res : res.novels || []).filter(n => n?.name);
      root.innerHTML = `<div class="np-section"><b>从旧书继续</b>
        <select class="og-select-inline" aria-label="选择诊断的书">
        ${books.map(n => `<option value="${h(n.name)}"${n.name === id ? ' selected' : ''}>${h(n.title || n.name)}</option>`).join('')}
        </select>
        <div class="np-line">${control('diagnose','读取正文并诊断',true)}${control('cancel','取消')}</div></div>`;
      bind(root, async action => {
        if (action === 'cancel') return root.replaceChildren();
        const source = root.querySelector('select').value;
        if (!source) throw Error('请先选择书籍');
        const plan = (await api(`${endpoint}?novel_id=${encodeURIComponent(source)}`)).data;
        const request = async (action, params) => {
          const res = await api(endpoint, 'POST',{novel_id:source,version:plan.version,action,provider_id:studio.provider(),...params});
          return res.data;
        };
        const {diagnosis, revision, version} = await request('diagnose',{revision:plan.revision});
        if (book() !== id) return;
        plan.version = version;
        root.innerHTML = `<div class="np-section"><b>《${h(source)}》· ${h(diagnosis.volumes.join(' / '))}</b>
          ${evidence(diagnosis)}
          <div class="np-grid">${diagnosis.routes.map(r => `<label class="np-paper">
            <input class="np-check" type="radio" name="np-route" value="${h(r.id)}">${h(r.label)}
            <div class="np-note">第 ${h(r.chapter)} 章 · ${h(r.text)}</div><b>${h(r.goal)}</b>
            <p>${h(r.reason)}<br>${h(r.benefit)}</p>
            <small>保留 ${h(r.keep)} 章 · 放弃 ${h(r.discard)} 章 · 预计 ${h(r.calls)} 次调用</small><div class="np-note">代价 · ${h(r.cost)}</div></label>`).join('')}</div>
          ${field('copy','独立副本书名',source+' · 试写')}
          <div class="np-line">${control('fork','确认建立独立副本',true)}${control('rebuild','重建原书记忆')}${control('close','收起')}</div>
          <div class="np-note" role="status"></div></div>`;
        bind(root, async key => {
          if (key === 'close') return root.replaceChildren();
          const note = root.querySelector('[role="status"]');
          if (key === 'rebuild') {
            note.textContent = '逐章重建中…';
            const {rebuild} = await request('rebuild');
            note.textContent = `已重建 ${rebuild.rebuilt} 章，缺失章号 · ${rebuild.missing.join('、') || '无'}`;
            return;
          }
          const route = root.querySelector('input:checked')?.value;
          const title = root.querySelector('[name="copy"]').value.trim();
          if (!route || !title) throw Error('请选择路线并填写新书名');
          const copy = await request('fork',{title,route,revision,confirm:true});
          if (id !== book()) return;
          note.innerHTML = `已创建《${h(copy.fork_id)}》 ${control('switch','切换到副本')}`;
          bind(note, async (key, btn) => {
            if (!window.confirm('将副本载入创作表单，请先保存当前草稿。确认切换？')) return;
            const info = (await api(`${endpoint}?novel_id=${encodeURIComponent(copy.fork_id)}`)).data;
            if (!info.spec && !info.draft) return openReader(copy.fork_id);
            studio.apply(info.draft || info.spec,info.beats_by_stage);
            commit(copy.fork_id,info);
            root.replaceChildren();
            goToStep(4,info.current_stage_index || 1);
          });
        });
      });
    } catch (err) { root.textContent = err.message; }
  }

  function init(adapter) {
    studio = adapter;
    on('np_open', openPlan);
    on('np_diagnose', diagnose);
    on('np_refresh', () => refresh().catch(err => toast(err.message)));
    on('np_edit', () => {
      goToStep(3);
      openPlan();
    });
    on('val_title','input', () => {
      panel.hidden = true;
      $('np_routes').replaceChildren();
      $('np_recovery').replaceChildren();
      $('np_progress').replaceChildren();
      owner = null;
      ++requestId;
    });
  }

  window.NovelPlanStudio = {init, diagnose, resetReview, reviewChanges, editBeats, readBeat, openClues, beatPayload, enter, useApproved, refresh, renderProgress, resolveDraft, showRecovery,
    active: id => owner === id && !!data.approved};
})();
