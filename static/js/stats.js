/** Вкладка «Проверки»: проверки/аномалии, номера и названия карточек, «Что изменилось», аудитория и аналитика. */

import { $, $$, esc, ic, toast, api, guard, debounce, ask, nReq, statusPill, S, hooks } from './core.js';
import { reqF } from './filter.js';

const SCOLORS = { approved: 'var(--s-approved)', pending: 'var(--s-pending)', waiting: 'var(--s-waiting)', materials: 'var(--s-materials)', review: 'var(--s-review)', disapproved: 'var(--s-disapproved)' };
const scolor = s => SCOLORS[s] || 'var(--s-other)';
const fmtMin = m => m >= 60 ? `${Math.floor(m / 60)} ч ${Math.round(m % 60)} мин` : `${Math.round(m)} мин`;

function hlist(el, items, opts = {}) {
  const max = Math.max(1, ...items.map(i => i.n));
  $(el).innerHTML = items.map(i => `<div class="hl ${opts.search ? 'click' : ''} ${i.minor ? 'minor' : ''}" ${opts.search ? `data-q="${esc(i.label)}"` : ''} title="${esc(i.label)}: ${i.n}">
      <span class="hl-l">${esc(i.label)}</span><span class="hl-b"><i style="width:${100 * i.n / max}%"></i></span><span class="hl-n">${i.n}</span></div>`).join('')
    || '<p class="muted">Нет данных</p>';
}

function renderAudience(a) {
  const kpi = (v, l, t) => `<div class="kpi" ${t ? `title="${esc(t)}"` : ''}><div class="v">${v}</div><div class="l">${esc(l)}</div></div>`;
  $('#audKpis').innerHTML = kpi(a.people, 'участников') +
    kpi(a.guests, `иногородних (не ${a.home_city || '—'})`, 'Пригодится для расселения, трансфера и партнёрских скидок') +
    kpi(a.city_count, 'городов') +
    kpi(a.minors, `младше ${a.young_age} лет`, 'По полю «Возраст» в анкете') +
    kpi(a.age_median ?? '—', 'медианный возраст', `возраст указан у ${a.ages_known}`) +
    kpi(a.fandom_count, 'фэндомов') +
    kpi(a.announce_links, 'ссылок на анонсы участия', 'Можно репостить в соцсетях фестиваля') +
    kpi(a.vk_profiles, 'профилей ВКонтакте', 'Для отметок в постах');
  hlist('#audCities', a.cities, { search: true });
  hlist('#audAges', a.ages);
  hlist('#audNoms', a.people_by_nom);
  hlist('#audFandoms', a.fandoms, { search: true });
  hlist('#audChars', a.characters, { search: true });
}

// ---- номера и названия карточек

let NUM = [], NUM_SHOWN = [], NUM_LABELS = {}, numTicket = 0, numStVal = 'approved';
const numSel = new Set();
const numStatuses = () => (numStVal === 'approved' ? ['approved'] : S.meta.statuses.map(x => x.status).filter(x => x !== 'disapproved'));
const cardKinds = () => $$('input[name=cardKind]:checked').map(i => i.value);
const cardOverwrite = () => !!$('#cardOverwrite')?.checked;
const cardOffKey = () => 'c2cardOff:' + ((S.cfg && S.cfg.event) || '');

function cardOff() {
  try { return new Set(JSON.parse(localStorage.getItem(cardOffKey()) || '[]')); } catch (e) { return new Set(); }
}

function renderCardTopics() {
  if (!S.meta) return;
  const off = cardOff();
  $('#cardTopics').innerHTML = S.meta.topics.map(t => `<label class="check" data-tq="${esc(`${t.code || ''} ${t.title || ''}`.toLowerCase())}"><input type="checkbox" value="${t.id}" ${off.has(t.id) ? '' : 'checked'}>
    <span class="code">${esc(t.code)}</span><span>${esc(t.title)}</span><span class="n">${t.total || 0}</span></label>`).join('');
  filterCardTopics();
  cardTopicsSum();
}

