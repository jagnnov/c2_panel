/** Вкладка «Медиа»: скачивание/переименование файлов, выбор папки и «Проверка фонограмм». */

import { $, $$, esc, ic, toast, api, download, guard, debounce, askInput, sortRows, fmtBytes, fmtSec, notRejected, S, hooks } from './core.js';
import { mediaF } from './filter.js';

const BUILTIN = [
  { name: 'Папка на номинацию', folder: '{nom}', file: '{code} {num}. {title} ({field})' },
  { name: 'Папка на заявку', folder: '{nom}/{code} {num}. {title}', file: '{field}' },
  { name: 'Для презентации (C2 Presentation)', folder: '', file: '{seq} {code} {num}. {title}' },
  { name: 'Всё в одну папку (FestEngine)', folder: '', file: '{code} {num:3}. {title}' },
  { name: 'По номеру заявки и нику', folder: '{code}', file: '№{req} {f1:Ник} - {title} ({field})' },
];
const STATE_TXT = { new: 'новый', updated: 'обновлён', rename: 'переименуется', done: 'скачан' };
const TR_STATE = { ok: '', missing: 'не скачан', outdated: 'устарел', unreadable: 'не читается' };
const TR_KIND = { audio: ic('music'), video: ic('video'), link: ic('link') };

let mediaItems = [];
const mediaSel = new Set();
let PLACEHOLDERS = [];
let lastTplInput = null;
let mediaActive = false;

export function insertAtCursor(inp, text) {
  const pos = inp.selectionStart ?? inp.value.length;
  inp.value = inp.value.slice(0, pos) + text + inp.value.slice(inp.selectionEnd ?? pos);
  inp.focus();
  inp.selectionStart = inp.selectionEnd = pos + text.length;
}

export async function askPlaceholder(ph) {
  if (ph === '{f:Поле}' || ph === '{f1:Поле}') {
    const f = await askInput('Поле анкеты', 'Название поля анкеты (как на сайте), например «Ник» или «Город»', 'Ник', 'Ник', 'Вставить');
    return f ? ph.replace('Поле', f) : null;
  }
  return ph;
}

export function renderMediaFields() {
  const files = [...new Set(S.meta.fields.filter(f => f.type === 'file' || f.type === 'image').map(f => f.title))];
  const mf = $('#mediaFields');
  const prev = new Set($$('#mediaFields input:checked').map(i => i.value));
  const had = mf.dataset.ready;
  mf.innerHTML = files.map(t => `<label class="check"><input type="checkbox" value="${esc(t)}" ${!had || prev.has(t) ? 'checked' : ''}><span>${esc(t)}</span></label>`).join('')
    || '<span class="muted">Нет полей с файлами</span>';
  mf.dataset.ready = '1';
  if ($('#tab-media').classList.contains('active')) refreshMediaSoon();
}

export function renderTplCards() {
  const user = (S.cfg && S.cfg.templates) || [];
  const all = BUILTIN.map((t, i) => Object.assign({ id: 'b' + i }, t)).concat(user.map((t, i) => Object.assign({ id: 'u' + i, mine: true }, t)));
  const cur = [$('#tplFolder').value, $('#tplName').value].join('|');
  $('#tplCards').innerHTML = all.map(t => `<button class="tplcard ${[t.folder, t.file].join('|') === cur ? 'on' : ''}" data-id="${t.id}">
    <b>${t.mine ? ic('star', 'mine-ic') + ' ' : ''}${esc(t.name)}</b><code>${esc((t.folder ? t.folder + '/' : '') + t.file)}</code></button>`).join('');
  const sel = all.find(t => [t.folder, t.file].join('|') === cur);
  $('#tplDelete').hidden = !(sel && sel.mine);
  $('#tplDelete').dataset.id = sel && sel.mine ? sel.id : '';
}

function tplShort() {
  $('#tplShort').textContent = ($('#tplFolder').value ? $('#tplFolder').value + '/' : '') + $('#tplName').value;
}

function tplChanged() {
  tplShort();
  try { localStorage.setItem('c2tpl', JSON.stringify([$('#tplFolder').value, $('#tplName').value])); } catch (e) { /* без хранилища */ }
  renderTplCards();
  refreshMediaSoon();
}

