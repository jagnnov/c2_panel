/** Вкладка «Заявки» (сортировка, массовые действия) и карточка заявки (лайтбокс, аудиоплеер, комментарии). */

import { $, $$, esc, ic, toast, api, download, guard, busy, ask, safeUrl, sortRows, openLightbox, nReq, STATUS_NAMES, statusPill, minorTip, minorMark, formTitle, S, hooks } from './core.js';
import { reqF } from './filter.js';
import { ciReqLoad, ciReqRefresh, ciShare, ciTime, attState, attendPill, renderCheckin } from './checkin.js';

let reqAtt = 'all', reqShown = [];
const reqSort = { col: null, dir: 1 };
const reqSel = new Set();
const ATT_NAMES = { here: 'Присутствует', part: 'Частично', away: 'Отсутствует' };
const AUDIO_RE = /\.(mp3|wav|ogg|oga|m4a|flac|aac|opus|aif|aiff)$/i;

function syncReqBulkBar() {
  const shownIds = new Set(reqShown.map(r => r.id));
  for (const id of [...reqSel]) if (!shownIds.has(id)) reqSel.delete(id);
  const n = reqSel.size;
  $('#reqBulkBar').hidden = !n;
  if (n) $('#reqBulkCount').textContent = `Выбрано: ${nReq(n)}`;
  const allCb = $('#reqSelAll');
  if (allCb) {
    allCb.checked = reqShown.length > 0 && n === reqShown.length;
    allCb.indeterminate = n > 0 && n < reqShown.length;
  }
}

export function renderRequests(rows) {
  ciReqLoad();
  const att = S.cireq && S.cireq.any ? S.cireq.reqs : null;
  $('#reqAtt').hidden = !att;
  S.reqRows = rows;
  if (!rows) return;
  let view = att && reqAtt !== 'all' ? rows.filter(r => attState(att[r.id]) === reqAtt) : rows;
  if (reqSort.col) {
    const get = {
      seq: r => r.seq, code: r => r.code || ('№' + r.number),
      title: r => r.title || r.form_title || '', nom: r => r.nom,
      status: r => r.status_label, user: r => r.user, update_time: r => r.update_time || '',
    }[reqSort.col];
    if (get) view = sortRows(view, get, reqSort.dir);
  }
  reqShown = view;
  const t = $('#reqTable');
  const hasSeq = view.some(r => r.seq);
  const th = (k, label, title = '') => `<th class="sortable${reqSort.col === k ? (reqSort.dir > 0 ? ' sort-asc' : ' sort-desc') : ''}" data-sort="${k}"${title ? ` title="${esc(title)}"` : ''}>${esc(label)}</th>`;
  t.innerHTML = '<thead><tr><th class="chk"><input type="checkbox" id="reqSelAll" aria-label="Выбрать все показанные заявки"></th>' +
    (hasSeq ? th('seq', '№', 'Сквозной номер по расписанию') : '') +
    th('code', 'Номер') + th('title', 'Название') + th('nom', 'Номинация') + th('status', 'Статус') +
    (att ? '<th title="Отметки на входе (вкладка «Отметки»). На сайт не попадают">Пришли</th>' : '') +
    th('user', 'Аккаунт') + th('update_time', 'Изменена') + '</tr></thead><tbody>' +
    view.map((r, i) => `<tr data-i="${i}" tabindex="0"><td class="chk"><input type="checkbox" data-sel="${r.id}" ${reqSel.has(r.id) ? 'checked' : ''} aria-label="Выбрать заявку"></td>` +
      `${hasSeq ? `<td class="nowrap seq">${esc(r.seq || '—')}</td>` : ''}<td class="nowrap">${esc(r.code || '№' + r.number)}</td><td>${minorMark(r.minor)}${r.title ? esc(r.title) : r.form_title ? formTitle(r.form_title) : '—'}${r.note ? `<span class="note-mark" title="${esc('Заметка: ' + r.note)}">✎ ${esc(r.note)}</span>` : ''}</td>
      <td>${esc(r.nom)}</td><td>${statusPill(r.status, r.status_label)}</td>${att ? `<td class="nowrap">${attendPill(att[r.id], true) || '<span class="muted">—</span>'}</td>` : ''}<td>${esc(r.user)}</td>
      <td class="nowrap muted">${esc((r.update_time || '').slice(0, 16))}</td></tr>`).join('') + '</tbody>' +
    (att && reqAtt !== 'all' ? `<caption class="muted">${ATT_NAMES[reqAtt]}: ${view.length} из ${S.reqRows.length}</caption>` : '');
  syncReqBulkBar();
  t.onclick = e => {
    if (e.target.matches('input[type=checkbox]') || e.target.closest('td.chk, th.chk')) return;
    const h = e.target.closest('thead th[data-sort]');
    if (h) {
      const k = h.dataset.sort;
      reqSort.dir = reqSort.col === k ? -reqSort.dir : 1;
      reqSort.col = k;
      renderRequests(S.reqRows);
      return;
    }
    const tr = e.target.closest('tbody tr');
    if (tr) openRequest(reqShown[+tr.dataset.i].id, reqShown.map(r => r.id));
  };
}