function filterCardTopics() {
  const q = ($('#cardTopicsQ')?.value || '').trim().toLowerCase();
  $$('#cardTopics label').forEach(el => { el.hidden = !!(q && !(el.dataset.tq || '').includes(q)); });
}

function cardTopicsSum() {
  const all = $$('#cardTopics input'), on = all.filter(i => i.checked);
  $('#cardTopicsSum').textContent = on.length === all.length ? `все (${all.length})`
    : `${on.length} из ${all.length}`;
}

function saveCardTopics() {
  const off = $$('#cardTopics input').filter(i => !i.checked).map(i => +i.value);
  try { localStorage.setItem(cardOffKey(), JSON.stringify(off)); } catch (e) { /* без хранилища */ }
  cardTopicsSum();
  loadNumbers().catch(e => ($('#numInfo').textContent = e.message));
}

const cardTopics = () => {
  const all = $$('#cardTopics input'), on = all.filter(i => i.checked);
  return on.length === all.length ? null : on.map(i => +i.value);
};

function renderNumTable() {
  const q = ($('#numQ')?.value || '').trim().toLowerCase();
  NUM_SHOWN = q ? NUM.filter(x => `${x.code} ${x.nom} ${x.number} ${x.voting_number || ''} ${x.title} ${x.status_label}`.toLowerCase().includes(q)) : NUM;
  if (!NUM.length) {
    $('#numTable').innerHTML = '<tbody><tr><td class="muted">Нет заявок для заполнения.</td></tr></tbody>';
    numCount();
    return;
  }
  const SHORT = { number: 'номер', title: 'название', announcement: 'ведущим', diplom: 'диплом' };
  const tag = x => [
    ...x.todo.map(k => `<span class="pill" title="${esc(NUM_LABELS[k])}: пусто">${SHORT[k]}</span>`),
    ...(x.overwrite || []).map(k => `<span class="pill s-warn" title="${esc(NUM_LABELS[k])}: будет перезаписано заново">↻ ${SHORT[k]}</span>`),
    ...x.unknown.map(k => `<span class="pill pill-unk" title="${esc(NUM_LABELS[k])}: проверим на сайте при запуске — если уже заполнено, не тронем">${SHORT[k]}?</span>`),
  ].join(' ');
  const numCell = x => esc(x.number) + (x.voting_number != null && String(x.voting_number).trim() !== ''
    ? ` <span class="muted" title="Текущий номер карточки">(#${esc(x.voting_number)})</span>` : '');
  $('#numTable').innerHTML = '<thead><tr><th class="chk"><input type="checkbox" id="numSelAll" aria-label="Выбрать все показанные"></th><th>Номинация</th><th>Заявка №</th><th>Название / аккаунт</th><th>Статус</th><th>Действие</th></tr></thead><tbody>' +
    (NUM_SHOWN.length
      ? NUM_SHOWN.map(x => `<tr><td class="chk"><input type="checkbox" data-id="${x.id}" ${numSel.has(x.id) ? 'checked' : ''}></td><td class="nowrap">${esc(x.code)} · ${esc(x.nom)}</td><td class="nowrap">${numCell(x)}</td>
          <td><a href="#" data-open="${x.id}">${esc(x.title || '—')}</a></td><td>${statusPill(x.status, x.status_label)}</td><td>${tag(x)}</td></tr>`).join('')
      : '<tr><td colspan="6" class="muted">Ничего не найдено по фильтру.</td></tr>') + '</tbody>';
  numCount();
}

