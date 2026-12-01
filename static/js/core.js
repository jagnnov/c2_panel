/** Общее состояние, хелперы, иконки, API-клиент и диалоги. */

export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** Разделяемое состояние между модулями (чтобы избегать глобальных let и циклических зависимостей). */
export const S = {
  meta: null,
  cfg: null,
  prefs: { stage_limit: 2, young_age: 16, helper_words: 'помощ' },
  plan: null,
  sc: null,
  ci: null,
  cireq: null,
  pmeta: null,
  tr: null,
  bcTpl: { builtin: [], own: [] },
  syncing: false,
  syncVersion: null,
  reqRows: [],
};

/** Реестр межмодульных функций: каждый модуль регистрирует свои обработчики при инициализации. */
export const hooks = {};

// ---------------------------------------------------------------- значки (SVG вместо эмодзи)

export const ICONS = {
  settings: '<path d="M21 4h-7M10 4H3M21 12h-9M8 12H3M21 20h-5M12 20H3M14 2v4M8 10v4M16 18v4"/>',
  mail: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/>',
  clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
  music: '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
  video: '<rect x="2" y="5" width="14" height="14" rx="2"/><path d="m16 10 6-3v10l-6-3"/>',
  alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4M12 17h.01"/>',
  grip: '<circle cx="9" cy="5" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="9" cy="19" r="1"/><circle cx="15" cy="5" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="15" cy="19" r="1"/>',
  pencil: '<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  up: '<path d="m5 12 7-7 7 7M12 19V5"/>',
  down: '<path d="M12 5v14M19 12l-7 7-7-7"/>',
  sort: '<path d="m21 16-4 4-4-4M17 20V4M3 8l4-4 4 4M7 4v16"/>',
  undo: '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/>',
  star: '<path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"/>',
  right: '<path d="m9 18 6-6-6-6"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  snap: '<path d="M12 17V3M6 11l6 6 6-6M19 21H5"/>',
  gap: '<path d="M8 3 4 7l4 4M4 7h16M16 21l4-4-4-4M20 17H4"/>',
  help: '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3M12 17h.01"/>',
  refresh: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
  more: '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
  folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
  moon: '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
};

export const ic = (name, cls) => `<svg class="ic${cls ? ' ' + cls : ''}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${ICONS[name] || ''}</svg>`;

export function fillIcons(root) {
  for (const el of (root.querySelectorAll ? root.querySelectorAll('i[data-ic]') : [])) el.outerHTML = ic(el.dataset.ic, el.className);
}

// ---------------------------------------------------------------- утилиты

export function toast(msg, isErr) {
  const t = $('#toast');
  t.textContent = msg;
  if (isErr) { $('#toastAlert').textContent = ''; setTimeout(() => ($('#toastAlert').textContent = msg), 50); }
  t.className = 'show' + (isErr ? ' err' : '');
  clearTimeout(t._h);
  t._h = setTimeout(() => (t.className = ''), isErr ? 6000 : 2500);
}

export async function api(path, body, opts = {}) {
  const init = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  Object.assign(init, opts);
  init.headers = Object.assign({}, init.headers, { 'X-C2Panel': '1' });
  const r = await fetch('/api/' + path, init);
  if (!r.ok) {
    let msg = 'Ошибка ' + r.status;
    try { const j = await r.json(); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); } catch (e) { /* не JSON */ }
    throw new Error(msg);
  }
  return opts.raw ? r : r.json();
}

export async function download(path, body) {
  const r = await api(path, body, { raw: true });
  const cd = r.headers.get('Content-Disposition') || '';
  const m = cd.match(/filename\*=UTF-8''([^;]+)/);
  saveBlob(await r.blob(), m ? decodeURIComponent(m[1]) : 'export');
}