export async function loadPlaceholders() {
  const p = await api('media/placeholders');
  PLACEHOLDERS = p.placeholders;
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem('c2tpl') || 'null'); } catch (e) { /* без хранилища */ }
  $('#tplFolder').value = saved ? saved[0] : p.folder;
  $('#tplName').value = saved ? saved[1] : p.name;
  const btn = ([k, d, ex]) => `<button data-ph="{${esc(k)}}" title="${esc(d)}"><code>{${esc(k)}}</code><small>${esc(d)}${ex ? ' — <i>' + esc(ex) + '</i>' : ''}</small></button>`;
  $('#phList').innerHTML = PLACEHOLDERS.map(btn).join('');
  $('#bcPh').innerHTML = PLACEHOLDERS.filter(([k]) => !['field', 'section', 'n', 'orig'].includes(k)).map(btn).join('');
  renderTplCards();
}

export const refreshMediaSoon = debounce(() => {
  updateTplExamples().catch(() => {});
  if (!mediaActive) return;
  try { mediaQuery(); } catch (e) { clearMedia(e.message); return; }
  findMedia(true).catch(e => clearMedia(e.message));
}, 400);

function clearMedia(msg) {
  mediaItems = []; mediaSel.clear();
  $('#mediaList').innerHTML = `<p class="muted">${esc(msg)}</p>`;
  $('#mediaSel').textContent = '';
}

function mediaQuery() {
  const fields = $$('#mediaFields input:checked').map(i => i.value);
  if (!fields.length) throw new Error('Выберите хотя бы одно поле с файлами');
  return Object.assign(mediaF.get(), { fields, folder_tpl: $('#tplFolder').value, name_tpl: $('#tplName').value });
}

async function updateTplExamples() {
  if (!S.meta || !S.cfg.has_token) return;
  let q;
  try { q = mediaQuery(); } catch (e) { $('#tplExamples').textContent = e.message; return; }
  const r = await api('media/preview', q);
  tplShort();
  $('#tplShortEx').innerHTML = r.examples.length ? `— например: <code>${esc(r.examples[0].rel)}</code>` +
    (r.adjusted ? ` <span class="warnline">${ic('alert', 'warn-ic')} ${r.adjusted} имён поправлено для Windows</span>` : '') : '';
  $('#tplExamples').innerHTML = r.examples.length
    ? r.examples.map(x => `<div class="ex"><code>${esc(x.rel)}</code>${x.kind === 'link' ? ' <span class="muted">(ссылка: расширение станет известно при скачивании)</span>' : ''}</div>`).join('') +
      `<div class="muted">…и ещё ${Math.max(0, r.total - r.examples.length)} файлов по текущему фильтру</div>` +
      (r.adjusted ? `<div class="warnline">${ic('alert', 'warn-ic')} Имена ${r.adjusted} файлов поправлены, чтобы их можно было сохранить в Windows: убраны запрещённые символы (\\ / : * ? " < > |) или имя укорочено (не длиннее ${120} символов, весь путь — до 250). Например: ` +
        r.adjusted_examples.map(x => `<code>${esc(x.rel)}</code> <span class="muted">(${esc(x.why.join(', '))})</span>`).join('; ') + '</div>' : '')
    : 'По текущему фильтру файлов нет.';
}

async function findMedia(keepSel) {
  mediaActive = true;
  const r = await api('media/list', mediaQuery());
  const firstLoad = !keepSel || !mediaItems.length;
  mediaItems = r.items;
  if (firstLoad) { mediaSel.clear(); mediaItems.forEach(i => mediaSel.add(i.key)); }
  else { const keys = new Set(mediaItems.map(i => i.key)); [...mediaSel].forEach(k => keys.has(k) || mediaSel.delete(k)); }
  renderMedia();
}

function renderMedia() {
  const groups = new Map();
  for (const it of mediaItems) {
    if (!groups.has(it.nom)) groups.set(it.nom, new Map());
    const g = groups.get(it.nom);
    if (!g.has(it.request_id)) g.set(it.request_id, []);
    g.get(it.request_id).push(it);
  }
  const open = new Set($$('#mediaList details[open]').map(d => d.dataset.nom));
  $('#mediaList').innerHTML = [...groups].map(([nom, reqs]) => {
    const files = [...reqs.values()].flat();
    return `<details class="mgroup" data-nom="${esc(nom)}" ${open.has(nom) ? 'open' : ''}><summary>
      <input type="checkbox" data-group="${esc(nom)}"> ${esc(nom)} <span class="n">${reqs.size} заявок · ${files.length} файлов</span></summary>` +
      [...reqs].map(([rid, its]) => `<div class="mreq"><div class="mreq-head">
        <input type="checkbox" data-req="${rid}"> <b>${esc(its[0].code)} ${esc(its[0].num)}</b> ${esc(its[0].title)}
        <a href="#" data-open="${rid}">открыть заявку</a></div>` +
        its.map(it => `<label class="mfile"><input type="checkbox" data-key="${esc(it.key)}" ${mediaSel.has(it.key) ? 'checked' : ''}>
          <span class="path">${esc(it.rel)}</span>
          <span class="tag ${it.state}">${STATE_TXT[it.state]}</span>
          ${it.kind === 'link' ? '<span class="tag link" title="' + esc(it.url) + '">ссылка</span>' : ''}</label>`).join('') + '</div>').join('') +
      '</details>';
  }).join('') || '<p class="muted">Файлов не найдено.</p>';
  syncMediaChecks();
}