async function loadNumbers() {
  if (!S.meta) return;
  const kinds = cardKinds(), overwrite = cardOverwrite();
  if ($('#cardTopics').children.length !== S.meta.topics.length) renderCardTopics();
  const topics = cardTopics();
  if (!kinds.length || (topics && !topics.length)) {
    numTicket++; NUM = []; numSel.clear();
    $('#numInfo').textContent = kinds.length ? 'Отметьте хотя бы одну номинацию слева.' : 'Отметьте слева, какие поля нужно заполнить.';
    renderNumTable();
    return;
  }
  const ticket = ++numTicket;
  const r = await api('cards/preview', { statuses: numStatuses(), kinds, topics: topics || [], overwrite });
  if (ticket !== numTicket) return;
  NUM = r.rows; NUM_LABELS = r.labels; numSel.clear(); NUM.forEach(x => numSel.add(x.id));
  const cnt = {}, unk = {}, ov = {};
  NUM.forEach(x => {
    x.todo.forEach(k => (cnt[k] = (cnt[k] || 0) + 1));
    x.unknown.forEach(k => (unk[k] = (unk[k] || 0) + 1));
    (x.overwrite || []).forEach(k => (ov[k] = (ov[k] || 0) + 1));
  });
  const parts = kinds.map(k => {
    const bits = [];
    if (cnt[k]) bits.push(`пусто — <b>${cnt[k]}</b>`);
    if (ov[k]) bits.push(`перезапись — <b>${ov[k]}</b>`);
    if (unk[k]) bits.push(`проверим — <b>${unk[k]}</b>`);
    return bits.length ? `${NUM_LABELS[k].toLowerCase()} (${bits.join(', ')})` : '';
  }).filter(Boolean);
  $('#numInfo').innerHTML = NUM.length
    ? `<b>${overwrite ? 'К обновлению' : 'К заполнению'}: ${nReq(NUM.length)}</b> · ${parts.join(', ')}`
    : '<span class="ok">✓ Выбранные поля уже заполнены у всех заявок (или в номинациях нет правил для них).</span>';
  renderNumTable();
  $('#numUndo').hidden = !r.undo;
  if (r.undo) $('#numUndo').textContent = `Откатить запуск от ${r.undo.at} (${nReq(r.undo.count)})`;
}

function numCount() {
  const over = cardOverwrite();
  $('#numGo').disabled = !numSel.size;
  $('#numGo').textContent = numSel.size
    ? (over ? `Перезаписать на сайте: ${nReq(numSel.size)}` : `Заполнить на сайте: ${nReq(numSel.size)}`)
    : (over ? 'Перезаписать на сайте' : 'Заполнить на сайте');
  const info = $('#numSelInfo');
  if (info) info.textContent = NUM.length ? `Выбрано ${numSel.size} из ${NUM.length}` : '';
  const allCb = $('#numSelAll');
  if (allCb) {
    const shownSel = NUM_SHOWN.filter(x => numSel.has(x.id)).length;
    allCb.checked = NUM_SHOWN.length > 0 && shownSel === NUM_SHOWN.length;
    allCb.indeterminate = shownSel > 0 && shownSel < NUM_SHOWN.length;
  }
}

export async function pollNumbers(quiet) {
  const s = await api('cards/job');
  if (!s) return;
  $('#numProgress').hidden = false;
  $('#numStop').hidden = s.finished;
  $('#numGo').disabled = !s.finished;
  $('#numBar').style.width = (s.total ? 100 * s.done / s.total : 0) + '%';
  $('#numStat').textContent = (s.undo ? `Откат: ${s.done} из ${s.total}` : `Заявок: ${s.done} из ${s.total}, заполнено полей: ${s.filled}`) +
    (s.finished ? (s.stopped ? ' — остановлено из-за ошибки' : ' — готово') : s.current ? ' · ' + s.current : '');
  $('#numErrors').textContent = s.errors.join('\n');
  $('#numSkipFold').hidden = !s.skipped.length;
  $('#numSkipped').innerHTML = s.skipped.map(esc).join('<br>');
  if (!s.finished) return setTimeout(pollNumbers, 700);
  if (quiet) return;
  toast(s.stopped ? 'Заполнение карточек остановлено — см. ошибку' : (s.undo ? `Откат: заявок ${s.done}` : `Заполнено полей: ${s.filled}`), s.stopped);
  await hooks.loadMeta(); await loadNumbers();
}

// ---- что изменилось

