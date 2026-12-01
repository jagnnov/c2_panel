/** Вкладка «Программа»: расписание со сквозной нумерацией и «Конструктор расписания». */

import { $, $$, esc, ic, toast, api, download, saveBlob, guard, busy, debounce, ask, askList, S, hooks } from './core.js';
import { FILTERS } from './filter.js';

export async function loadPlan() {
  S.plan = await api('plan').catch(() => null);
  renderPlan();
  hooks.renderPrintFilters?.();
}

export async function refreshAfterPlan() {
  FILTERS.forEach(f => f.updateIfVisible());
  if ($('#tab-media').classList.contains('active')) hooks.refreshMediaSoon?.();
}

export function renderPlan() {
  const box = $('#planInfo');
  const PLAN = S.plan;
  if (!PLAN) {
    box.innerHTML = '<p class="muted">Расписание ещё не загружено.</p>';
    $('#planTable').innerHTML = '';
    $('#planTitle').textContent = 'Расписание';
    return;
  }
  $('#planStart').value = PLAN.start;
  $('#planPad').value = PLAN.pad;
  const list = (title, items, cls) => items.length
    ? `<details class="plan-issue ${cls}"><summary>${esc(title)}: ${items.length}</summary><ul>${items.map(x => `<li>${esc(x)}</li>`).join('')}</ul></details>` : '';
  box.innerHTML = (PLAN.note ? `<div class="d-warn">${esc(PLAN.note)} <button id="planNoteOk" class="ghost">Понятно</button></div>` : '') +
    `<h3>Источник</h3>
    <p>${PLAN.source === 'site'
      ? '<b>Сайт</b> — «Планирование расписания». Обновляется вместе с данными. Менять порядок, блоки и названия — в «Конструкторе расписания».'
      : `<b>Файл</b> ${esc(PLAN.filename || '')} — с сайта не обновляется.`}<br><span class="muted">загружено ${esc(PLAN.imported_at || '')}</span></p>
    <p>Номеров: <b>${PLAN.items}</b> · связано с заявками: <b class="${PLAN.matched === PLAN.items ? 'ok' : 'err'}">${PLAN.matched}</b></p>` +
    list('В расписании, но нет такой заявки', PLAN.unmatched, 'bad') +
    list('В расписании, но заявка не принята', PLAN.not_approved, 'bad') +
    list('Принятые сценические, которых нет в расписании', PLAN.missing, 'warnish') +
    (PLAN.not_approved.length ? '<button id="planWithdrawSite">Вычеркнуть снятых на сайте</button>' : '') +
    (PLAN.unmatched.length + PLAN.missing.length + PLAN.not_approved.length === 0 ? '<p class="ok">Расписание и заявки совпадают.</p>' : '') +
    `<h3>Сквозная нумерация</h3>
    <p class="hint">${PLAN.fixed
      ? `<b>Номера зафиксированы</b> (${PLAN.fixed}): переносы в конструкторе и снятия их не меняют, новые номера получают следующий свободный, снятые без номера в нумерацию не входят.`
      : 'Номера идут по порядку расписания; снятый номер сохраняет своё место. Перед печатью бланков номера стоит зафиксировать — тогда переносы их не изменят.'}</p>
    <div class="row">
      ${PLAN.fixed ? '<button id="planUnfix" class="ghost">Снять фиксацию</button>' : '<button id="planFix">Зафиксировать номера</button>'}
      <button id="planRefix" title="Пронумеровать заново по нынешнему порядку, без снятых, и зафиксировать">Пересчитать заново</button>
    </div>
    <h3>Снятые номера (${PLAN.withdrawn})</h3>
    <p class="hint">«Снять» действует только в программе: номер вычёркивается и пропадает из остальных вкладок и печати, на сайте расписание не меняется.</p>
    <button id="planDelete" class="ghost">Удалить расписание</button>`;
  if ($('#planWithdrawSite')) $('#planWithdrawSite').onclick = guard(() => planEdit('withdraw_site', 0));
  if ($('#planNoteOk')) $('#planNoteOk').onclick = guard(() => planEdit('clear_note', 0));
  if ($('#planFix')) $('#planFix').onclick = guard(async () => {
    if (!await ask('Зафиксировать номера?', '<p>Сквозные номера запомнятся такими, как сейчас. Дальше переносы в конструкторе и снятия их не меняют, а новые заявки получают следующий свободный номер.</p>', 'Зафиксировать')) return;
    await planEdit('fix', 0); toast('Номера зафиксированы');
  });
  if ($('#planUnfix')) $('#planUnfix').onclick = guard(async () => {
    if (!await ask('Снять фиксацию?', '<p>Номера снова пойдут по порядку расписания: у перенесённых номеров и всех после них они могут измениться. Уже напечатанные бланки и подписанные номерами файлы перестанут совпадать.</p>', 'Снять фиксацию')) return;
    await planEdit('unfix', 0);
  });
  $('#planRefix').onclick = guard(async () => {
    if (!await ask('Пересчитать нумерацию заново?', `<p>Все номера будут заново выданы по нынешнему порядку расписания, снятые (${PLAN.withdrawn}) в нумерацию не войдут, и номера зафиксируются. Уже напечатанные бланки и подписанные номерами файлы перестанут совпадать.</p>`, 'Пересчитать')) return;
    await planEdit('refix', 0); toast('Нумерация пересчитана и зафиксирована');
  });
  $('#planDelete').onclick = guard(async () => {
    if (!await ask('Удалить расписание?', '<p>Сквозные номера пропадут из всей программы: заявок, списков, медиа, рассылки и печати. Расписание на сайте не изменится — его можно загрузить снова.</p>', 'Удалить расписание', true)) return;
    await api('plan/delete', {}); await loadPlan(); await refreshAfterPlan();
  });
  $('#planTitle').textContent = `Расписание · ${PLAN.items} номеров` + (PLAN.withdrawn ? ` · снято ${PLAN.withdrawn}` : '');
  const cols = PLAN.columns;
  const t = $('#planTable');
  const toSc = PLAN.source === 'site' ? `<button data-op="constructor" class="ghost to-sc" title="Изменить в конструкторе расписания">${ic('pencil')}</button>` : '';
  const act = (i, r) => r._kind === 'item'
    ? (r._withdrawn ? '<button data-op="restore" title="Вернуть в программу">Вернуть</button>' : '<button data-op="withdraw" title="Снять: вычеркнуть из программы и убрать из остальных вкладок (на сайте не меняется)">Снять</button>') + toSc
    : toSc;
  t.innerHTML = '<thead><tr>' + cols.map(c => `<th>${esc(c)}</th>`).join('') + '<th class="acts">Действия</th></tr></thead><tbody>' +
    PLAN.rows.map((r, i) => r._kind === 'item'
      ? `<tr data-i="${i}" tabindex="0" class="${r._request_id ? '' : 'missing'} ${r._withdrawn ? 'withdrawn' : ''}">` + cols.map(c => `<td>${esc(r[c])}${c === 'Название по программе' && r._status ? ` <span class="pill s-disapproved" title="Статус на сайте">на сайте: ${esc(r._status)}</span>` : ''}</td>`).join('') +
        `<td class="acts">${act(i, r)}</td></tr>`
      : `<tr data-i="${i}" class="ph ph-${r._kind}"><td class="nowrap muted">${esc(r['Время'])}</td><td colspan="${cols.length - 1}">${esc(r['Номинация'])}</td><td class="acts">${act(i, r)}</td></tr>`).join('') + '</tbody>';
  t.onclick = guard(async e => {
    const tr = e.target.closest('tbody tr[data-i]'); if (!tr) return;
    const i = +tr.dataset.i;
    const b = e.target.closest('button[data-op]');
    if (b) {
      if (b.dataset.op === 'constructor') { await scReveal(S.plan.rows[i]); return; }
      if (b.dataset.op === 'withdraw' && !await ask('Снять номер?', `<p>«${esc(S.plan.rows[i]['Название по программе'])}» будет вычеркнут в программе и пропадёт из остальных вкладок и печати. На сайте ничего не изменится, вернуть можно в любой момент.</p>`, 'Снять номер')) return;
      await planEdit(b.dataset.op, i);
      return;
    }
    const r = S.plan.rows[i];
    if (r._request_id) hooks.openRequest(r._request_id, S.plan.rows.map(x => x._request_id).filter(Boolean));
    else if (r._kind !== 'item' && S.plan.source === 'site') await scReveal(r);
  });
}