export async function pollBulkStatus(quiet) {
  const s = await api('requests/bulk_status/job');
  if (!s) return;
  $('#reqBulkProg').hidden = false;
  $('#reqBulkStop').hidden = s.finished;
  $('#reqBulkStatusBtn').disabled = !s.finished;
  $('#reqBulkBarFill').style.width = (s.total ? 100 * s.done / s.total : 0) + '%';
  $('#reqBulkStat').textContent = `Смена статуса → «${s.status_label}»: ${s.done} / ${s.total} · изменено ${s.changed}` +
    (s.skipped ? ` · уже было ${s.skipped}` : '') +
    (s.errors.length ? ` · ошибок ${s.errors.length}` : '') +
    (s.finished ? (s.cancelled ? ' — остановлено' : ' — готово') : s.current ? ' · ' + s.current : '');
  $('#reqBulkErrors').textContent = s.errors.join('\n');
  if (!s.finished) setTimeout(pollBulkStatus, 700);
  else if (!quiet && s.done) {
    toast(s.cancelled ? 'Смена статусов остановлена' : `Статус обновлён: ${s.changed} из ${s.total}`, !!s.errors.length);
    await hooks.loadMeta?.();
  }
}

let drawerList = [];
let drawerId = null;
let drawerBack = [];
let drawerImages = [];

export async function openRequest(id, list, keepBack) {
  if (!keepBack) drawerBack = [];
  if (list) drawerList = list;
  drawerId = id;
  $('#drawer').hidden = false;
  document.body.classList.add('noscroll');
  $('#dBody').innerHTML = `<p class="loading" role="status"><span class="spin" aria-hidden="true"></span> Загружаю заявку…</p>`;
  const i = drawerList.indexOf(id);
  $('#dPrev').disabled = i <= 0;
  $('#dNext').disabled = i < 0 || i >= drawerList.length - 1;
  try {
    const d = await api('request/' + id);
    if (drawerId !== id) return;
    renderDrawer(d);
  } catch (e) {
    $('#dBody').innerHTML = `<p class="err">${esc(e.message)}</p>`;
  }
}

export function chooseRequest(row) {
  const name = [row['Фамилия'], row['Имя']].filter(Boolean).join(' ') || row['ФИО'] || row['Ник'] || 'Участник';
  const d = $('#askDlg');
  $('#askTitle').textContent = `${name}: какую заявку открыть?`;
  $('#askBody').innerHTML = `<div class="pick-list">${row._reqs.map(x => `<button class="pick" data-pick="${x.id}">
      <b>${esc(x.code)}</b> <span>${esc(x.title || 'без названия')}</span> <span class="muted">· ${esc(x.nom)}</span> ${statusPill(x.status, x.status_label)}</button>`).join('')}</div>`;
  $('#askYes').hidden = true;
  const done = id => {
    d.onclose = null; d.close(); $('#askYes').hidden = false;
    if (id) openRequest(id, row._reqs.map(x => x.id));
  };
  $('#askBody').onclick = e => { const b = e.target.closest('[data-pick]'); if (b) done(+b.dataset.pick); };
  $('#askNo').onclick = () => done(null);
  d.onclose = () => { $('#askYes').hidden = false; $('#askBody').onclick = null; };
  d.showModal();
  $('#askBody [data-pick]').focus();
}

function personName(s) {
  const f = Object.fromEntries(s.fields.map(x => [x.title, x.value]));
  return [f['Фамилия'], f['Имя']].filter(Boolean).join(' ') || f['ФИО'] || f['Ник'] || s.title;
}