const CH_KINDS = [['all', 'Все'], ['new', 'Новые'], ['status', 'Статус'], ['file', 'Файлы'], ['field', 'Поля анкеты'],
  ['title', 'Название'], ['number', 'Номер'], ['topic', 'Номинация'], ['removed', 'Удалены']];
let CH = null, chKind = 'all';

export async function loadChanges(base) {
  CH = await api('changes' + (base ? '?base=' + encodeURIComponent(base) : ''));
  const seen = CH.base === 'seen';
  const n = CH.items.length;
  for (const b of [$('#chBadge'), $('#chSubBadge')]) {
    if (!b) continue;
    b.hidden = !(seen && n);
    b.textContent = n;
    b.title = n ? `Изменилось с отметки «Просмотрено»: ${nReq(n)}` : '';
  }
  renderChanges();
}

function renderChanges() {
  if (!CH) return;
  $('#chBase').innerHTML = CH.bases.map(b => `<option value="${esc(b.id)}" ${b.id === CH.base ? 'selected' : ''}>${esc(b.label)}</option>`).join('')
    || '<option>нет сохранённых версий</option>';
  $('#chSub').textContent = CH.base ? `— ${nReq(CH.items.length)}` : '';
  $('#chKinds').innerHTML = CH_KINDS.filter(([k]) => k === 'all' || CH.counts[k]).map(([k, l]) =>
    `<button class="chip ${chKind === k ? 'on' : ''}" data-k="${k}">${esc(l)} <span class="n">${k === 'all' ? CH.items.length : CH.counts[k]}</span></button>`).join('');
  if (chKind !== 'all' && !CH.counts[chKind]) chKind = 'all';
  const items = CH.items.filter(i => chKind === 'all' || i.changes.some(c => c.type === chKind));
  $('#chList').innerHTML = !CH.base ? '<p class="muted">Пока не с чем сравнивать: версия появится после следующего обновления данных.</p>'
    : !items.length ? '<p class="muted">Ничего не изменилось.</p>'
    : items.map(i => `<div class="ch-item"><div class="ch-head">
        ${i.kind === 'removed' ? `<b>${esc(i.code)}</b>` : `<a href="#" data-open="${i.id}">${esc(i.code)}</a>`}
        <span>${esc(i.title || 'без названия')}</span><span class="muted">· ${esc(i.nom)}</span> ${statusPill(i.status, i.status_label)}
        <span class="when" title="Время последнего изменения заявки на сайте">${esc(i.update_time)}</span></div>
        <ul>${i.changes.map(c => `<li class="t-${c.type}">${esc(c.text)}</li>`).join('')}</ul></div>`).join('');
}

const STATS_PANELS = { checks: '#stChecks', changes: '#stChanges', cards: '#stCards', analytics: '#stAnalytics' };
let statsSub = (() => { try { return localStorage.getItem('c2statsSub') || 'checks'; } catch (e) { return 'checks'; } })();
if (!STATS_PANELS[statsSub]) statsSub = 'checks';

export function showStatsSub(name) {
  if (!STATS_PANELS[name]) name = 'checks';
  statsSub = name;
  $$('#statsMode button').forEach(b => b.classList.toggle('on', b.dataset.v === name));
  Object.entries(STATS_PANELS).forEach(([k, sel]) => ($(sel).hidden = k !== name));
  try { localStorage.setItem('c2statsSub', name); } catch (e) { /* без хранилища */ }
  loadStats();
}