async function planEdit(op, index) {
  const scroll = $('#planTable').closest('.tablewrap').scrollTop;
  S.plan = await api('plan/edit', { op, index });
  renderPlan(); hooks.renderPrintFilters?.();
  $('#planTable').closest('.tablewrap').scrollTop = scroll;
  await refreshAfterPlan();
}

// ---- конструктор расписания

let scSel = null, scDrag = null;
const scCollapsed = new Set();
const scOpenTopics = new Set();

export async function scGet() { S.sc = await api('schedule'); scRender(); }

export async function scReveal(row) {
  $('#progSource [data-v=db]').click();
  if (!S.sc) await scGet();
  if (!S.sc.draft) { S.sc = await api('schedule/load', {}); scRender(); }
  const target = scRows().find(r => (row._request_id && r.request_id === row._request_id) || (row._uid && r.uid === row._uid));
  if (!target) { toast('В черновике конструктора этой строки нет — возможно, она изменена там', true); return; }
  for (let p = scRow(target.parent); p; p = scRow(p.parent)) scCollapsed.delete(p.uid);
  scSel = target.uid; scRender();
  const tr = $(`#scTree tr[data-uid="${target.uid}"]`);
  if (tr) tr.scrollIntoView({ block: 'center' });
}

async function scOp(body) {
  const wrap = $('#scTree').closest('.tablewrap'), top = wrap.scrollTop;
  S.sc = await api('schedule/op', body);
  scRender();
  wrap.scrollTop = top;
}