export function closeDrawer() {
  $('#drawer').hidden = true;
  document.body.classList.remove('noscroll');
  drawerId = null;
  drawerBack = [];
  if (/^#req=\d+$/.test(location.hash || '')) {
    try { history.replaceState(null, '', location.pathname + location.search); } catch (e) { /* без history */ }
  }
}

function stageLinks(refs, current) {
  return refs.map(x => x.id === current
    ? `<span class="perf cur" title="Эта заявка">${esc(x.code)}</span>`
    : `<a href="#" class="perf" data-perf="${x.id}" title="${esc([x.title, x.nom, x.status_label].filter(Boolean).join(' · '))}">${esc(x.code)}</a>`).join(' ');
}

function step(d) {
  const i = drawerList.indexOf(drawerId);
  const n = drawerList[i + d];
  if (n) openRequest(n);
}

function fileUrl(id, idx, dl) {
  return `/api/request/${id}/file/${idx}?v=2` + (dl === 'preview' ? '&preview=1' : dl ? '&download=1' : '');
}

function photoSettled(img) {
  const ph = img.closest('.ph');
  if (ph) ph.classList.remove('is-loading');
  photoCount(img);
}

function photoCount(img) {
  const body = img.closest('#dBody');
  const bar = body && body.querySelector('.ph-progress');
  if (!bar) return;
  const all = body.querySelectorAll('.gallery .ph').length;
  const left = body.querySelectorAll('.gallery .ph.is-loading').length;
  const failed = body.querySelectorAll('.gallery .img-failed').length;
  bar.querySelector('.ph-text').textContent = `Фото загружаются с сайта: ${all - left} из ${all}`;
  bar.querySelector('.bar > span').style.width = Math.round(100 * (all - left) / all) + '%';
  bar.hidden = !left;
  if (!left && failed) {
    bar.hidden = false;
    bar.classList.add('done');
    bar.querySelector('.ph-text').textContent = `Не загрузилось фото: ${failed} из ${all} — нажмите на плитку, чтобы повторить`;
  }
}

function renderComments(d) {
  if (d.offline) return '<p class="muted">Оффлайн-режим: комментарии с сайта не запрашиваются. <button type="button" class="ghost" id="dLoadComments">Загрузить с сайта</button></p>';
  if (!d.comments && !d.comments_error) return '<p class="loading" role="status"><span class="spin" aria-hidden="true"></span> Загружаю комментарии с сайта…</p>';
  if (d.comments_error) return `<p class="err">Комментарии не загрузились: ${esc(d.comments_error)}</p>`;
  if (!d.comments.length) return '<p class="muted">Комментариев нет.</p>';
  return d.comments.map(c => `<div class="comment"><div class="c-h"><b>${esc(c.user_title || c.user_id)}</b> <span class="muted">${esc(c.creationtime || '')}</span></div>
    <div class="c-t">${esc(c.content || c.comment || '')}</div></div>`).join('');
}