export function saveBlob(blob, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

export function guard(fn) {
  return async (...a) => {
    try { await fn(...a); } catch (e) { toast(e.message, true); }
  };
}

export function busy(btn, on, label) {
  if (on) { btn._t = btn.innerHTML; btn.disabled = true; btn.setAttribute('aria-busy', 'true'); if (label) btn.textContent = label; }
  else { btn.disabled = false; btn.removeAttribute('aria-busy'); if (btn._t) btn.innerHTML = btn._t; }
}

export const plural = (n, one, few, many) => { const a = Math.abs(n) % 100, b = a % 10; return `${n} ${a > 10 && a < 20 ? many : b === 1 ? one : b > 1 && b < 5 ? few : many}`; };
export const nReq = n => plural(n, 'заявка', 'заявки', 'заявок');
export const debounce = (fn, ms) => { let h; return (...a) => { clearTimeout(h); h = setTimeout(() => fn(...a), ms); }; };

export const STATUS_NAMES = { pending: 'Проверяется (новая)', waiting: 'Нужен отклик автора', materials: 'Ждём материалы', review: 'Рассмотрена', approved: 'Принята', disapproved: 'Отклонена' };
export const STATUS_CLASS = { approved: 's-approved', disapproved: 's-disapproved', pending: 's-pending', waiting: 's-waiting', materials: 's-materials', review: 's-review' };
export const statusPill = (status, label) => `<span class="pill ${STATUS_CLASS[status] || 's-other'}">${esc(label || status)}</span>`;
export const notRejected = s => s !== 'disapproved';

export const minorTip = () => `Есть участники младше ${S.prefs.young_age} лет (по полю «Возраст» в анкете). Нужны согласие родителей и сопровождающий.`;
export const minorMark = on => on ? `<span class="minor-mark" title="${minorTip()}">!</span>` : '';
export const formTitle = t => `<span class="form-title" title="Из анкеты: наименования карточки пока нет">${esc(t)}</span>`;

export function safeUrl(u) {
  try { const x = new URL(String(u || '')); return x.protocol === 'http:' || x.protocol === 'https:' ? x.href : null; }
  catch (e) { return null; }
}

export function fmtBytes(b) {
  return b > 1e9 ? (b / 1e9).toFixed(2) + ' ГБ' : b > 1e6 ? (b / 1e6).toFixed(1) + ' МБ' : Math.round(b / 1e3) + ' КБ';
}

export function fmtSec(sec) {
  if (sec == null || sec === '' || isNaN(sec)) return '';
  sec = Math.round(sec);
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), ss = String(sec % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

export function sortRows(rows, getVal, dir = 1) {
  return [...rows].sort((a, b) => {
    const va = getVal(a), vb = getVal(b);
    const ea = va === null || va === undefined || va === '';
    const eb = vb === null || vb === undefined || vb === '';
    if (ea && eb) return 0;
    if (ea) return 1;
    if (eb) return -1;
    if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * dir;
    return String(va).localeCompare(String(vb), 'ru', { numeric: true, sensitivity: 'base' }) * dir;
  });
}

export function renderTable(table, columns, rows, onRow, sortOpt) {
  let view = rows;
  if (sortOpt && sortOpt.col && columns.includes(sortOpt.col)) {
    view = sortRows(rows, r => r[sortOpt.col], sortOpt.dir);
  }
  table.innerHTML = '<thead><tr>' + columns.map(c => {
    const cls = sortOpt ? ('sortable' + (sortOpt.col === c ? (sortOpt.dir > 0 ? ' sort-asc' : ' sort-desc') : '')) : '';
    return `<th${cls ? ` class="${cls}" data-sort="${esc(c)}"` : ''}>${esc(c)}</th>`;
  }).join('') + '</tr></thead><tbody>' +
    view.map((r, i) => `<tr data-i="${i}" ${onRow ? 'tabindex="0"' : ''} class="${r._warn ? 'warn' : ''}">` + columns.map((c, j) => `<td>${j === 0 ? minorMark(r._minor) : ''}${esc(r[c])}</td>`).join('') + '</tr>').join('') + '</tbody>';
  table.onclick = e => {
    const th = sortOpt && e.target.closest('thead th[data-sort]');
    if (th) {
      const col = th.dataset.sort;
      sortOpt.dir = sortOpt.col === col ? -sortOpt.dir : 1;
      sortOpt.col = col;
      renderTable(table, columns, rows, onRow, sortOpt);
      return;
    }
    if (!onRow) return;
    const tr = e.target.closest('tbody tr');
    if (tr) onRow(view[+tr.dataset.i], +tr.dataset.i);
  };
}

export function ask(title, html, yes, danger) {
  return new Promise(resolve => {
    const d = $('#askDlg');
    $('#askTitle').textContent = title;
    $('#askBody').innerHTML = html;
    $('#askYes').textContent = yes || 'Продолжить';
    $('#askYes').className = danger ? 'danger-fill' : 'primary';
    const done = v => { d.onclose = null; d.close(); resolve(v); };
    $('#askYes').onclick = () => done(true);
    $('#askNo').onclick = () => done(false);
    d.onclose = () => resolve(false);
    d.showModal();
    (danger ? $('#askNo') : $('#askYes')).focus();
  });
}

export function askInput(title, label, defaultValue = '', placeholder = '', yes = 'Сохранить') {
  return new Promise(resolve => {
    const d = $('#askDlg');
    $('#askTitle').textContent = title;
    $('#askBody').innerHTML = `<div class="sc-form"><label>${esc(label)}<input id="askInp" value="${esc(defaultValue)}" placeholder="${esc(placeholder)}"></label></div>`;
    $('#askYes').textContent = yes;
    $('#askYes').className = 'primary';
    const inp = $('#askInp');
    const done = v => { d.onclose = null; d.close(); resolve(v); };
    const submit = () => { const v = inp.value.trim(); if (v) done(v); else inp.focus(); };
    $('#askYes').onclick = submit;
    $('#askNo').onclick = () => done(null);
    inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); submit(); } };
    d.onclose = () => resolve(null);
    d.showModal();
    inp.focus();
    inp.select();
  });
}