const scRows = () => (S.sc && S.sc.draft ? S.sc.draft.rows : []);
const scRow = uid => scRows().find(r => r.uid === uid) || null;

function scHolds(c, kind, topic) {
  if (!c) return kind === 'day';
  if (c.type === 'day') return kind === 'place';
  if (c.type === 'place') return ['event', 'break', 'topic', 'request'].includes(kind);
  if (c.type === 'topic') return kind === 'request' && c.topic_id === topic;
  return false;
}

function scInsertPoint(kind, topic) {
  const sel = scRow(scSel);
  if (sel) {
    if (scHolds(sel, kind, topic)) return { parent: sel.uid, index: -1 };
    for (let r = sel; r; r = scRow(r.parent)) {
      const p = scRow(r.parent);
      if (scHolds(p, kind, topic)) return { parent: r.parent, index: r.index + 1 };
    }
  }
  if (kind === 'day') return { parent: null, index: -1 };
  if (kind === 'request') {
    const t = scRows().find(r => r.type === 'topic' && r.topic_id === topic);
    if (t) return { parent: t.uid, index: -1 };
  }
  const want = kind === 'place' ? 'day' : 'place';
  const c = [...scRows()].reverse().find(r => r.type === want);
  if (!c) throw new Error(kind === 'place' ? 'Сначала добавьте день' : 'Сначала добавьте место');
  return { parent: c.uid, index: -1 };
}