function renderDrawer(d) {
  const back = drawerBack.length ? `<a href="#" class="d-back" data-back>${ic('undo')} Назад к предыдущей заявке</a>` : '';
  $('#dSite').href = d.page;
  const images = [], others = [];
  d.sections.forEach(s => s.fields.forEach(f => {
    if (f.file_index === undefined) return;
    (f.is_image && !f.link ? images : others).push(f);
  }));
  drawerImages = images.map(f => ({ url: fileUrl(d.id, f.file_index), title: f.title }));
  const warnPeople = d.sections.filter(s => s.person && s.person.warn);
  const minors = d.sections.filter(s => s.person && s.person.minor);
  let html = back + `
    <div class="d-title">
      <div class="d-code">${d.seq ? `<b class="seq-badge" title="Сквозной номер по расписанию">${esc(d.seq)}</b> ${d.plan_time ? esc(d.plan_time) + ' · ' : ''}` : ''}${esc(d.code || '№' + d.number)} · ${esc(d.nom)}${d.scene ? ' · сцена' : ''}</div>
      <h2>${d.voting_title ? esc(d.voting_title) : d.form_title ? formTitle(d.form_title) : 'Без названия'}</h2>
      <div class="row tight">${statusPill(d.status, d.status_label)}${d.withdrawn ? '<span class="pill s-disapproved">снят в программе</span>' : ''}
        <span class="muted">аккаунт: ${esc(d.user_title || '—')} · заявка №${esc(d.number)} · изменена ${esc(d.update_time || '—')}</span></div>
      <div class="row tight status-row">
        <select id="dStatus">${Object.entries(STATUS_NAMES).map(([k, v]) => `<option value="${k}" ${k === d.status ? 'selected' : ''}>${v}</option>`).join('')}</select>
        <button id="dStatusBtn">Сменить статус на сайте</button>
      </div>
    </div>
    <div class="d-note">
      <div class="row tight"><b>Заметка организатора</b> <span class="muted">— локально, участник не видит</span></div>
      <textarea id="dNote" rows="2" placeholder="Например: «нужен микрофон», «ждём согласие родителей»…">${esc(d.note || '')}</textarea>
      <div class="row tight"><button type="button" id="dNoteSave">Сохранить заметку</button><span id="dNoteState" class="muted"></span></div>
    </div>`;
  if (minors.length) {
    html += `<div class="d-minor"><span class="minor-mark">!</span> Младше ${S.prefs.young_age} лет: ` + minors.map(s => {
      const f = Object.fromEntries(s.fields.map(x => [x.title, x.value]));
      return `<b>${esc(f['ФИО'] || [f['Фамилия'], f['Имя']].filter(Boolean).join(' ') || s.title)}</b> — ${s.person.age} лет`;
    }).join('; ') + '. Нужны согласие родителей и сопровождающий.</div>';
  }
  const ppl = d.sections.filter(s => s.person);
  if (d.checkin_any && ppl.length) {
    const part = ppl.filter(s => !s.person.helper), help = ppl.filter(s => s.person.helper);
    const a = { part: part.length, part_came: part.filter(s => s.person.came).length, help: help.length,
      help_came: help.filter(s => s.person.came).length, missing: part.filter(s => !s.person.came).map(personName),
      missing_help: help.filter(s => !s.person.came).map(personName) };
    html += `<div class="d-att"><b>Отметки на входе:</b> ${attendPill(a)}` +
      (a.missing_help.length ? ` <span class="muted">нет помощника: ${esc(a.missing_help.join(', '))}</span>` : '') + '</div>';
  }
  if (d.empty_count) html += `<div class="d-empty">Не заполнено полей: <b>${d.empty_count}</b> — они подсвечены ниже.</div>`;
  if (warnPeople.length) {
    html += `<div class="d-warn">Выступают больше ${d.stage_limit} раз: ` + warnPeople.map(s => {
      const f = Object.fromEntries(s.fields.map(x => [x.title, x.value]));
      return `<b>${esc([f['Фамилия'], f['Имя']].filter(Boolean).join(' ') || f['Ник'] || s.title)}</b>: ${stageLinks(s.person.stage_refs, d.id)}`;
    }).join('; ') + '</div>';
  }
  if (images.length) {
    html += `<div class="ph-progress" role="status" aria-live="polite"><span class="spin" aria-hidden="true"></span>
      <span class="ph-text">Фото загружаются с сайта: 0 из ${images.length}</span><span class="bar"><span></span></span>
      <span class="ph-hint">Первое открытие заявки может занять до минуты: фото скачиваются с сайта, а он бывает перегружен. Дальше они открываются сразу.</span></div>`;
    html += '<div class="gallery">' + images.map((f, idx) => `<a href="${fileUrl(d.id, f.file_index)}" data-lb="${idx}" target="_blank" rel="noopener" title="${esc(f.title)}">
      <span class="ph is-loading"><img loading="lazy" src="${fileUrl(d.id, f.file_index, 'preview')}" alt="${esc(f.title)}">
      <span class="ph-wait"><span class="spin" aria-hidden="true"></span>Загружаю фото…</span></span><span>${esc(f.title)}</span></a>`).join('') + '</div>';
  }
  if (others.length) {
    html += '<div class="d-files">' + others.map(f => {
      if (f.link) {
        return safeUrl(f.safe_link)
          ? `<a href="${esc(safeUrl(f.safe_link))}" target="_blank" rel="noopener noreferrer">${ic('link')} ${esc(f.title)}</a>`
          : `<span title="Ссылка не http(s) — не открываем">${ic('alert', 'warn-ic')} ${esc(f.title)}: <code>${esc(f.link)}</code></span>`;
      }
      const isAudio = AUDIO_RE.test(f.value || '');
      const play = isAudio ? `<button type="button" class="play-btn" data-audio="${fileUrl(d.id, f.file_index)}" title="Прослушать аудио">▶ Прослушать</button>` : '';
      return `<div class="d-file-row">${play}<a href="${fileUrl(d.id, f.file_index, 1)}">⬇ ${esc(f.title)} <span class="muted">${esc(f.value)}</span></a></div>`;
    }).join('') + '</div>';
  }
  html += d.sections.map(s => {
    const fields = s.fields.filter(f => f.file_index === undefined);
    if (!fields.length) return '';
    let badge = '';
    if (s.person && !s.person.helper) {
      badge = `<span class="pill ${s.person.warn ? 's-warn' : 's-other'}">на сцене: ${s.person.stages.length}</span>` +
        (s.person.stage_refs.length > 1 ? ` <span class="perfs">${stageLinks(s.person.stage_refs, d.id)}</span>` : '');
    } else if (s.person) badge = '<span class="pill s-other">помощник</span>';
    if (s.person && d.checkin_any) {
      badge += s.person.came
        ? ` <span class="pill s-approved" title="Отметка на входе">пришли в ${esc(ciTime(s.person.came))}</span> <button class="link d-mark" data-key="${esc(s.person.key)}" data-on="0">снять</button>`
        : ` <span class="pill att-none">не пришли</span> <button class="link d-mark" data-key="${esc(s.person.key)}" data-on="1" data-name="${esc(personName(s))}">отметить</button>`;
    }
    if (s.person && s.person.minor) badge += ` <span class="minor-mark" title="${minorTip()}">!</span> <span class="muted">${s.person.age} лет</span>`;
    return `<div class="d-sec ${s.person && s.person.warn ? 'warn' : ''}"><div class="d-sec-h">${esc(s.title || 'Анкета')} ${badge}</div>
      <dl>${fields.map(f => String(f.value).trim()
        ? `<dt>${esc(f.title)}</dt><dd>${esc(f.value)}</dd>`
        : `<dt class="empty">${esc(f.title)}</dt><dd class="empty">не заполнено</dd>`).join('')}</dl></div>`;
  }).join('');
  if (S.prefs.offline) d.offline = true;
  html += `<div class="d-sec"><div class="d-sec-h">Комментарии</div><div id="dComments">${renderComments(d)}</div>
    <textarea id="dComment" rows="3" placeholder="Новый комментарий — его увидит участник (Ctrl/Cmd+Enter — отправить)"></textarea>
    <div class="row"><label class="check"><input type="checkbox" id="dEmail" checked> e-mail</label>
      <label class="check"><input type="checkbox" id="dSms"> SMS</label><span class="grow"></span>
      <button id="dSend" class="primary">Отправить комментарий</button></div></div>`;
  $('#dBody').innerHTML = html;
  $('#dBody').scrollTop = 0;
  const fetchComments = (force = false) => {
    d.offline = false;
    d.comments = null; d.comments_error = null;
    $('#dComments').innerHTML = renderComments(d);
    api(`request/${d.id}/comments${force ? '?force=1' : ''}`).then(c => {
      if (drawerId !== d.id) return;
      Object.assign(d, c);
      $('#dComments').innerHTML = renderComments(d);
      const lb = $('#dLoadComments');
      if (lb) lb.onclick = () => fetchComments(true);
    }).catch(e => { if (drawerId === d.id) $('#dComments').innerHTML = `<p class="err">${esc(e.message)}</p>`; });
  };
  if (d.offline) {
    const lb = $('#dLoadComments');
    if (lb) lb.onclick = () => fetchComments(true);
  } else {
    fetchComments(false);
  }
  const saveNote = guard(async () => {
    const btn = $('#dNoteSave');
    busy(btn, true, 'Сохраняю…');
    try {
      const r = await api(`request/${d.id}/note`, { text: $('#dNote').value });
      d.note = r.note;
      $('#dNoteState').textContent = r.note ? 'Сохранено' : 'Заметка очищена';
      if (S.reqRows) {
        const row = S.reqRows.find(x => x.id === d.id);
        if (row) { row.note = r.note; renderRequests(S.reqRows); }
      }
      toast(r.note ? 'Заметка сохранена' : 'Заметка удалена');
    } finally { busy(btn, false); }
  });
  $('#dNoteSave').addEventListener('click', saveNote);
  $('#dNote').addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); saveNote(); }
  });
  $$('.d-mark', $('#dBody')).forEach(b => b.addEventListener('click', guard(async () => {
    const on = b.dataset.on === '1';
    if (!on && !await ask('Снять отметку?', '<p>Отметка о приходе снимется. На сайт это не влияет.</p>', 'Снять отметку', true)) return;
    const r = await api('checkin/mark', { key: b.dataset.key, on, name: b.dataset.name || '' });
    if (S.ci) { S.ci.marks = r.marks; renderCheckin(); }
    ciShare(r.marks);
    ciReqRefresh();
    openRequest(d.id, null, true);
  })));
  $('#dStatusBtn').addEventListener('click', guard(async () => {
    const st = $('#dStatus').value;
    if (st === d.status) throw new Error('Статус и так «' + STATUS_NAMES[st] + '»');
    const btn = $('#dStatusBtn'); busy(btn, true, 'Меняю…');
    try {
      await api(`request/${d.id}/status`, { status: st });
      toast('Статус на сайте изменён: ' + STATUS_NAMES[st]);
      await hooks.loadMeta();
      openRequest(d.id);
    } finally { busy(btn, false); }
  }));
  const sendComment = guard(async () => {
    const text = $('#dComment').value.trim();
    if (!text) throw new Error('Пустой комментарий');
    const btn = $('#dSend'); busy(btn, true, 'Отправляю…');
    try {
      const r = await api(`request/${d.id}/comment`, { text, email: $('#dEmail').checked, sms: $('#dSms').checked });
      d.comments = r.comments; d.comments_error = null;
      $('#dComments').innerHTML = renderComments(d);
      $('#dComment').value = '';
      toast('Комментарий отправлен');
    } finally { busy(btn, false); }
  });
  $('#dSend').addEventListener('click', sendComment);
  $('#dComment').addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); sendComment(); }
  });
}

