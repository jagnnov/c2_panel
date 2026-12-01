/** Подключение, экран входа, синхронизация, настройки правил и журнал действий на сайте. */

import { $, $$, esc, ic, toast, api, guard, busy, debounce, ask, S, hooks } from './core.js';
import { FILTERS } from './filter.js';

export async function loadMeta() {
  try {
    S.meta = await api('meta');
  } catch (e) {
    S.meta = null;
    return;
  }
  FILTERS.forEach(f => f.render());
  hooks.renderMediaFields?.();
  hooks.renderFieldPicker?.();
  $('#evTitle').textContent = S.meta.title || '';
  hooks.loadChanges?.().catch(() => {});
}

function renderProfiles() {
  const box = $('#profileList');
  if (!box || !S.cfg) return;
  const list = S.cfg.profiles || [];
  if (list.length <= 1) {
    box.innerHTML = '';
    return;
  }
  box.innerHTML = list.map(p => `<div class="profile-row ${p.active ? 'active' : ''}">
    <div class="pr-info">
      <b>${esc(p.title || p.event)}</b> ${p.active ? '<span class="pill s-approved">текущее</span>' : ''}
      <div class="pr-sub">${esc(p.event)}.cosplay2.ru${p.synced_at ? ' · база от ' + esc(p.synced_at.slice(0, 16)) : ' · база не загружена'}</div>
    </div>
    ${p.active ? '' : `<button data-switch-ev="${esc(p.event)}">Переключить</button>
      <button class="ghost" data-del-ev="${esc(p.event)}" title="Удалить профиль и базу с компьютера">Удалить</button>`}
  </div>`).join('');
}

export async function loadConfig() {
  S.cfg = await api('config');
  $('#setEvent').textContent = (S.cfg.synced && S.cfg.synced.title) || S.cfg.event || '—';
  $('#setEventUrl').textContent = S.cfg.url;
  $('#keyHint').textContent = S.cfg.has_token ? '(сохранён: ' + S.cfg.api_key_masked + '; оставьте пустым, чтобы не менять)' : '';
  $('#cfgSecret').placeholder = S.cfg.has_token ? '•••••••• (сохранён)' : 'as_user_…';
  $('#dataDir').textContent = S.cfg.data_dir;
  $('#mediaTarget').value = S.cfg.media_dir;
  $('#dataState').textContent = S.cfg.synced ? `Данные загружены: ${S.cfg.synced.at}${S.cfg.synced.title ? ' · ' + S.cfg.synced.title : ''}` : 'Данные ещё не загружались.';
  renderProfiles();
  if (!S.syncing) syncInfo();
  hooks.renderTplCards?.();
}

function syncInfo() {
  $('#syncInfo').classList.remove('err');
  const off = !!S.prefs.offline;
  const auto = off ? ', оффлайн-режим' : (S.prefs.auto_sync_min ? `, автообновление каждые ${S.prefs.auto_sync_min} мин` : ', автообновление выключено');
  const tm = S.cfg && S.cfg.synced ? `данные от ${S.cfg.synced.at.slice(11, 16) || S.cfg.synced.at}` : '';
  $('#syncInfo').textContent = off ? (tm ? `оффлайн · ${tm}` : 'оффлайн') : tm;
  $('#syncInfo').title = S.cfg && S.cfg.synced ? 'Последнее обновление: ' + S.cfg.synced.at + auto : (off ? 'Оффлайн-режим' : '');
  $('#syncBtn').title = 'Загрузить свежие данные с сайта' + (S.cfg && S.cfg.synced ? ` (сейчас — от ${S.cfg.synced.at}${auto})` : '');
}

function showYoungAge() {
  $$('.youngAge').forEach(e => (e.textContent = S.prefs.young_age));
}