function scRender() {
  const SC = S.sc;
  const d = SC && SC.draft;
  $('#scUpload').disabled = !(d && d.dirty);
  $('#scUndo').disabled = !(d && d.can_undo);
  $('#scRefresh').disabled = $('#scRound').disabled = $('#scUnround').disabled = !d;
  $('#scFixInfo').textContent = d && d.fixed ? 'номера зафиксированы' : 'номера по порядку';
  $('#scBackups').innerHTML = (SC && SC.backups.length ? SC.backups : []).map(b => `<option>${esc(b.replace(/\.json$/, ''))}</option>`).join('') || '<option value="">копий пока нет</option>';
  $('#scRollback').disabled = !(SC && SC.backups.length);
  if (!d) {
    $('#scState').textContent = '';
    $('#scTree').innerHTML = '<tr><td class="muted">Черновика ещё нет. Нажмите «Загрузить с сайта» — в конструктор попадёт текущее расписание с сайта.</td></tr>';
    $('#scAvail').innerHTML = '';
    $('#scChecks').innerHTML = '';
    return;
  }
  $('#scState').innerHTML = (d.dirty ? '· <span class="err">есть правки, которые ещё не выгружены на сайт</span>'
    : `· совпадает с сайтом (${esc(d.uploaded_at ? 'выгружено ' + d.uploaded_at : 'загружено ' + d.loaded_at)})`) +
    (d.dirty && d.site_changed_at ? `<div class="ask-err">Пока вы правили, расписание на сайте изменили (замечено ${esc(d.site_changed_at)}). При выгрузке их правки пропадут — программа покажет, какие. Чтобы их сохранить: «Загрузить с сайта» и повторить свои правки.</div>` : '');
  $('#scChecks').innerHTML = d.checks.map(c => `<details class="plan-issue warnish"><summary>${ic('alert', 'warn-ic')} ${esc(c.title)}: ${c.items.length}</summary>${askList(c.items)}</details>`).join('');
  const treeQ = ($('#scTreeQ')?.value || '').trim().toLowerCase();
  let matchUids = null, keepUids = null;
  if (treeQ) {
    matchUids = new Set();
    keepUids = new Set();
    const byUid = new Map(d.rows.map(r => [r.uid, r]));
    for (const r of d.rows) {
      const hay = `${r.seq || ''} ${r.title || ''} ${r.start || ''}`.toLowerCase();
      if (hay.includes(treeQ)) {
        matchUids.add(r.uid);
        for (let p = r; p; p = byUid.get(p.parent)) keepUids.add(p.uid);
      }
    }
    // если совпал контейнер (номинация/блок), показываем и вложенные строки
    for (const r of d.rows) {
      if (keepUids.has(r.uid)) continue;
      for (let p = byUid.get(r.parent); p; p = byUid.get(p.parent)) {
        if (matchUids.has(p.uid)) { keepUids.add(r.uid); break; }
      }
    }
  }
  let hideDepth = null;
  const out = [];
  for (const r of d.rows) {
    if (keepUids) {
      if (!keepUids.has(r.uid)) continue;
    } else {
      if (hideDepth !== null && r.depth > hideDepth) continue;
      hideDepth = scCollapsed.has(r.uid) ? r.depth : null;
    }
    const collapsed = !keepUids && scCollapsed.has(r.uid);
    const box = r.children ? `<span class="tw" data-tw="${r.uid}" role="button" tabindex="0" aria-expanded="${!collapsed}" aria-label="${collapsed ? 'Развернуть' : 'Свернуть'}">${ic(collapsed ? 'right' : 'chevron')}</span>` : '<span class="tw"></span>';
    const time = r.type === 'day' ? r.date : r.type === 'place' ? `${r.start}—${r.end}` : r.start;
    const len = ['request', 'event', 'break'].includes(r.type) ? r.length_text +
      (r.until ? ` <span class="${r.late ? 'err' : ''}" title="${r.late ? 'Программа до этого блока идёт дольше — он не может закончиться вовремя' : 'Блок заканчивается ровно в это время'}">до ${esc(r.until)}${r.late ? ' ' + ic('alert') : ''}</span>`
        : r.round ? ` <span title="Округлено до ${r.round} мин (задано ${r.base_length} мин)">${ic('snap')}</span>` : '')
      : r.count ? `${r.count} заявок` : '';
    const bad = r.type === 'request' && r.status !== 'approved';
    const gap = r.gap_text ? ` <span class="sc-gap ${Math.abs(r.gap) < d.close_gap ? 'err' : ''}" title="${esc(r.gap_tip)}">${ic('gap')} ${esc(r.gap_text)}</span>` : '';
    const edit = (r.type === 'topic' && r.children > 1 ? `<button data-sc="sort" title="Упорядочить заявки в блоке">${ic('sort')}</button>` : '') +
      (r.type !== 'request' ? `<button data-sc="edit" title="Изменить">${ic('pencil')}</button>` : '');
    out.push(`<tr data-uid="${r.uid}" tabindex="0" draggable="true" class="t-${r.type} ${r.uid === scSel ? 'sel' : ''} ${bad ? 'bad' : ''} ${r.withdrawn ? 'withdrawn' : ''} ${matchUids && matchUids.has(r.uid) ? 'sc-match' : ''}" ${r.withdrawn ? 'title="Снят в программе (на сайте остаётся)"' : ''}>
      <td class="seq">${esc(r.seq)}</td><td class="tm">${esc(time)}</td>
      <td style="padding-left:${r.depth * 18 + 6}px"><span class="grip" title="Перетащите строку">${ic('grip')}</span>${box}${esc(r.title)}${bad ? ` <span class="pill s-warn">${esc(r.status_label)}</span>` : ''}${gap}</td>
      <td class="len">${len}</td>
      <td class="acts"><button data-sc="up" title="Выше">${ic('up')}</button><button data-sc="down" title="Ниже">${ic('down')}</button>${edit}<button data-sc="remove" class="ghost" title="Убрать из расписания">${ic('x')}</button></td></tr>`);
  }
  $('#scTree').innerHTML = '<tbody>' + (out.length ? out.join('') : '<tr><td class="muted">Ничего не найдено по запросу.</td></tr>') + '</tbody>';
  const sel = scRow(scSel);
  $('#scTarget').textContent = sel ? `Новый блок встанет внутрь или после «${sel.title || sel.type}».` : 'Выделите строку — новый блок встанет туда; без выделения — в конец последнего места.';
  const availTop = $('#scAvail').closest('.sc-side').scrollTop;
  const availQ = ($('#scAvailQ')?.value || '').trim().toLowerCase();
  const availTopics = SC.available.map(t => {
    if (!availQ) return t;
    const tHit = `${t.code || ''} ${t.title || ''}`.toLowerCase().includes(availQ);
    if (tHit) return t;
    const reqs = t.requests.filter(r => (r.title || '').toLowerCase().includes(availQ));
    return reqs.length ? Object.assign({}, t, { requests: reqs }) : null;
  }).filter(Boolean);
  $('#scAvail').innerHTML = availTopics.map(t => `<details class="sc-topic" data-topic="${t.topic_id}" ${availQ || scOpenTopics.has(t.topic_id) ? 'open' : ''}>
    <summary><b>${esc(t.code)}</b> ${esc(t.title)} <span class="n">${t.requests.length}</span>
      ${t.in_plan ? '' : `<button data-addtopic="${t.topic_id}" title="Добавить номинацию блоком со всеми её заявками">+ блок</button>`}</summary>
    ${t.requests.map(r => `<div class="r"><span title="${esc(r.title)}">${esc(r.title)}</span>${r.status !== 'approved' ? `<span class="pill s-warn">${esc(r.status_label)}</span>` : ''}
      <small class="muted">${esc(r.length_text)}</small><button data-addreq="${r.id}" data-topic="${t.topic_id}" title="Добавить в расписание">+</button></div>`).join('') || '<div class="r muted">все заявки уже в расписании</div>'}
  </details>`).join('') || '<p class="muted">Ничего не найдено.</p>';
  $('#scAvail').closest('.sc-side').scrollTop = availTop;
}