export function initRequests() {
  hooks.renderRequests = renderRequests;
  hooks.openRequest = openRequest;
  hooks.chooseRequest = chooseRequest;
  hooks.pollBulkStatus = pollBulkStatus;

  $('#reqBulkStatus').innerHTML = Object.entries(STATUS_NAMES).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('');
  $('#reqTable').addEventListener('change', e => {
    const cb = e.target;
    if (cb.id === 'reqSelAll') {
      reqShown.forEach(r => (cb.checked ? reqSel.add(r.id) : reqSel.delete(r.id)));
      $$('#reqTable [data-sel]').forEach(x => (x.checked = cb.checked));
      syncReqBulkBar();
    } else if (cb.dataset.sel) {
      const id = +cb.dataset.sel;
      if (cb.checked) reqSel.add(id); else reqSel.delete(id);
      syncReqBulkBar();
    }
  });
  $('#reqBulkClear').addEventListener('click', () => {
    reqSel.clear();
    $$('#reqTable [data-sel]').forEach(x => (x.checked = false));
    syncReqBulkBar();
  });
  $('#reqBulkBc').addEventListener('click', () => {
    const ids = reqShown.filter(r => reqSel.has(r.id)).map(r => r.id);
    if (!ids.length) return;
    hooks.bcFromIds('Выбранные заявки', ids, '');
  });
  $('#reqBulkXlsx').addEventListener('click', guard(() => {
    const rows = reqShown.filter(r => reqSel.has(r.id)).map(r => ({
      'Сквозной №': r.seq || '', 'Номер': r.code || '№' + r.number, 'Название': r.title || r.form_title || '',
      'Номинация': r.nom, 'Статус': r.status_label, 'Аккаунт': r.user, 'Изменена': (r.update_time || '').slice(0, 16),
    }));
    return download('rows/export', { rows, format: 'xlsx', filename: 'Выбранные заявки' });
  }));
  $('#reqBulkStatusBtn').addEventListener('click', guard(async () => {
    const ids = reqShown.filter(r => reqSel.has(r.id)).map(r => r.id);
    if (!ids.length) return;
    const st = $('#reqBulkStatus').value;
    if (!await ask('Сменить статус на сайте?', `<p>У <b>${nReq(ids.length)}</b> статус на сайте станет «<b>${esc(STATUS_NAMES[st])}</b>».</p><p class="muted">Заявки обрабатываются по одной с проверкой сохранения. Каждую смену можно отменить в «Настройки → Журнал действий».</p>`, `Сменить: ${nReq(ids.length)}`, st === 'disapproved')) return;
    await api('requests/bulk_status', { ids, status: st });
    pollBulkStatus();
  }));
  $('#reqBulkStop').addEventListener('click', guard(() => api('requests/bulk_status/cancel', {})));

  $('#reqXlsx').addEventListener('click', guard(() => {
    if (reqAtt !== 'all' && !$('#reqAtt').hidden) {
      const att = S.cireq.reqs;
      const rows = reqShown.map(r => {
        const a = att[r.id];
        return { 'Номер': r.code || '№' + r.number, 'Название': r.title, 'Номинация': r.nom, 'Статус': r.status_label,
          'Пришли': a && a.part ? `${a.part_came} из ${a.part}` : '', 'Нет': a ? a.missing.join(', ') : '',
          'Помощники': a && a.help ? `${a.help_came} из ${a.help}` : '', 'Нет помощников': a ? a.missing_help.join(', ') : '',
          'Аккаунт': r.user };
      });
      return download('rows/export', { rows, format: 'xlsx', filename: 'Заявки — ' + ATT_NAMES[reqAtt].toLowerCase() });
    }
    return download('list/export', Object.assign(reqF.get(), { kind: 'requests', format: 'xlsx' }));
  }));
  $('#reqAtt').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    reqAtt = b.dataset.v;
    $$('#reqAtt button').forEach(x => x.classList.toggle('on', x === b));
    renderRequests(S.reqRows);
  });
  $('#dBody').addEventListener('click', e => {
    const a = e.target.closest('[data-perf]');
    if (a) { e.preventDefault(); drawerBack.push(drawerId); openRequest(+a.dataset.perf, null, true); return; }
    const b = e.target.closest('[data-back]');
    if (b) { e.preventDefault(); openRequest(drawerBack.pop(), null, true); return; }
    const lb = e.target.closest('.gallery a[data-lb]');
    if (lb && !e.metaKey && !e.ctrlKey && !e.shiftKey && e.button === 0) {
      e.preventDefault();
      openLightbox(drawerImages, +lb.dataset.lb);
      return;
    }
    const au = e.target.closest('[data-audio]');
    if (au) {
      const row = au.closest('.d-file-row');
      let el = row.querySelector('audio');
      if (el) { el.remove(); au.textContent = '▶ Прослушать'; return; }
      el = document.createElement('audio');
      el.className = 'd-audio';
      el.controls = true;
      el.autoplay = true;
      el.src = au.dataset.audio;
      row.appendChild(el);
      au.textContent = '■ Скрыть';
    }
  });
  $('#drawer').addEventListener('click', e => { if (e.target.closest('[data-close]')) closeDrawer(); });
  $('#dPrev').addEventListener('click', () => step(-1));
  $('#dNext').addEventListener('click', () => step(1));
  document.addEventListener('keydown', e => {
    if ($('#drawer').hidden || !$('#lightbox').hidden || e.target.matches('input, textarea')) return;
    if (e.key === 'Escape') closeDrawer();
    if (e.key === 'ArrowLeft') step(-1);
    if (e.key === 'ArrowRight') step(1);
  });
  document.addEventListener('load', e => {
    if (e.target instanceof HTMLImageElement && e.target.closest('.gallery')) photoSettled(e.target);
  }, true);
  document.addEventListener('error', e => {
    const img = e.target;
    if (!(img instanceof HTMLImageElement) || !img.closest('.gallery') || img.dataset.failed) return;
    img.dataset.failed = '1';
    img.hidden = true;
    const box = document.createElement('button');
    box.type = 'button';
    box.className = 'img-failed';
    box.innerHTML = `${ic('alert', 'warn-ic')}<span>${S.prefs.offline ? 'Оффлайн-режим: фото не в локальном кэше' : 'Сайт не отдал фото — он перегружен. Нажмите, чтобы повторить'}</span>`;
    box.onclick = ev => {
      ev.preventDefault(); ev.stopPropagation();
      const ph = img.closest('.ph');
      box.remove(); img.hidden = false; delete img.dataset.failed;
      if (ph) ph.classList.add('is-loading');
      const bar = img.closest('#dBody') && img.closest('#dBody').querySelector('.ph-progress');
      if (bar) bar.classList.remove('done');
      img.src = img.src.replace(/&r=\d+$/, '') + '&r=' + Date.now();
      photoCount(img);
    };
    img.after(box);
    photoSettled(img);
  }, true);
}