const loadChecksOnly = guard(async () => {
  const openKinds = new Set($$('#checks details[open]').map(d => d.dataset.kind));
  const checks = await api('checks');
  const canRemind = c => S.bcTpl.builtin.some(t => t.key === c.kind) && c.items.some(i => i.id);
  const dupBtns = (ci, ii, i) => {
    if (i.dup_kind === 'merge') {
      return `<span class="dup-acts"><button type="button" data-dup-merge="${ci}:${ii}">Это один человек (склеить)</button><button type="button" class="ghost" data-dup-ignore="${ci}:${ii}">Разные люди (скрыть)</button></span>`;
    }
    if (i.dup_kind === 'split') {
      return `<span class="dup-acts"><button type="button" data-dup-split="${ci}:${ii}">Развести тёзок</button><button type="button" class="ghost" data-dup-ignore-split="${ci}:${ii}">Один человек (скрыть)</button></span>`;
    }
    return '';
  };
  $('#checks').innerHTML = checks.map((c, ci) => `<details class="check-item ${c.items.length ? 'bad' : 'good'}" data-kind="${esc(c.kind)}" ${openKinds.has(c.kind) ? 'open' : ''}>
    <summary><span class="ck">${c.items.length ? c.items.length : '✓'}</span> ${esc(c.title)}</summary>
    ${c.desc ? `<p class="hint">${esc(c.desc)}</p>` : ''}
    <ul>${c.items.map((i, ii) => `<li>${i.id ? `<a href="#" data-open="${i.id}">${esc(i.label)}</a>` : `<b>${esc(i.label)}</b>`}${i.links ? ': ' + i.links.map(x => `<a href="#" data-open="${x.id}" title="${esc([x.title, x.nom, x.status_label].filter(Boolean).join(' · '))}">${esc(x.code)}</a>`).join(', ') : ''}
      ${i.nom ? `<span class="muted">· ${esc(i.nom)} · ${esc(i.status)}</span>` : ''} ${i.note ? `<span class="muted">· ${esc(i.note)}</span>` : ''}
      ${i.sent ? `<span class="tag" title="Последняя рассылка этой заявке">писали ${esc(i.sent)}</span>` : ''}${dupBtns(ci, ii, i)}</li>`).join('')}</ul>
    ${canRemind(c) ? `<button class="remind" data-remind="${ci}">${ic('mail')} Напомнить участникам (${c.items.filter(i => i.id).length})</button>` : ''}
  </details>`).join('');
  $('#checks').onclick = guard(async e => {
    const pick = attr => {
      const btn = e.target.closest(`[${attr}]`);
      if (!btn) return null;
      const [ci, ii] = btn.getAttribute(attr).split(':').map(Number);
      return checks[ci]?.items?.[ii] || null;
    };
    const m = pick('data-dup-merge');
    if (m) {
      await api('aliases/merge', { keys: m.keys });
      toast('Склеено: ' + m.label);
      if (S.ci) hooks.loadCheckin?.(true);
      await loadChecksOnly();
      return;
    }
    const ig = pick('data-dup-ignore');
    if (ig) {
      await api('aliases/ignore', { keys: ig.keys });
      toast('Скрыто: ' + ig.label);
      await loadChecksOnly();
      return;
    }
    const sp = pick('data-dup-split');
    if (sp) {
      await api('aliases/split', { key: sp.key, groups: sp.groups });
      toast('Тёзки разведены: ' + sp.label);
      if (S.ci) hooks.loadCheckin?.(true);
      await loadChecksOnly();
      return;
    }
    const is = pick('data-dup-ignore-split');
    if (is) {
      await api('aliases/ignore', { split_key: is.key });
      toast('Скрыто: ' + is.label);
      await loadChecksOnly();
      return;
    }
    const rb = e.target.closest('[data-remind]');
    if (rb) { const c = checks[+rb.dataset.remind]; hooks.bcFromIds(c.title, c.items.filter(i => i.id).map(i => i.id), c.kind); return; }
    const o = e.target.closest('[data-open]'); if (!o) return;
    e.preventDefault();
    const ids = $$('[data-open]', o.closest('ul')).map(x => +x.dataset.open);
    hooks.openRequest(+o.dataset.open, ids);
  });
});