function routeInfo() {
  const sys = S.prefs.system_proxy ? `В системе включён прокси ${S.prefs.system_proxy} (обычно это VPN).` : 'Системный прокси не включён — программа ходит напрямую.';
  const now = S.prefs.working ? ` Последний удачный запрос: ${S.prefs.working === 'direct' ? 'напрямую' : 'через прокси'}.` : '';
  $('#routeInfo').textContent = sys + now;
}

function syncOfflineUi() {
  const on = !!S.prefs.offline;
  const pill = $('#setOffPill');
  if (pill) pill.hidden = !on;
  const row = $('#offlineRow');
  if (row) row.classList.toggle('is-on', on);
}

export async function loadPrefs() {
  S.prefs = await api('prefs');
  $('#prefAuto').value = String(S.prefs.auto_sync_min);
  $('#prefRoute').value = S.prefs.net_route || 'auto';
  $('#prefOffline').checked = !!S.prefs.offline;
  syncOfflineUi();
  routeInfo();
  $('#prefLimit').value = S.prefs.stage_limit;
  $('#prefAge').value = S.prefs.young_age;
  $('#prefHelpers').value = S.prefs.helper_words;
  $$('.stageLimit').forEach(e => (e.textContent = S.prefs.stage_limit));
  showYoungAge();
  if (!S.syncing) syncInfo();
}

async function savePrefs() {
  S.prefs = await api('prefs', {
    stage_limit: +$('#prefLimit').value || 2,
    young_age: +$('#prefAge').value || 16,
    helper_words: $('#prefHelpers').value,
    auto_sync_min: +$('#prefAuto').value,
    net_route: $('#prefRoute').value,
    offline: $('#prefOffline').checked,
  });
  syncOfflineUi();
  routeInfo();
  $$('.stageLimit').forEach(e => (e.textContent = S.prefs.stage_limit));
  showYoungAge();
  hooks.loadBcTemplates?.().catch(() => {});
  syncInfo();
}

export async function startSync(quiet, onProgress, force = false) {
  if (S.syncing) return;
  S.syncing = true;
  const btn = $('#syncBtn');
  busy(btn, true, 'Обновляю…');
  try {
    let s = await api('sync', { force: !!force });
    while (s.running) {
      $('#syncInfo').textContent = s.message;
      if (onProgress) onProgress(s.message);
      await new Promise(r => setTimeout(r, 700));
      s = await api('sync');
    }
    S.syncVersion = s.version;
    if (s.error) throw new Error(s.error);
    if (!quiet) toast(`Данные обновлены: ${s.result.requests} заявок`);
  } catch (e) {
    if (onProgress) throw e;
    toast('Не удалось обновить данные: ' + e.message, true);
  } finally {
    S.syncing = false;
    busy(btn, false);
    await loadConfig();
    await loadMeta();
    await hooks.loadPlan?.();
    if (S.pmeta) hooks.loadPrintMeta?.();
    if (S.sc) hooks.scGet?.().catch(() => {});
    if (S.ci) hooks.loadCheckin?.(true);
  }
}

async function watchSync() {
  if (S.syncing || !S.cfg || !S.cfg.has_token) return;
  const s = await api('sync').catch(() => null);
  if (!s) return;
  if (s.running) { $('#syncInfo').textContent = 'обновляю данные…'; return; }
  if (S.syncVersion === null) { S.syncVersion = s.version; return; }
  if (s.version !== S.syncVersion) {
    S.syncVersion = s.version;
    await loadConfig(); await loadMeta(); await hooks.loadPlan?.();
    if (S.pmeta) hooks.loadPrintMeta?.();
    if (S.ci) hooks.loadCheckin?.(true);
    if (S.sc) hooks.scGet?.().catch(() => {});
    if ($('#tab-stats').classList.contains('active')) hooks.loadStats?.();
    toast('Данные обновлены с сайта');
  } else if (s.fails) {
    const at = s.next_auto ? new Date(s.next_auto * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }) : '';
    $('#syncInfo').textContent = `не удалось обновить (${s.fails} раз подряд)` + (at ? ` · повтор в ${at}` : '');
    $('#syncInfo').title = s.error + '\n\nПока сайт или VPN не отвечает, программа повторяет всё реже: через 2, 4, 8… до 60 минут. Кнопка «Обновить» — попробовать сейчас.';
    $('#syncInfo').classList.add('err');
  } else { $('#syncInfo').classList.remove('err'); syncInfo(); }
}