async function scForm(title, r, yes) {
  const kind = r.type;
  const timed = kind === 'event' || kind === 'break';
  const iso = r.date ? r.date.split('.').reverse().join('-') : '';
  const html = `<div class="sc-form">
    ${kind !== 'request' ? `<label>Название<input id="fTitle" value="${esc(r.title || '')}"></label>` : ''}
    ${timed ? `<label>Длительность, минут<input id="fLen" type="number" min="0" step="0.5" value="${esc(r.round || r.until ? r.base_length ?? r.length : r.length ?? 10)}"></label>
      <label>Или закончить ровно в <input id="fUntil" type="time" value="${esc(r.until || '')}"></label>
      <p class="hint">Время окончания удобно для перерывов: блок растянется (или сожмётся) так, чтобы следующий начался ровно в это время, даже если номера до него сдвинутся. Оставьте поле пустым, чтобы блок шёл заданное число минут.${r.start ? ` Сейчас блок начинается в ${esc(r.start)}.` : ''}</p>` : ''}
    ${kind === 'place' ? `<label>Начало<input id="fStart" type="time" value="${esc(r.start || '12:00')}"></label>` : ''}
    ${kind === 'day' ? `<label>Дата<input id="fDate" type="date" value="${esc(iso)}"></label>` : ''}
  </div>`;
  if (!await ask(title, html, yes || 'Сохранить')) return null;
  const v = id => { const el = $('#' + id); return el ? el.value.trim() : null; };
  const out = {};
  if (v('fTitle') !== null) { if (!v('fTitle')) throw new Error('Название не может быть пустым'); out.title = v('fTitle'); }
  if (timed) {
    const len = v('fLen');
    if (len !== '' && (isNaN(+len) || +len < 0)) throw new Error('Длительность — число минут');
    if (len !== '') out.length = +len;
    out.until = v('fUntil') || '';
  }
  if (kind === 'place') { if (!/^\d{1,2}:\d{2}$/.test(v('fStart'))) throw new Error('Укажите время начала'); out.start = v('fStart'); }
  if (kind === 'day') { if (!v('fDate')) throw new Error('Укажите дату'); out.date = v('fDate').split('-').reverse().join('.'); }
  return out;
}

async function scEdit(r) {
  const f = await scForm(`Изменить: ${r.title || r.type}`, r);
  if (f) await scOp(Object.assign({ op: 'edit', uid: r.uid }, f));
}

function scDropPlan(target) {
  if (!scDrag || !target || target.uid === scDrag.uid) return null;
  for (let p = target; p; p = scRow(p.parent)) if (p.uid === scDrag.uid) return null;
  if (scHolds(target, scDrag.type, scDrag.topic_id)) return { mode: 'into', parent: target.uid, index: 0 };
  if (scHolds(scRow(target.parent), scDrag.type, scDrag.topic_id)) return { mode: 'after', parent: target.parent, index: target.index + 1 };
  return null;
}

const planName = () => (S.cfg && S.cfg.event ? S.cfg.event + ' ' : '') + 'Программа';