const loadAnalyticsOnly = guard(async () => {
  const [a, aud] = await Promise.all([api('analytics'), api('audience')]);
  renderAudience(aud);
  const total = a.statuses.reduce((x, s) => x + s.n, 0);
  const by = Object.fromEntries(a.statuses.map(s => [s.status, s.n]));
  const sceneMin = a.topics.reduce((x, t) => x + (t.minutes || 0), 0);
  const kpi = (v, l) => `<div class="kpi"><div class="v">${v}</div><div class="l">${esc(l)}</div></div>`;
  $('#kpis').innerHTML = kpi(total, 'всего заявок') + kpi(by.approved || 0, 'принято') +
    kpi(total - (by.approved || 0) - (by.disapproved || 0), 'в работе') + kpi(by.disapproved || 0, 'отклонено') +
    kpi(fmtMin(sceneMin), 'сцены у принятых номеров');
  const order = a.statuses.map(s => s.status);
  $('#legend').innerHTML = a.statuses.map(s => `<span><i style="background:${scolor(s.status)}"></i>${esc(s.label)}</span>`).join('');
  const max = Math.max(1, ...a.topics.map(t => t.total));
  $('#nomChart').innerHTML = a.topics.filter(t => t.total).sort((x, y) => y.total - x.total).map(t => `
    <div class="r"><span class="lbl" title="${esc(t.title)}">${esc(t.code ? t.code + ' · ' : '')}${esc(t.title)}</span>
      <span class="track" style="width:${100 * t.total / max}%">${order.filter(s => t.by_status[s]).map(s =>
        `<span style="flex:${t.by_status[s]};background:${scolor(s)}" title="${esc(a.statuses.find(x => x.status === s).label)}: ${t.by_status[s]}"></span>`).join('')}</span>
      <span class="num">${t.total}</span><span class="min muted">${t.minutes ? fmtMin(t.minutes) : ''}</span></div>`).join('') || '<p class="muted">Нет заявок</p>';
  const dmax = Math.max(1, ...a.updated_by_day.map(d => d.n));
  $('#dayChart').innerHTML = a.updated_by_day.map(d => `<div class="b" style="height:${100 * d.n / dmax}%" title="${esc(d.day)}: ${d.n}"></div>`).join('') || '<p class="muted">Нет данных</p>';
  const days = a.updated_by_day;
  $('#dayRange').textContent = days.length ? `${days[0].day} — ${days[days.length - 1].day}, максимум ${dmax} в день. Наведите на столбец, чтобы увидеть дату.` : '';
});

export const loadStats = guard(async () => {
  if (!S.meta) return;
  $$('#statsMode button').forEach(b => b.classList.toggle('on', b.dataset.v === statsSub));
  Object.entries(STATS_PANELS).forEach(([k, sel]) => ($(sel).hidden = k !== statsSub));
  if (statsSub === 'checks') await loadChecksOnly();
  else if (statsSub === 'changes') await loadChanges().catch(e => ($('#chList').textContent = e.message));
  else if (statsSub === 'cards') await loadNumbers().catch(e => ($('#numInfo').textContent = e.message));
  else if (statsSub === 'analytics') await loadAnalyticsOnly();
});