function syncMediaChecks() {
  const set = (cb, keys) => {
    const n = keys.filter(k => mediaSel.has(k)).length;
    cb.checked = n === keys.length; cb.indeterminate = n > 0 && n < keys.length;
  };
  $$('#mediaList [data-req]').forEach(cb => set(cb, mediaItems.filter(i => String(i.request_id) === cb.dataset.req).map(i => i.key)));
  $$('#mediaList [data-group]').forEach(cb => set(cb, mediaItems.filter(i => i.nom === cb.dataset.group).map(i => i.key)));
  $('#mediaSel').textContent = mediaItems.length ? `Выбрано ${mediaSel.size} из ${mediaItems.length}` : '';
}

function chooseDir(start) {
  return new Promise(resolve => {
    const d = $('#dirDlg');
    let cur = '';
    const show = async path => {
      let r;
      try { r = await api('dirs', { path }); } catch (e) { toast(e.message, true); return; }
      cur = r.path;
      $('#dirPath').textContent = r.path;
      $('#dirUp').disabled = !r.parent;
      $('#dirUp').dataset.go = r.parent;
      $('#dirPlaces').innerHTML = [...r.roots, ...r.places].map(p =>
        `<button class="ghost${p.path === r.path ? ' on' : ''}" data-go="${esc(p.path)}">${esc(p.name)}</button>`).join('');
      $('#dirList').innerHTML = r.dirs.length
        ? r.dirs.map(n => `<button class="dir" role="option" data-go="${esc(r.path.replace(/[\\/]$/, '') + r.sep + n)}">${ic('folder')} ${esc(n)}</button>`).join('')
        : '<div class="muted">Вложенных папок нет — можно выбрать эту или создать новую ниже.</div>';
    };
    const done = v => { d.onclose = null; d.close(); resolve(v); };
    d.onclick = e => { const b = e.target.closest('[data-go]'); if (b && b.dataset.go) show(b.dataset.go); };
    $('#dirMk').onclick = guard(async () => {
      const name = $('#dirNew').value.trim(); if (!name) throw new Error('Впишите имя новой папки');
      const r = await api('dirs/mkdir', { path: cur, name });
      $('#dirNew').value = '';
      await show(r.path);
    });
    $('#dirNew').onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); $('#dirMk').click(); } };
    $('#dirOk').onclick = () => done(cur);
    $('#dirCancel').onclick = () => done('');
    d.onclose = () => resolve('');
    show(start || '~').then(() => { d.showModal(); $('#dirOk').focus(); });
  });
}

export async function pollJob(quiet) {
  const s = await api('media/job');
  if (!s) return;
  $('#mediaProgress').hidden = false;
  $('#mediaGo').disabled = !s.finished;
  $('#mediaStop').hidden = s.finished;
  $('#mediaBar').style.width = (s.total ? 100 * s.done / s.total : 0) + '%';
  $('#mediaStat').textContent = `${s.done} / ${s.total} · скачано ${s.downloaded} (${fmtBytes(s.bytes)}) · переименовано ${s.renamed} · без изменений ${s.skipped}` +
    (s.failed ? ` · не скачалось ${s.failed}` : '') +
    (s.finished ? (s.cancelled ? ' — остановлено' : ' — готово') : s.current.length ? ' · ' + s.current[0] : '');
  $('#mediaErrors').textContent = s.errors.join('\n');
  $('#mediaFailedRow').hidden = !(s.finished && s.failed);
  $('#trJob').textContent = s.finished ? '' : 'Идёт скачивание: ' + $('#mediaStat').textContent;
  if (!s.finished) setTimeout(pollJob, 800);
  else if (!quiet) {
    if (s.done) toast(s.cancelled ? 'Скачивание остановлено' : 'Скачивание завершено');
    findMedia(true).catch(() => {});
    checkPresentation();
    if (S.tr) runTracks().catch(() => {});
  }
}