export function initProgram() {
  hooks.loadPlan = loadPlan;
  hooks.scGet = scGet;
  hooks.scReveal = scReveal;
  hooks.refreshAfterPlan = refreshAfterPlan;

  $('#progSource').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    $$('#progSource button').forEach(x => x.classList.toggle('on', x === b));
    $('#progPlan').hidden = b.dataset.v !== 'plan';
    $('#progDbView').hidden = b.dataset.v !== 'db';
    if (b.dataset.v === 'db') scGet().catch(err => toast(err.message, true));
  });
  $('#scAvail').addEventListener('toggle', e => {
    const d = e.target.closest('details[data-topic]'); if (!d) return;
    if (d.open) scOpenTopics.add(+d.dataset.topic); else scOpenTopics.delete(+d.dataset.topic);
  }, true);
  $('#scTree').addEventListener('click', guard(async e => {
    const tw = e.target.closest('[data-tw]');
    const tr = e.target.closest('tr[data-uid]'); if (!tr) return;
    const r = scRow(tr.dataset.uid);
    if (tw) { scCollapsed.has(r.uid) ? scCollapsed.delete(r.uid) : scCollapsed.add(r.uid); scRender(); return; }
    const b = e.target.closest('button[data-sc]');
    if (!b) { scSel = scSel === r.uid ? null : r.uid; scRender(); return; }
    const op = b.dataset.sc;
    if (op === 'up' || op === 'down') {
      if (op === 'up' && r.index === 0) throw new Error('Выше в этом блоке двигать некуда — перетащите строку мышью в другой блок');
      await scOp({ op: 'move', uid: r.uid, parent: r.parent, index: op === 'up' ? r.index - 1 : r.index + 2 });
    } else if (op === 'remove') {
      if (r.children && !await ask('Убрать блок?', `<p>«${esc(r.title)}» уберётся из расписания вместе со всем, что внутри (${r.children}). Заявки вернутся в список справа.</p>`, 'Убрать')) return;
      if (scSel === r.uid) scSel = null;
      await scOp({ op: 'remove', uid: r.uid });
    } else if (op === 'edit') {
      await scEdit(r);
    } else if (op === 'sort') {
      const html = `<p>Как расставить ${r.children} заявок в блоке «${esc(r.title)}»? Время номеров пересчитается.</p>
        <div class="sc-form">${[['number', 'По номеру карточки'], ['title', 'По алфавиту (названию)'], ['length', 'По длительности — короткие первыми'], ['reverse', 'В обратном порядке']]
          .map(([v, l], i) => `<label class="check"><input type="radio" name="scSort" value="${v}" ${i ? '' : 'checked'}> <span>${l}</span></label>`).join('')}</div>`;
      if (!await ask('Упорядочить блок', html, 'Упорядочить')) return;
      await scOp({ op: 'sort', uid: r.uid, by: $('input[name=scSort]:checked').value });
    }
  }));
  $('#scTree').addEventListener('dblclick', e => {
    const tr = e.target.closest('tr[data-uid]'); if (!tr) return;
    const r = scRow(tr.dataset.uid);
    if (r && r.request_id) hooks.openRequest(r.request_id, scRows().filter(x => x.request_id).map(x => x.request_id));
  });
  $('#scTree').addEventListener('dragstart', e => {
    const tr = e.target.closest('tr[data-uid]'); if (!tr) return;
    scDrag = scRow(tr.dataset.uid);
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', tr.dataset.uid);
  });
  $('#scTree').addEventListener('dragover', e => {
    const tr = e.target.closest('tr[data-uid]'); if (!tr) return;
    $$('#scTree .drop-after, #scTree .drop-into').forEach(x => x.classList.remove('drop-after', 'drop-into'));
    const plan = scDropPlan(scRow(tr.dataset.uid));
    if (!plan) return;
    e.preventDefault();
    tr.classList.add(plan.mode === 'into' ? 'drop-into' : 'drop-after');
  });
  $('#scTree').addEventListener('dragleave', e => { const tr = e.target.closest('tr'); if (tr) tr.classList.remove('drop-after', 'drop-into'); });
  $('#scTree').addEventListener('drop', guard(async e => {
    e.preventDefault();
    const tr = e.target.closest('tr[data-uid]');
    $$('#scTree .drop-after, #scTree .drop-into').forEach(x => x.classList.remove('drop-after', 'drop-into'));
    const plan = tr && scDropPlan(scRow(tr.dataset.uid));
    const uid = scDrag && scDrag.uid; scDrag = null;
    if (plan) { scSel = uid; await scOp({ op: 'move', uid, parent: plan.parent, index: plan.index }); }
  }));
  $('#scTree').addEventListener('dragend', () => { scDrag = null; });
  $$('.sc-add [data-add]').forEach(b => b.addEventListener('click', guard(async () => {
    let kind = b.dataset.add;
    let f = {};
    if (kind === 'custom' || kind === 'break') {
      f = await scForm(kind === 'custom' ? 'Свой блок' : 'Перерыв', { type: kind === 'custom' ? 'event' : 'break', title: kind === 'custom' ? '' : 'Перерыв', length: kind === 'custom' ? 10 : 20 }, 'Добавить');
      if (!f) return;
      if (kind === 'custom') kind = 'event';
    }
    const at = scInsertPoint(kind);
    await scOp({ op: 'add', kind, parent: at.parent, index: at.index, title: f.title || null, length: f.length ?? null, until: f.until || null });
  })));
  $('#scAvail').addEventListener('click', guard(async e => {
    const t = e.target.closest('[data-addtopic]'), r = e.target.closest('[data-addreq]');
    if (t) { e.preventDefault(); const at = scInsertPoint('topic'); await scOp({ op: 'add', kind: 'topic', topic_id: +t.dataset.addtopic, parent: at.parent, index: at.index }); }
    if (r) { const at = scInsertPoint('request', +r.dataset.topic); await scOp({ op: 'add', kind: 'request', request_id: +r.dataset.addreq, parent: at.parent, index: at.index }); }
  }));
  $('#scUndo').addEventListener('click', guard(() => scOp({ op: 'undo' })));
  document.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === 'z'
      && $('#tab-program').classList.contains('active') && !$('#progDbView').hidden
      && !e.target.matches('input, textarea, select') && !$('#scUndo').disabled) {
      e.preventDefault();
      $('#scUndo').click();
    }
  });
  $('#scRound').addEventListener('click', guard(async () => {
    const kinds = $('#scRoundEv').checked ? ['break', 'event'] : ['break'];
    await scOp({ op: 'round', minutes: +$('#scRoundMin').value, kinds });
    toast(`Округлено до ${$('#scRoundMin').value} минут: следующий блок после ${kinds.length > 1 ? 'перерыва или события' : 'перерыва'} начинается в «круглое» время`);
  }));
  $('#scUnround').addEventListener('click', guard(() => scOp({ op: 'round', minutes: 0, kinds: ['break', 'event'] })));
  $('#scExportJson').addEventListener('click', guard(() => download('schedule/export?fmt=json')));
  $('#scExportCsv').addEventListener('click', guard(() => download('schedule/export?fmt=csv')));
  $('#scTreeQ').addEventListener('input', debounce(() => S.sc && scRender(), 120));
  $('#scAvailQ').addEventListener('input', debounce(() => S.sc && scRender(), 120));
  $('#scRefresh').addEventListener('click', guard(async () => { S.sc = await api('schedule/refresh', {}); scRender(); toast('Заявки обновлены с сайта'); }));
  $('#scLoad').addEventListener('click', guard(async () => {
    try {
      S.sc = await api('schedule/load', {});
    } catch (e) {
      if (!/не выгружены/.test(e.message)) throw e;
      if (!await ask('Загрузить расписание с сайта?', `<div class="ask-warn">${esc(e.message)}</div>`, 'Загрузить и потерять правки')) return;
      S.sc = await api('schedule/load', { force: true });
    }
    scSel = null; scRender(); toast('Расписание загружено с сайта в конструктор');
  }));
  $('#scUpload').addEventListener('click', guard(async () => {
    const b = $('#scUpload'); busy(b, true, 'Проверяю…');
    let pv;
    try { pv = await api('schedule/preview', {}); } finally { busy(b, false); }
    const df = pv.diff;
    let html = '';
    if (pv.site_changed) {
      const sd = pv.site_diff;
      html += `<div class="ask-err"><b>Расписание на сайте изменили после того, как вы загрузили его в конструктор.</b> Если выгрузить черновик, эти изменения на сайте пропадут:` +
        askList([].concat(sd.added.map(x => 'добавлено: ' + x), sd.removed.map(x => 'убрано: ' + x), sd.moved, sd.changed.map(x => 'изменено: ' + x),
          sd.reordered ? [`переставлено заявок: ${sd.reordered}`] : [])) +
        'Чтобы их сохранить, нажмите «Отмена», затем «Загрузить с сайта» и повторить свои правки.</div>';
    }
    if (pv.checks.length) html += '<div class="ask-warn"><b>Проверьте перед выгрузкой:</b>' + pv.checks.map(c => `<details><summary>${esc(c.title)}: ${c.items.length}</summary>${askList(c.items)}</details>`).join('') + '</div>';
    const lines = [].concat(df.added.map(x => 'добавится: ' + x), df.removed.map(x => 'уберётся: ' + x), df.moved, df.changed.map(x => 'изменится: ' + x));
    html += `<p><b>Что изменится на сайте:</b> ${df.same ? 'ничего' : `${lines.length} изменений` + (df.reordered ? `, порядок заявок поменяется у ${df.reordered}` : '') + (df.retimed.length ? `, время сдвинется у ${df.retimed.length} блоков` : '')}</p>` +
      (lines.length ? askList(lines) : '') +
      (df.retimed.length ? `<details><summary>Сдвиг времени (${df.retimed.length})</summary>${askList(df.retimed)}</details>` : '') +
      `<p>${df.places.map(p => `${p.day ? esc(p.day) + ', ' : ''}«${esc(p.title)}»: ${esc(p.start)}—${esc(p.end)}`).join('; ')}</p>` +
      '<p class="hint">Перед записью программа сохранит копию нынешнего расписания с сайта — её можно вернуть кнопкой «Откатить». После записи расписание перечитывается с сайта и сверяется с отправленным.</p>';
    const warned = pv.site_changed || pv.checks.length;
    if (!await ask(warned ? 'Есть предупреждения — всё равно выгрузить?' : 'Выгрузить расписание на сайт?', html, warned ? 'Всё равно выгрузить' : 'Выгрузить на сайт')) return;
    busy(b, true, 'Выгружаю…');
    try { S.sc = await api('schedule/upload', { accept_site_changed: pv.site_changed }); } finally { busy(b, false); }
    scRender();
    toast('Расписание выгружено на сайт и проверено');
    await loadPlan(); await refreshAfterPlan();
    if (await ask('Сообщить участникам время?', '<p>Расписание на сайте обновлено. Отправить участникам их сквозной номер и время выхода — тем, кому его ещё не сообщали или у кого оно сдвинулось?</p>', 'Подобрать получателей')) {
      const r = await api('broadcast/time_recipients?shift=10');
      if (!r.rows.length) toast('Всем номерам актуальное время уже сообщено');
      else hooks.bcFromIds(`Время выступления: ${r.new} ещё не сообщали, ${r.rows.length - r.new} сдвинулось`, r.rows.map(x => x.id), 'time',
        { kind: 'time', why: Object.fromEntries(r.rows.map(x => [x.id, x.why])) });
    }
  }));
  $('#scRollback').addEventListener('click', guard(async () => {
    const name = $('#scBackups').value; if (!name) return;
    if (!await ask('Откатить расписание на сайте?', `<p>На сайт вернётся копия «${esc(name)}». Текущее расписание с сайта тоже сохранится копией, а черновик в конструкторе заменится этой копией.</p>`, 'Откатить')) return;
    S.sc = await api('schedule/rollback', { name: name + '.json' });
    scRender(); toast('Расписание на сайте возвращено к копии');
    await loadPlan(); await refreshAfterPlan();
  }));
  $('#planFetch').addEventListener('click', guard(async () => {
    const b = $('#planFetch'); busy(b, true, 'Загружаю…');
    try { S.plan = await api('plan/fetch', {}); } finally { busy(b, false); }
    renderPlan(); hooks.renderPrintFilters?.();
    await refreshAfterPlan();
    toast(`Расписание с сайта: ${S.plan.items} номеров, связано ${S.plan.matched}`);
  }));
  $('#planFile').addEventListener('change', guard(async () => {
    const f = $('#planFile').files[0]; if (!f) return;
    const fd = new FormData();
    fd.append('file', f); fd.append('start', $('#planStart').value || 1); fd.append('pad', $('#planPad').value || 3);
    S.plan = await api('plan/import', undefined, { method: 'POST', body: fd });
    $('#planFile').value = '';
    renderPlan(); hooks.renderPrintFilters?.();
    await refreshAfterPlan();
    toast(`Расписание загружено: ${S.plan.items} номеров, связано ${S.plan.matched}`);
  }));
  $('#planXlsx').addEventListener('click', guard(() => download('plan/export?fmt=xlsx', {})));
  $('#planCsv').addEventListener('click', guard(() => download('plan/export?fmt=csv', {})));
  $('#planTxt').addEventListener('click', guard(async () => {
    if (!S.plan) throw new Error('Расписание не загружено');
    const lines = S.plan.rows.map(r => r._kind === 'item'
      ? `${r['Время']}  ${r['Сквозной №']}. ${r['Название по программе']}`
      : `\n${r['Время']}  ${r['Номинация']}`);
    saveBlob(new Blob([lines.join('\n').trim() + '\n'], { type: 'text/plain;charset=utf-8' }), planName() + '.txt');
  }));
}