function cleanEventSub(raw) {
  let s = String(raw || '').trim().toLowerCase();
  if (!s) return '';
  s = s.replace(/^https?:\/\//, '').split('/')[0].split('?')[0].split('#')[0];
  if (s.endsWith('.cosplay2.ru')) s = s.slice(0, -'.cosplay2.ru'.length);
  return s.replace(/\.+$/, '');
}

export function showAuth(on, adding = false) {
  document.body.classList.toggle('authmode', on);
  $('#auth').hidden = !on;
  const cancelBtn = $('#authCancel');
  if (cancelBtn) cancelBtn.hidden = !adding;
  if (on) {
    $('#authStatus').innerHTML = '';
    if (adding) {
      $('#authEvent').value = '';
      $('#authKey').value = '';
      $('#authSecret').value = '';
      $('#authKey').placeholder = 'ak_user_event_…';
      $('#authSecret').placeholder = 'as_user_…';
      setTimeout(() => $('#authEvent').focus(), 50);
    } else {
      $('#authEvent').value = S.cfg.event || '';
      $('#authKey').placeholder = S.cfg.has_token ? 'сохранён — можно оставить пустым' : 'ak_user_event_…';
      $('#authSecret').placeholder = S.cfg.has_token ? 'сохранён — можно оставить пустым' : 'as_user_…';
      setTimeout(() => (S.cfg.event ? $('#authKey') : $('#authEvent')).focus(), 50);
    }
  }
}

// ---- склейки дублей и разведение тёзок

let ALIASES = null;

export async function loadAliases() {
  if (!S.cfg || !S.cfg.event) return;
  ALIASES = await api('aliases');
  renderAliases();
}

function renderAliases() {
  const box = $('#aliasesList');
  if (!box || !ALIASES) return;
  const rows = [];
  for (const [from, to] of Object.entries(ALIASES.merge || {})) {
    rows.push({ kind: 'merge', target: from, label: `Склеено: «${from}» → «${to}»` });
  }
  for (const [k, mp] of Object.entries(ALIASES.split || {})) {
    const groups = new Set(Object.values(mp || {})).size;
    rows.push({ kind: 'split', target: k, label: `Разведены тёзки: «${k}» (${groups} групп)` });
  }
  for (const p of (ALIASES.ignore || [])) {
    rows.push({ kind: 'ignore', target: p.join('||'), pair: p, label: `Разные люди (скрыто): «${p[0]}» и «${p[1]}»` });
  }
  for (const k of (ALIASES.ignore_split || [])) {
    rows.push({ kind: 'ignore_split', target: k, label: `Один человек (скрыто): «${k}»` });
  }
  const cnt = $('#setAliasCnt');
  if (cnt) { cnt.hidden = !rows.length; cnt.textContent = rows.length; }
  box.innerHTML = rows.length
    ? rows.map((r, i) => `<div class="alias-row"><span class="grow">${esc(r.label)}</span><button class="ghost" data-al-reset="${i}">Отменить</button></div>`).join('')
    : '<p class="muted">Правил склейки пока нет. Они появляются после нажатия «Склеить» или «Развести тёзок» во вкладке «Проверки → Возможные двойники».</p>';
  box.onclick = guard(async e => {
    const b = e.target.closest('[data-al-reset]');
    if (!b) return;
    const r = rows[+b.dataset.alReset];
    if (!r) return;
    ALIASES = await api('aliases/reset', { kind: r.kind, target: r.target, pair: r.pair || [] });
    renderAliases();
    if (S.ci) hooks.loadCheckin?.(true);
    toast('Правило отменено');
  });
}

// ---- журнал действий на сайте

let JR = [];
const JR_ACTION = { status: 'Статус', number: 'Номер карточки', cards: 'Карточка', comment: 'Комментарий', broadcast: 'Рассылка',
  schedule: 'Расписание', rollback: 'Откат расписания', undo: 'Отмена' };

export async function loadJournal() {
  if (!S.cfg || !S.cfg.event) return;
  JR = (await api('journal')).rows;
  renderJournal();
}

function renderJournal() {
  const q = $('#jrQ').value.trim().toLowerCase(), kind = $('#jrKind').value;
  const rows = JR.filter(r => (!kind || r.action === kind || (kind === 'schedule' && r.action === 'rollback') || (kind === 'cards' && r.action === 'number'))
    && (!q || `${r.label} ${r.text}`.toLowerCase().includes(q)));
  $('#jrTable').innerHTML = rows.length ? '<thead><tr><th>Когда</th><th>Действие</th><th>Заявка</th><th>Что</th><th></th></tr></thead><tbody>' +
    rows.slice(0, 300).map(r => `<tr><td class="nowrap muted">${esc(`${r.at.slice(8, 10)}.${r.at.slice(5, 7)} ${r.at.slice(11, 16)}`)}</td><td class="nowrap">${esc(JR_ACTION[r.action] || r.action)}</td>
      <td>${r.request_id ? `<a href="#" data-open="${r.request_id}">${esc(r.label || '№' + r.request_id)}</a>` : ''}</td>
      <td class="${r.undone ? 'undone' : ''}">${esc(r.text)}${r.undone ? ' <span class="muted">(отменено)</span>' : ''}</td>
      <td class="acts">${r.undo && r.undo.kind && !r.undone ? `<button data-undo="${r.id}">Отменить</button>` : ''}</td></tr>`).join('') + '</tbody>'
    : '<tr><td class="muted">Пока ничего не менялось — или журнал начал вестись после обновления программы.</td></tr>';
}

export function initSettings() {
  hooks.loadMeta = loadMeta;
  hooks.loadConfig = loadConfig;
  hooks.loadPrefs = loadPrefs;
  hooks.startSync = startSync;
  hooks.loadJournal = loadJournal;
  hooks.loadAliases = loadAliases;

  setInterval(() => watchSync().catch(() => {}), 20000);

  const showSetPanel = name => {
    const valid = ['event', 'sync', 'rules', 'aliases', 'journal'];
    if (!valid.includes(name)) name = 'event';
    $$('#setNav button').forEach(b => b.classList.toggle('on', b.dataset.set === name));
    valid.forEach(k => { const p = $('#set-' + k); if (p) p.hidden = k !== name; });
    try { localStorage.setItem('c2setSub', name); } catch (e) { /* без хранилища */ }
    if (name === 'journal') loadJournal().catch(() => {});
    if (name === 'aliases') loadAliases().catch(() => {});
  };
  let initSub = 'event';
  try { initSub = localStorage.getItem('c2setSub') || 'event'; } catch (e) { /* без хранилища */ }
  showSetPanel(initSub);
  $('#setNav').addEventListener('click', e => {
    const b = e.target.closest('button[data-set]');
    if (b) showSetPanel(b.dataset.set);
  });

  $('#prefSave').addEventListener('click', guard(async () => {
    await savePrefs();
    FILTERS.forEach(f => f.updateIfVisible());
    toast('Правила сохранены');
  }));
  const themeBtn = $('#themeToggle');
  if (themeBtn) {
    const mq = window.matchMedia?.('(prefers-color-scheme: dark)');
    const isDarkNow = () => {
      const cur = document.documentElement.dataset.theme;
      if (cur === 'dark') return true;
      if (cur === 'light') return false;
      return !!(mq && mq.matches);
    };
    const syncThemeBtn = () => {
      const dark = isDarkNow();
      themeBtn.innerHTML = ic(dark ? 'sun' : 'moon');
      const label = dark ? 'Включить светлую тему' : 'Включить тёмную тему';
      themeBtn.title = label;
      themeBtn.setAttribute('aria-label', label);
      themeBtn.setAttribute('aria-pressed', String(dark));
    };
    syncThemeBtn();
    themeBtn.addEventListener('click', () => {
      const next = isDarkNow() ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem('c2theme', next); } catch (e) { /* без хранилища */ }
      syncThemeBtn();
      toast(next === 'dark' ? 'Тёмная тема' : 'Светлая тема');
    });
    mq?.addEventListener?.('change', syncThemeBtn);
  }
  $('#prefOffline').addEventListener('change', guard(async () => {
    await savePrefs();
    toast(S.prefs.offline ? 'Оффлайн-режим включён — автообновление и фоновые запросы отключены' : 'Оффлайн-режим выключен');
  }));
  $('#prefRoute').addEventListener('change', guard(async () => { await savePrefs(); toast('Подключение: ' + $('#prefRoute').selectedOptions[0].textContent); }));
  $('#prefAuto').addEventListener('change', guard(async () => { await savePrefs(); toast(S.prefs.auto_sync_min ? `Автообновление: каждые ${S.prefs.auto_sync_min} мин` : 'Автообновление выключено'); }));
  $('#addEventBtn').addEventListener('click', () => showAuth(true, true));
  $('#authCancel').addEventListener('click', () => showAuth(false));
  $('#profileList').addEventListener('click', guard(async e => {
    const sw = e.target.closest('[data-switch-ev]');
    if (sw) {
      const ev = sw.dataset.switchEv;
      await api('profiles/switch', { event: ev });
      location.reload();
      return;
    }
    const del = e.target.closest('[data-del-ev]');
    if (del) {
      const ev = del.dataset.delEv;
      if (!await ask('Удалить мероприятие с компьютера?', `<p>Профиль «${esc(ev)}», его ключ API, локальная база, заметки, склейки и расписание будут удалены с этого компьютера.</p><p class="muted">Скачанные медиафайлы останутся.</p>`, 'Удалить', true)) return;
      await api('profiles/delete', { event: ev });
      await loadConfig();
      toast('Мероприятие удалено: ' + ev);
    }
  }));
  $('#cfgSave').addEventListener('click', guard(async () => {
    const btn = $('#cfgSave');
    busy(btn, true, 'Проверяю…');
    $('#cfgStatus').textContent = '';
    try {
      await api('config', { event: S.cfg.event, api_key: $('#cfgKey').value, api_secret: $('#cfgSecret').value });
      $('#cfgKey').value = ''; $('#cfgSecret').value = '';
      await loadConfig();
      const t = await api('test', {});
      $('#cfgStatus').innerHTML = `<span class="ok">Подключено: ${esc(t.title || S.cfg.event)}. Загружаю данные…</span>`;
      await startSync(false, undefined, true);
      $('#cfgStatus').innerHTML = `<span class="ok">Подключено: ${esc(t.title || S.cfg.event)}. Данные загружены.</span>`;
    } catch (e) {
      $('#cfgStatus').innerHTML = `<span class="err">${esc(e.message)}</span>`;
    } finally { busy(btn, false); }
  }));
  $('#syncBtn').addEventListener('click', guard(async () => {
    if (S.prefs.offline) {
      if (!await ask('Оффлайн-режим включён', '<p>В настройках активен оффлайн-режим (день фестиваля). Выполнить разовое обновление базы с сайта сейчас?</p>', 'Обновить сейчас')) return;
      await startSync(false, undefined, true);
      return;
    }
    await startSync();
  }));
  $('#authGo').addEventListener('click', async () => {
    const btn = $('#authGo'), st = $('#authStatus');
    const say = (msg, cls) => (st.innerHTML = `<span class="${cls || 'muted'}">${esc(msg)}</span>`);
    busy(btn, true, 'Подключаюсь…');
    try {
      const sub = cleanEventSub($('#authEvent').value);
      if (!sub) throw new Error('Укажите адрес мероприятия');
      $('#authEvent').value = sub;
      await api('config', { event: sub, api_key: $('#authKey').value, api_secret: $('#authSecret').value });
      await loadConfig();
      if (!S.cfg.has_token) throw new Error('Укажите API Key и API Secret');
      const t = await api('test', {});
      say(`Подключено: ${t.title || S.cfg.event}. Загружаю заявки…`, 'ok');
      await startSync(true, msg => say(msg), true);
      $('#authKey').value = ''; $('#authSecret').value = '';
      await loadPrefs(); await loadMeta(); await hooks.loadPlan?.();
      showAuth(false);
      hooks.showTab('requests');
      hooks.watchJobs?.();
      toast('Добро пожаловать: ' + (t.title || S.cfg.event));
    } catch (e) {
      say(e.message, 'err');
    } finally { busy(btn, false); }
  });
  $('#authEvent').addEventListener('paste', e => {
    const text = (e.clipboardData || window.clipboardData)?.getData('text') || '';
    if (/[/:.]/.test(text)) {
      e.preventDefault();
      $('#authEvent').value = cleanEventSub(text);
    }
  });
  $('#authEvent').addEventListener('blur', () => {
    const cleaned = cleanEventSub($('#authEvent').value);
    if (cleaned !== $('#authEvent').value) $('#authEvent').value = cleaned;
  });
  ['#authEvent', '#authKey', '#authSecret'].forEach(sel => $(sel).addEventListener('keydown', e => { if (e.key === 'Enter') $('#authGo').click(); }));
  $('#switchEvent').addEventListener('click', () => $('#logoutBtn').click());
  $('#logoutBtn').addEventListener('click', guard(async () => {
    if (!await ask('Удалить мероприятие с компьютера?', `<p>«${esc((S.cfg.synced && S.cfg.synced.title) || S.cfg.event)}»: ключ будет забыт, локальная база заявок, заметки, склейки и расписание удалятся с этого компьютера.</p><p class="muted">Скачанные медиафайлы и журнал рассылок останутся. Другие сохранённые мероприятия не пострадают.</p>`, 'Удалить с компьютера', true)) return;
    toast('Удаляю…');
    await api('logout', {});
    try { localStorage.removeItem('c2tab'); } catch (e) { /* без хранилища */ }
    location.reload();
  }));
  $('#jrQ').addEventListener('input', debounce(renderJournal, 200));
  $('#jrKind').addEventListener('change', renderJournal);
  $('#jrTable').addEventListener('click', guard(async e => {
    const o = e.target.closest('[data-open]');
    if (o) { e.preventDefault(); hooks.openRequest(+o.dataset.open); return; }
    const b = e.target.closest('[data-undo]'); if (!b) return;
    const r = JR.find(x => x.id === b.dataset.undo);
    const what = r.undo.kind === 'status' ? `вернуть заявке «${r.label}» прежний статус`
      : r.undo.kind === 'number' ? `убрать у заявки «${r.label}» присвоенный номер карточки`
      : r.undo.kind === 'cards' ? `вернуть у заявки «${r.label}» прежние значения полей карточки (или очистить, если было пусто; изменённые вручную поля не тронутся)`
      : 'вернуть на сайт расписание, каким оно было до этой выгрузки (текущее сохранится копией)';
    if (!await ask('Отменить действие?', `<p>Программа сделает на сайте обратное действие: ${esc(what)}.</p><p class="muted">${esc(r.text)}</p>`, 'Отменить на сайте')) return;
    busy(b, true, '…');
    try { JR = (await api('journal/undo', { id: r.id })).rows; } finally { busy(b, false); }
    renderJournal(); toast('Отменено на сайте');
    await loadMeta(); await hooks.loadPlan?.();
  }));
}