export async function checkPresentation() {
  const btn = $('#mediaOpenC2P');
  if (!btn) return null;
  try {
    const src = $('#mediaTarget')?.value || '';
    const r = await api('presentation/status' + (src ? '?source_dir=' + encodeURIComponent(src) : ''));
    btn.hidden = !r.running;
    btn.dataset.url = r.open_url || '';
    return r;
  } catch (e) {
    btn.hidden = true;
    return null;
  }
}

// ---- проверка фонограмм

function tracksQuery() {
  const st = $('input[name=trSt]:checked').value;
  return { statuses: st === 'approved' ? ['approved'] : S.meta.statuses.map(s => s.status).filter(notRejected), tolerance: +$('#trTol').value || 0 };
}

async function runTracks() {
  if (!S.meta) return;
  S.tr = await api('tracks/report', tracksQuery());
  renderTracks();
}

const trSort = { col: null, dir: 1 };
const TR_COLS = [
  ['seq', '№'], ['time', 'Время'], ['code', 'Номер'], ['title', 'Название'], ['nom', 'Номинация'],
  [null, 'Треки'], ['dur', 'Длит.'], ['declared', 'В анкете'], ['limit', 'Лимит'], ['problems', 'Замечания'],
];

function playTrack(rel, label) {
  const box = $('#trPlayerBox'), audio = $('#trAudio');
  $('#trPlayerLabel').textContent = label;
  audio.src = '/api/tracks/file?rel=' + encodeURIComponent(rel);
  box.hidden = false;
  audio.play().catch(() => {});
}

function renderTracks() {
  const TR = S.tr;
  let rows = TR.rows.filter(r => !$('#trOnlyBad').checked || r.problems.length);
  if (trSort.col) {
    const get = {
      seq: r => r.seq, time: r => r.time, code: r => r.code, title: r => r.title, nom: r => r.nom,
      dur: r => r.dur, declared: r => r.declared, limit: r => r.limit,
      problems: r => r.problems.length,
    }[trSort.col];
    if (get) rows = sortRows(rows, get, trSort.dir);
  }
  const bad = TR.rows.filter(r => r.problems.length);
  const kpi = (v, l) => `<div class="kpi"><div class="v">${v}</div><div class="l">${esc(l)}</div></div>`;
  $('#trKpis').innerHTML = kpi(TR.rows.length, 'номеров') + kpi(fmtSec(TR.total_sec), 'общая длительность треков') + kpi(bad.length, 'с замечаниями');
  $('#trTarget').textContent = TR.target;
  $('#trInfo').innerHTML = !TR.reader ? '<span class="err">Не установлена библиотека для чтения длительности (mutagen). Закройте программу и запустите её снова — она доустановится сама.</span>'
    : !TR.downloaded ? 'Файлы ещё не скачаны — нажмите «Скачать недостающие» (скачаются только фонограммы и видео).' : '';
  const remind = bad.filter(r => r.problems.some(p => ['none', 'limit', 'declared', 'unreadable', 'no_audio', 'bitrate'].includes(p.code)));
  $('#trRemind').hidden = !remind.length;
  $('#trRemind').innerHTML = `${ic('mail')} Напомнить участникам (${remind.length})`;
  $('#trRemind').onclick = () => hooks.bcFromIds('Проверка фонограмм', remind.map(r => r.id), 'track');
  $('#trTable').innerHTML = '<thead><tr>' + TR_COLS.map(([k, l]) =>
    k ? `<th class="sortable${trSort.col === k ? (trSort.dir > 0 ? ' sort-asc' : ' sort-desc') : ''}" data-sort="${k}">${esc(l)}</th>` : `<th>${esc(l)}</th>`
  ).join('') + '</tr></thead><tbody>' +
    rows.map(r => `<tr data-id="${r.id}" tabindex="0" class="${r.problems.length ? 'warn' : ''}"><td>${esc(r.seq)}</td><td>${esc(r.time)}</td>
      <td class="nowrap">${esc(r.code)}</td><td>${esc(r.title)}</td><td>${esc(r.nom)}</td>
      <td>${r.tracks.map(t => `<div class="trk ${t.key === r.main ? 'main' : ''}" title="${esc(t.field)}${t.rel ? ': ' + esc(t.rel) : ''}">${t.kind === 'audio' && t.rel ? `<button type="button" class="play-btn" data-play="${esc(t.rel)}" data-label="${esc([r.seq, r.code, r.title].filter(Boolean).join(' · '))}" title="Прослушать трек">▶</button>` : ''}${TR_KIND[t.kind]} ${esc(t.rel ? t.rel.split('/').pop() : t.field)}
        ${t.dur ? `<span class="muted">${fmtSec(t.dur)}</span>` : ''} ${TR_STATE[t.state] ? `<span class="tag updated">${TR_STATE[t.state]}</span>` : ''}${t.tech ? `<span class="trk-tech">${esc(t.tech)}</span>` : ''}</div>`).join('') || '<span class="muted">—</span>'}</td>
      <td class="nowrap"><b>${fmtSec(r.dur)}</b></td><td class="nowrap">${fmtSec(r.declared)}</td><td class="nowrap">${fmtSec(r.limit)}</td>
      <td>${r.problems.map(p => esc(p.text)).join('<br>')}</td></tr>`).join('') + '</tbody>';
  $('#trTable').onclick = e => {
    const th = e.target.closest('thead th[data-sort]');
    if (th) {
      const k = th.dataset.sort;
      trSort.dir = trSort.col === k ? -trSort.dir : 1;
      trSort.col = k;
      renderTracks();
      return;
    }
    const pb = e.target.closest('[data-play]');
    if (pb) { e.stopPropagation(); playTrack(pb.dataset.play, pb.dataset.label); return; }
    const tr = e.target.closest('tbody tr');
    if (tr) hooks.openRequest(+tr.dataset.id, rows.map(r => r.id));
  };
}

