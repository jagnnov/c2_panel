/** Отметки на входе (локальная система учёта без записи на сайт). */

import { $, $$, esc, fillIcons, toast, api, download, guard, ask, statusPill, S, hooks } from './core.js';

const ciState = { show: 'all', role: 'all' };
const CI_LIMIT = 60;
const WAIT_LIMIT = 6;
const EN_RU = Object.fromEntries([...'qwertyuiop[]asdfghjkl;\'zxcvbnm,.`'].map((c, i) => [c, 'йцукенгшщзхъфывапролджэячсмитьбюё'[i]]));
const ciNorm = t => String(t || '').toLowerCase().replace(/ё/g, 'е').replace(/[«»"“”()]/g, ' ');
const ciWords = t => ciNorm(t).split(/[\s,.;:!?/\\|—–-]+/).filter(Boolean);
const ciDigits = t => String(t || '').replace(/\D/g, '');
const ciLayout = q => q.replace(/[a-z[\];',.`]/g, c => EN_RU[c] || c);

function ciPrepare(p) {
  const words = new Set();
  const add = t => ciWords(t).forEach(w => words.add(w));
  [p.last, p.first, p.middle, p.fio, p.nick, p.city].forEach(add);
  const nums = new Set();
  p.reqs.forEach(r => {
    add(r.code); add(r.nom); add(r.title); add(r.section); add(r.role);
    [r.number, r.seq, r.id, ciDigits(r.code)].forEach(n => { const d = ciDigits(n); if (d) { nums.add(d); nums.add(d.replace(/^0+/, '')); } });
  });
  p._words = [...words];
  p._nums = [...nums].filter(Boolean);
  p._phone = ciDigits(p.phone);
  p._primary = ciWords([p.last, p.first, p.fio, p.nick].join(' '));
}

function ciNear(a, b) {
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0, j = 0, diff = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { i++; j++; continue; }
    if (++diff > 1) return false;
    if (a.length > b.length) i++; else if (b.length > a.length) j++; else { i++; j++; }
  }
  return diff + (a.length - i) + (b.length - j) <= 1;
}

function ciTokenScore(p, tok) {
  if (/^\d+$/.test(tok)) {
    if (p._nums.includes(tok) || p._nums.includes(tok.replace(/^0+/, ''))) return 3;
    if (tok.length >= 4 && p._phone.endsWith(tok)) return 2;
    return 0;
  }
  if (p._primary.some(w => w.startsWith(tok))) return 4;
  if (p._words.some(w => w.startsWith(tok))) return 2;
  if (tok.length >= 4 && p._words.some(w => ciNear(w.slice(0, tok.length), tok) || ciNear(w, tok))) return 1;
  return 0;
}

function ciScore(p, toks) {
  let sum = 0;
  for (const t of toks) {
    const s = ciTokenScore(p, t);
    if (!s) return 0;
    sum += s;
  }
  return sum;
}

function ciSearch(q) {
  const base = ciWords(q);
  if (!base.length) return null;
  const variants = [base];
  if (/[a-z[\];',.`]/.test(ciNorm(q))) variants.push(ciWords(ciLayout(ciNorm(q))));
  const out = [];
  for (const p of S.ci.people) {
    const s = Math.max(...variants.map(v => ciScore(p, v)));
    if (s) out.push([s, p]);
  }
  out.sort((a, b) => b[0] - a[0] || a[1].name.localeCompare(b[1].name, 'ru'));
  return out.map(x => x[1]);
}

function ciHl(text, toks) {
  let h = esc(text);
  toks.filter(t => t.length > 1 && !/^\d+$/.test(t)).forEach(t => {
    const re = new RegExp('(^|[\\s«(-])(' + t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/е/g, '[её]') + ')', 'gi');
    h = h.replace(re, '$1<mark class="ci-hl">$2</mark>');
  });
  return h;
}

export function ciTime(at) { return at ? at.slice(11, 16) : ''; }

// Отметки по заявкам (для поиска и блока «Кого ждём»)
let ciReqLoading = null, ciReqTicket = 0;

export function ciReqLoad() {
  if (S.cireq !== null || ciReqLoading) return;
  const t = ++ciReqTicket;
  ciReqLoading = api('checkin/requests').catch(() => ({ any: false, reqs: {} })).then(r => {
    if (t !== ciReqTicket) return;
    S.cireq = r; ciReqLoading = null;
    if (S.reqRows.length) hooks.renderRequests?.(S.reqRows);
    if (S.ci && $('#tab-checkin').classList.contains('active')) renderWait();
  });
}

export function ciReqRefresh() {
  S.cireq = null; ciReqLoading = null; ciReqTicket++;
  if (S.reqRows.length) hooks.renderRequests?.(S.reqRows);
  if (S.ci && $('#tab-checkin').classList.contains('active')) renderWait();
}

export function attState(a) {
  if (!a) return null;
  const [n, came] = a.part ? [a.part, a.part_came] : [a.help, a.help_came];
  if (!n) return null;
  return came === n ? 'here' : came ? 'part' : 'away';
}

export function attendPill(a, short) {
  if (!a) return '';
  const names = (l, n) => l.slice(0, n).join(', ') + (l.length > n ? ` и ещё ${l.length - n}` : '');
  const tip = [a.missing.length ? 'Не пришли: ' + a.missing.join(', ') : '',
    a.missing_help.length ? 'Помощники не пришли: ' + a.missing_help.join(', ') : ''].filter(Boolean).join('. ');
  let main;
  if (!a.part) main = '';
  else if (a.part_came === a.part) main = `<span class="pill s-approved">${a.part > 1 ? 'все пришли' : 'пришли'}</span>`;
  else if (!a.part_came) main = `<span class="pill att-none">${a.part > 1 ? 'никто не пришёл' : 'не пришли'}</span>`;
  else main = `<span class="pill s-warn">пришли ${a.part_came} из ${a.part}</span>` +
    (short ? '' : ` <span class="muted">нет: ${esc(names(a.missing, 2))}</span>`);
  const help = a.help && a.help_came < a.help
    ? ` <span class="att-help">помощники ${a.help_came}/${a.help}</span>` : '';
  return `<span class="att" title="${esc(tip || 'Все отмечены')}">${main}${help}</span>`;
}

export async function loadCheckin(quiet) {
  try {
    S.ci = await api('checkin/people');
  } catch (e) {
    if (!quiet) $('#ciList').innerHTML = `<div class="card err">${esc(e.message)}</div>`;
    return;
  }
  S.ci.people.forEach(ciPrepare);
  renderCheckin();
  ciReqRefresh();
  if (!quiet && document.activeElement !== $('#ciQ')) $('#ciQ').focus();
}

export function renderCheckin() {
  if (!S.ci) return;
  const marks = S.ci.marks;
  const q = $('#ciQ').value;
  const found = ciSearch(q);
  let list = found || S.ci.people;
  const roleOk = p => ciState.role === 'all' || p.reqs.some(r => r.role === ciState.role);
  list = list.filter(p => roleOk(p) &&
    (ciState.show === 'all' || (ciState.show === 'came') === !!marks[p.key]));

  const pool = S.ci.people.filter(roleOk);
  const came = pool.filter(p => marks[p.key]).length;
  $('#ciStat').innerHTML = `Пришли: <b>${came}</b> из ${pool.length}`;

  const toks = found ? [...ciWords(q), ...ciWords(ciLayout(ciNorm(q)))] : [];
  const shown = list.slice(0, CI_LIMIT);
  const single = found && list.length === 1 ? list[0].key : null;
  $('#ciList').innerHTML = shown.length ? shown.map(p => {
    const m = marks[p.key];
    const nick = p.nick && p.name !== p.nick ? ` <span class="ci-nick">«${ciHl(p.nick, toks)}»</span>` : '';
    const meta = [p.city && ciHl(p.city, toks), p.age && esc(p.age + (/^\d+$/.test(p.age) ? ' лет' : '')),
      p.minor ? `<span class="pill s-pending">младше ${esc(S.prefs.young_age || 16)}</span>` : ''].filter(Boolean).join(' · ');
    const reqs = p.reqs.map(r => `<li>
        <span class="ci-role ${r.role === 'помощник' ? 'helper' : ''}">${esc(r.role === 'помощник' ? r.section || 'помощник' : 'участник')}</span>
        <a href="#" data-open="${r.id}">${ciHl(r.code, toks)}${r.number ? ' · заявка №' + esc(r.number) : ''}</a>
        <span class="${r.form_title ? 'form-title' : ''}">${ciHl(r.title || '', toks)}</span>
        <span class="muted">${ciHl(r.nom, toks)}${r.seq ? ' · № ' + esc(r.seq) + ' по программе' : ''}</span>
        ${r.task ? `<span class="muted">— ${esc(r.task)}</span>` : ''}
        ${r.status !== 'approved' ? statusPill(r.status, r.status_label) : ''}${r.withdrawn ? '<span class="pill s-disapproved">снят</span>' : ''}
      </li>`).join('');
    const act = m
      ? `<span class="ci-came"><i data-ic="check"></i> Пришли в ${esc(ciTime(m.at))}</span><button class="ghost ci-undo" data-key="${esc(p.key)}">Снять отметку</button>`
      : `<button class="primary ci-go" data-key="${esc(p.key)}">Отметить</button>`;
    return `<div class="ci-person ${m ? 'came' : ''} ${p.key === single ? 'hit' : ''}">
      <div class="ci-main"><div class="ci-name">${ciHl(p.name, toks)}${nick}</div>
        ${meta ? `<div class="ci-meta">${meta}</div>` : ''}<ul class="ci-reqs">${reqs}</ul></div>
      <div class="ci-act">${act}</div></div>`;
  }).join('') + (list.length > CI_LIMIT ? `<div class="ci-more muted">Показаны первые ${CI_LIMIT} из ${list.length} — уточните поиск</div>` : '')
    : `<div class="card muted">${found ? 'Никого не нашлось. Попробуйте фамилию, ник или номер заявки.' : 'Список пуст.'}</div>`;
  fillIcons($('#ciList'));
  renderWait();
}

export function renderWait() {
  const box = $('#ciWait');
  if ($('#ciQ').value.trim()) { box.hidden = true; return; }
  if (S.cireq === null) { ciReqLoad(); return; }
  const order = S.cireq.order || [];
  const wait = S.cireq.any ? order.filter(o => { const a = S.cireq.reqs[o.id]; return a && a.part && a.part_came < a.part; }) : [];
  box.hidden = !wait.length;
  if (!wait.length) return;
  const open = (() => { try { return localStorage.getItem('c2waitClosed') !== '1'; } catch (e) { return true; } })();
  box.innerHTML = `<details class="card ci-wait" ${open ? 'open' : ''}><summary><b>Кого ждём</b>
      <span class="muted">— ${order.some(o => o.seq) ? 'ближайшие по программе' : 'сценические'} номера, где пришли не все: ${wait.length}</span></summary>
    <ul>${wait.slice(0, WAIT_LIMIT).map(o => {
      const a = S.cireq.reqs[o.id];
      return `<li>${o.seq ? `<b class="seq-badge">${esc(o.seq)}</b>` : ''}${o.time ? ` <span class="muted">${esc(o.time)}</span>` : ''}
        <a href="#" data-open="${o.id}">${esc(o.code)}</a> <span>${esc(o.title)}</span>
        <span class="pill s-warn">${a.part_came} из ${a.part}</span>
        <span class="muted">нет:</span> ${a.missing.map(n => `<a href="#" class="ci-find" data-name="${esc(n)}">${esc(n)}</a>`).join(', ')}</li>`;
    }).join('')}</ul>${wait.length > WAIT_LIMIT ? `<div class="muted">и ещё ${wait.length - WAIT_LIMIT}</div>` : ''}</details>`;
  $('details', box).addEventListener('toggle', e => { try { localStorage.setItem('c2waitClosed', e.target.open ? '0' : '1'); } catch (x) { /* без хранилища */ } });
}

const ciChan = 'BroadcastChannel' in window ? new BroadcastChannel('c2checkin') : null;
function ciApplyMarks(marks) {
  if (!S.ci || JSON.stringify(marks) === JSON.stringify(S.ci.marks)) return;
  S.ci.marks = marks;
  if ($('#tab-checkin').classList.contains('active')) renderCheckin();
  ciReqRefresh();
}
if (ciChan) ciChan.onmessage = e => ciApplyMarks(e.data);
export function ciShare(marks) { if (ciChan) ciChan.postMessage(marks); }

async function ciPoll() {
  if (!S.ci || document.hidden || !$('#tab-checkin').classList.contains('active')) return;
  const r = await api('checkin/marks').catch(() => null);
  if (r) ciApplyMarks(r.marks);
}

async function ciMark(key, on) {
  const p = S.ci.people.find(x => x.key === key);
  if (!p) return;
  if (!on && !await ask('Снять отметку?', `<p>У «${esc(p.name)}» снимется отметка о приходе.</p>`, 'Снять отметку', true)) return;
  const r = await api('checkin/mark', { key, on, name: p.name });
  S.ci.marks = r.marks;
  ciShare(r.marks);
  ciReqRefresh();
  if (on) {
    toast(r.already ? `${p.name}: отметка уже стоит` : `Отметка: ${p.name}`);
    $('#ciQ').select();
  }
  renderCheckin();
  $('#ciQ').focus();
}

export function initCheckin() {
  hooks.loadCheckin = loadCheckin;
  hooks.renderCheckin = renderCheckin;
  hooks.ciReqRefresh = ciReqRefresh;
  hooks.ciShare = ciShare;

  setInterval(ciPoll, 5000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) ciPoll(); });

  $('#ciWait').addEventListener('click', e => {
    const f = e.target.closest('.ci-find');
    if (f) { e.preventDefault(); $('#ciQ').value = f.dataset.name; renderCheckin(); $('#ciQ').focus(); return; }
    const o = e.target.closest('[data-open]');
    if (o) { e.preventDefault(); hooks.openRequest(+o.dataset.open); }
  });
  $('#ciQ').addEventListener('input', () => renderCheckin());
  $('#ciQ').addEventListener('keydown', guard(async e => {
    if (e.key === 'Escape') { $('#ciQ').value = ''; renderCheckin(); return; }
    if (e.key !== 'Enter' || !S.ci) return;
    const hit = $('#ciList .ci-person.hit .ci-go');
    if (hit) { e.preventDefault(); await ciMark(hit.dataset.key, true); }
  }));
  $('#ciList').addEventListener('click', guard(async e => {
    const go = e.target.closest('.ci-go');
    if (go) return ciMark(go.dataset.key, true);
    const un = e.target.closest('.ci-undo');
    if (un) return ciMark(un.dataset.key, false);
    const o = e.target.closest('[data-open]');
    if (o) { e.preventDefault(); hooks.openRequest(+o.dataset.open); }
  }));
  ['ciShow', 'ciRole'].forEach(id => $('#' + id).addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    $$('#' + id + ' button').forEach(x => x.classList.toggle('on', x === b));
    ciState[id === 'ciShow' ? 'show' : 'role'] = b.dataset.v;
    renderCheckin();
    $('#ciQ').focus();
  }));
  $('#ciExport').addEventListener('click', guard(async () => {
    if (!S.ci) return;
    const rows = S.ci.people.map(p => ({
      'Отметка': S.ci.marks[p.key] ? S.ci.marks[p.key].at.slice(0, 16) : '',
      'Фамилия Имя': p.name, 'Ник': p.nick, 'Город': p.city, 'Возраст': p.age, 'Телефон': p.phone,
      'Заявки': p.reqs.map(r => `${r.code}${r.number ? ' №' + r.number : ''} ${r.title || ''} (${r.role === 'помощник' ? r.section || 'помощник' : 'участник'})`).join('; '),
    }));
    await download('rows/export', { rows, format: 'xlsx', filename: 'Отметки' });
  }));
}