let lbItems = [], lbIdx = 0;
function renderLightbox() {
  const it = lbItems[lbIdx];
  if (!it) return;
  $('#lbImg').src = it.url;
  $('#lbImg').alt = it.title || '';
  $('#lbTitle').textContent = it.title || 'Фото';
  $('#lbCount').textContent = lbItems.length > 1 ? `${lbIdx + 1} / ${lbItems.length}` : '';
  $('#lbOrig').href = it.url;
  $('#lbPrev').hidden = lbItems.length < 2;
  $('#lbNext').hidden = lbItems.length < 2;
  $('#lbPrev').disabled = lbIdx <= 0;
  $('#lbNext').disabled = lbIdx >= lbItems.length - 1;
}
export function closeLightbox() {
  const lb = $('#lightbox');
  if (!lb || lb.hidden) return;
  lb.hidden = true;
  $('#lbImg').src = '';
}
export function openLightbox(items, idx = 0) {
  lbItems = items;
  lbIdx = Math.max(0, Math.min(idx, items.length - 1));
  $('#lightbox').hidden = false;
  renderLightbox();
}
export function initLightbox() {
  const lb = $('#lightbox');
  if (!lb) return;
  lb.addEventListener('click', e => { if (e.target.closest('[data-lb-close]')) closeLightbox(); });
  $('#lbPrev').addEventListener('click', () => { if (lbIdx > 0) { lbIdx--; renderLightbox(); } });
  $('#lbNext').addEventListener('click', () => { if (lbIdx < lbItems.length - 1) { lbIdx++; renderLightbox(); } });
  document.addEventListener('keydown', e => {
    if (lb.hidden) return;
    if (e.key === 'Escape') { e.stopPropagation(); closeLightbox(); }
    if (e.key === 'ArrowLeft' && lbIdx > 0) { e.stopPropagation(); lbIdx--; renderLightbox(); }
    if (e.key === 'ArrowRight' && lbIdx < lbItems.length - 1) { e.stopPropagation(); lbIdx++; renderLightbox(); }
  }, true);
}

export const askList = items => `<div class="ask-list"><ul>${items.map(x => `<li>${esc(x)}</li>`).join('')}</ul></div>`;

// ---------------------------------------------------------------- доступность

const ICON_ONLY = /^[^0-9A-Za-zА-Яа-яЁё]*$/;
export function labelIcons(root) {
  for (const el of root.querySelectorAll ? root.querySelectorAll('button[title], [role=button][title]') : []) {
    if (!el.hasAttribute('aria-label') && ICON_ONLY.test(el.textContent.trim())) el.setAttribute('aria-label', el.title);
  }
}

export function foldHints(root) {
  for (const p of root.querySelectorAll('p.hint:not([id]), div.hint:not([id])')) {
    if (p.closest('details.help, .dlg') || p.textContent.length < 170) continue;
    const text = p.innerHTML;
    const m = text.match(/^(.{40,220}?[.!?»])\s+(?=[А-ЯЁA-Z«(])/s);
    if (!m) continue;
    const d = document.createElement('details');
    d.className = 'help';
    d.innerHTML = `<summary>${m[1]} <span class="more">Подробнее</span></summary><p class="hint">${text.slice(m[0].length)}</p>`;
    p.replaceWith(d);
  }
}

export function initA11y() {
  new MutationObserver(ms => ms.forEach(m => m.addedNodes.forEach(n => {
    if (n.nodeType === 1) { fillIcons(n.parentNode || n); labelIcons(n.parentNode || n); }
  }))).observe(document.body, { childList: true, subtree: true });
  fillIcons(document);
  labelIcons(document);
  foldHints(document);
  document.addEventListener('keydown', e => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('tr[tabindex], [role=button][tabindex]')) {
      e.preventDefault();
      const cell = e.target.matches('tr') ? e.target.querySelector('td') : e.target;
      (cell || e.target).click();
    }
  });
}