export function initMedia() {
  hooks.renderMediaFields = renderMediaFields;
  hooks.renderTplCards = renderTplCards;
  hooks.refreshMediaSoon = refreshMediaSoon;
  hooks.pollJob = pollJob;

  $('#mediaFields').addEventListener('change', () => refreshMediaSoon());
  document.addEventListener('click', e => {
    const all = e.target.closest('[data-all],[data-none]');
    if (!all) return;
    e.preventDefault();
    const box = $('#' + (all.dataset.all || all.dataset.none));
    $$('input[type=checkbox]', box).forEach(i => (i.checked = !!all.dataset.all));
    box.dispatchEvent(new Event('change', { bubbles: true }));
  });
  $('#tplCards').addEventListener('click', e => {
    const b = e.target.closest('.tplcard'); if (!b) return;
    const id = b.dataset.id;
    const t = id[0] === 'b' ? BUILTIN[+id.slice(1)] : S.cfg.templates[+id.slice(1)];
    $('#tplFolder').value = t.folder; $('#tplName').value = t.file;
    tplChanged();
  });
  $('#tplSave').addEventListener('click', guard(async () => {
    const name = await askInput('Сохранить шаблон имён', 'Название шаблона', '', 'Например: Для звукорежиссёра');
    if (!name) return;
    const list = (S.cfg.templates || []).filter(t => t.name !== name);
    list.push({ name, folder: $('#tplFolder').value, file: $('#tplName').value });
    await api('templates', { templates: list }); S.cfg.templates = list; renderTplCards(); toast('Шаблон сохранён');
  }));
  $('#tplDelete').addEventListener('click', guard(async () => {
    const id = $('#tplDelete').dataset.id; if (!id) return;
    const list = S.cfg.templates.filter((_, i) => i !== +id.slice(1));
    await api('templates', { templates: list }); S.cfg.templates = list; renderTplCards();
  }));
  ['#tplFolder', '#tplName'].forEach(s => {
    $(s).addEventListener('focus', () => (lastTplInput = $(s)));
    $(s).addEventListener('input', tplChanged);
  });
  $('#phList').addEventListener('click', guard(async e => {
    const b = e.target.closest('button'); if (!b) return;
    const ph = await askPlaceholder(b.dataset.ph); if (!ph) return;
    insertAtCursor(lastTplInput || $('#tplName'), ph);
    tplChanged();
  }));
  $('#mediaList').addEventListener('click', e => {
    if (e.target.matches('summary input')) e.stopPropagation();
    const o = e.target.closest('[data-open]');
    if (o) { e.preventDefault(); hooks.openRequest(+o.dataset.open, [...new Set(mediaItems.map(i => i.request_id))]); }
  });
  $('#mediaList').addEventListener('change', e => {
    const cb = e.target;
    let keys = [];
    if (cb.dataset.key) keys = [cb.dataset.key];
    else if (cb.dataset.req) keys = mediaItems.filter(i => String(i.request_id) === cb.dataset.req).map(i => i.key);
    else if (cb.dataset.group) keys = mediaItems.filter(i => i.nom === cb.dataset.group).map(i => i.key);
    keys.forEach(k => (cb.checked ? mediaSel.add(k) : mediaSel.delete(k)));
    $$('#mediaList [data-key]').forEach(x => (x.checked = mediaSel.has(x.dataset.key)));
    syncMediaChecks();
  });
  $('#mediaSelect').addEventListener('change', () => {
    const v = $('#mediaSelect').value; $('#mediaSelect').value = '';
    const pick = { all: () => true, none: () => false, new: i => i.state === 'new' || i.state === 'updated',
      files: i => i.kind !== 'link', links: i => i.kind === 'link' }[v];
    if (!pick) return;
    mediaSel.clear(); mediaItems.filter(pick).forEach(i => mediaSel.add(i.key));
    $$('#mediaList [data-key]').forEach(x => (x.checked = mediaSel.has(x.dataset.key)));
    syncMediaChecks();
  });
  $('#mediaFind').addEventListener('click', guard(() => findMedia(false)));
  $('#mediaFoldAll').addEventListener('click', () => {
    const groups = $$('#mediaList details.mgroup');
    const open = !groups.every(d => d.open);
    groups.forEach(d => (d.open = open));
    $('#mediaFoldAll').textContent = open ? 'Свернуть все' : 'Развернуть все';
  });
  $('#mediaPick').addEventListener('click', guard(async () => {
    const r = await api('pick-folder', { path: $('#mediaTarget').value });
    if (r.inapp) r.path = await chooseDir($('#mediaTarget').value);
    if (r.path) { $('#mediaTarget').value = r.path; await api('config', { event: S.cfg.event, media_dir: r.path }); refreshMediaSoon(); checkPresentation(); }
  }));
  $('#mediaFailed').addEventListener('click', guard(() => download('media/failed')));
  $('#mediaOpen').addEventListener('click', guard(() => api('open-folder', { path: $('#mediaTarget').value })));
  $('#mediaOpenC2P').addEventListener('click', guard(async () => {
    const r = await checkPresentation();
    if (!r || !r.running || !r.open_url) throw new Error('C2 Presentation сейчас не запущен (127.0.0.1:8770)');
    window.open(r.open_url, '_blank', 'noopener');
  }));
  $('#mediaTarget').addEventListener('change', guard(async () => { await api('config', { event: S.cfg.event, media_dir: $('#mediaTarget').value }); refreshMediaSoon(); checkPresentation(); }));
  $('#mediaGo').addEventListener('click', guard(async () => {
    if (!mediaItems.length) await findMedia(false);
    if (!mediaSel.size) throw new Error('Ничего не выбрано');
    await api('media/download', Object.assign(mediaQuery(), { keys: [...mediaSel], target: $('#mediaTarget').value, force: $('#mediaForce').checked }));
    pollJob();
  }));
  $('#mediaStop').addEventListener('click', guard(() => api('media/cancel', {})));

  $('#mediaMode').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    $$('#mediaMode button').forEach(x => x.classList.toggle('on', x === b));
    $('#mediaFiles').hidden = b.dataset.v !== 'files';
    $('#tracksView').hidden = b.dataset.v !== 'tracks';
    if (b.dataset.v === 'tracks' && !S.tr) runTracks().catch(err => toast(err.message, true));
  });
  $('#trPlayerClose').addEventListener('click', () => {
    const a = $('#trAudio');
    a.pause(); a.removeAttribute('src'); a.load();
    $('#trPlayerBox').hidden = true;
  });
  $('#trRun').addEventListener('click', guard(runTracks));
  $('#trOnlyBad').addEventListener('change', () => S.tr && renderTracks());
  $$('input[name=trSt]').forEach(i => i.addEventListener('change', () => runTracks().catch(err => toast(err.message, true))));
  $('#trXlsx').addEventListener('click', guard(() => download('tracks/export', tracksQuery())));
  $('#trPlaylist').addEventListener('click', guard(async () => {
    const r = await api('tracks/playlist', tracksQuery());
    toast(`Плейлист сохранён (${r.n} треков): ${r.path}`);
    api('open-folder', { path: S.tr.target }).catch(() => {});
  }));
  $('#trDownload').addEventListener('click', guard(async () => {
    await api('tracks/download', Object.assign(tracksQuery(), { folder_tpl: $('#tplFolder').value, name_tpl: $('#tplName').value }));
    pollJob();
  }));
}