export function initStats() {
  hooks.loadStats = loadStats;
  hooks.loadChanges = loadChanges;
  hooks.pollNumbers = pollNumbers;
  hooks.showStatsSub = showStatsSub;

  $('#statsMode').addEventListener('click', e => {
    const b = e.target.closest('button[data-v]');
    if (b) showStatsSub(b.dataset.v);
  });
  $('#chBadge').addEventListener('click', e => {
    e.stopPropagation();
    statsSub = 'changes';
    hooks.showTab('stats');
  });

  document.addEventListener('click', e => {
    const h = e.target.closest('.hl.click'); if (!h) return;
    hooks.showTab('requests');
    reqF.reset();
    $('.rf-q', reqF.el).value = h.dataset.q;
    reqF.update();
  });
  $('#cardTopics').addEventListener('change', saveCardTopics);
  $('#cardTopicsQ').addEventListener('input', debounce(filterCardTopics, 120));
  $('#cardTopicsQuick').addEventListener('click', e => {
    const b = e.target.closest('[data-pick]');
    if (!b) return;
    $$('#cardTopics input').forEach(i => {
      const t = S.meta.topics.find(x => x.id === +i.value);
      i.checked = b.dataset.pick === 'all' || (b.dataset.pick === 'scene' && +t.duration > 0);
    });
    saveCardTopics();
  });
  $('#numStSeg').addEventListener('click', guard(async e => {
    const b = e.target.closest('button[data-v]');
    if (!b) return;
    numStVal = b.dataset.v;
    $$('#numStSeg button').forEach(x => x.classList.toggle('on', x === b));
    await loadNumbers();
  }));
  $$('input[name=cardKind]').forEach(i => i.addEventListener('change', guard(loadNumbers)));
  $('#cardOverwrite').addEventListener('change', guard(loadNumbers));
  $('#numQ').addEventListener('input', debounce(renderNumTable, 120));
  $('#numTable').addEventListener('change', e => {
    const cb = e.target;
    if (cb.id === 'numSelAll') {
      NUM_SHOWN.forEach(x => (cb.checked ? numSel.add(x.id) : numSel.delete(x.id)));
      $$('#numTable [data-id]').forEach(x => (x.checked = cb.checked));
    } else if (cb.dataset.id) {
      const id = +cb.dataset.id;
      if (cb.checked) numSel.add(id); else numSel.delete(id);
    }
    numCount();
  });
  $('#numTable').addEventListener('click', e => { const o = e.target.closest('[data-open]'); if (o) { e.preventDefault(); hooks.openRequest(+o.dataset.open, NUM_SHOWN.map(x => x.id)); } });
  $('#numGo').addEventListener('click', guard(async () => {
    const kinds = cardKinds(), overwrite = cardOverwrite();
    const what = kinds.map(k => NUM_LABELS[k].toLowerCase()).join(', ');
    if (overwrite) {
      const numNote = kinds.includes('number') ? ' Старые номера у выбранных карточек сначала освободятся, затем сайт пронумерует их заново по порядку.' : '';
      if (!await ask(
        'Принудительно перезаписать карточки?',
        `<p>Для <b>${nReq(numSel.size)}</b> сайт заново сгенерирует поля: <b>${esc(what)}</b> — включая уже заполненные.${numNote}</p><p class="muted">Прежние значения сохранятся в журнале, запуск можно будет откатить.</p>`,
        `Перезаписать: ${nReq(numSel.size)}`,
        true,
      )) return;
    } else {
      if (!await ask('Заполнить карточки на сайте?', `<p>Для <b>${nReq(numSel.size)}</b> сайт заполнит пустые поля: ${esc(what)} — как кнопкой «Auto» в панели координатора. Уже заполненное не меняется, запуск можно будет откатить.</p>`, `Заполнить: ${nReq(numSel.size)}`)) return;
    }
    await api('cards/apply', { statuses: numStatuses(), kinds, topics: cardTopics() || [], ids: [...numSel], overwrite });
    pollNumbers();
  }));
  $('#numUndo').addEventListener('click', guard(async () => {
    if (!await ask('Откатить запуск?', `<p>${esc($('#numUndo').textContent)}: поля, изменённые этим запуском, вернутся к прежним значениям (или очистятся, если были пустыми). Поля, которые с тех пор меняли вручную, программа не тронет.</p>`, 'Откатить на сайте', true)) return;
    await api('cards/undo', {});
    pollNumbers();
  }));
  $('#numStop').addEventListener('click', guard(() => api('cards/cancel', {})));

  $('#chBase').addEventListener('change', guard(() => loadChanges($('#chBase').value)));
  $('#chKinds').addEventListener('click', e => { const b = e.target.closest('[data-k]'); if (b) { chKind = b.dataset.k; renderChanges(); } });
  $('#chList').addEventListener('click', e => {
    const o = e.target.closest('[data-open]'); if (!o) return;
    e.preventDefault();
    hooks.openRequest(+o.dataset.open, $$('#chList [data-open]').map(x => +x.dataset.open));
  });
  $('#chSeen').addEventListener('click', guard(async () => {
    CH = await api('changes/seen', {});
    chKind = 'all';
    $('#chBadge').hidden = true;
    $('#chSubBadge').hidden = true;
    renderChanges();
    toast('Отмечено: следующие изменения будут считаться от этого момента');
  }));
}
