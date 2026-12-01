/** Точка входа фронтенда C2Panel: навигация по вкладкам и запуск приложения. */

import { $, $$, esc, S, hooks, initA11y, initLightbox } from './core.js';
import { FILTERS } from './filter.js';
import { initCheckin, loadCheckin, ciReqRefresh } from './checkin.js';
import { initRequests, openRequest, pollBulkStatus } from './requests.js';
import { initLists } from './lists.js';
import { initProgram, loadPlan } from './program.js';
import { initPrint, loadPrintMeta, previewSoon } from './print.js';
import { initMedia, loadPlaceholders, pollJob, checkPresentation } from './media.js';
import { initBroadcast, loadBcTemplates, pollBc } from './broadcast.js';
import { initStats, loadStats, pollNumbers } from './stats.js';
import { initSettings, loadConfig, loadPrefs, loadMeta, loadJournal, loadAliases, startSync, showAuth } from './settings.js';

export function showTab(name) {
  $$('#tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  $$('.tab').forEach(t => t.classList.toggle('active', t.id === 'tab-' + name));
  FILTERS.forEach(f => { if (f.dirty && f.tab && f.tab.id === 'tab-' + name) f.update(); });
  if (name === 'stats') loadStats();
  if (name === 'checkin') loadCheckin();
  if (name === 'requests') ciReqRefresh();
  if (name === 'media') checkPresentation();
  if (name === 'connect') {
    loadJournal().catch(e => ($('#jrTable').innerHTML = `<tr><td class="err">${esc(e.message)}</td></tr>`));
    loadAliases().catch(() => {});
  }
  if (name === 'print') { if (!S.pmeta) loadPrintMeta(); else previewSoon(); }
  try { localStorage.setItem('c2tab', name); } catch (e) { /* без хранилища */ }
  syncTopHeight();
}

function syncTopHeight() {
  const top = $('.top');
  if (top) document.documentElement.style.setProperty('--top-h', top.offsetHeight + 'px');
}

function watchJobs() {
  pollJob(true).catch(() => {});
  pollBc(true).catch(() => {});
  pollNumbers(true).catch(() => {});
  pollBulkStatus(true).catch(() => {});
}

// Инициализация модулей
initA11y();
initLightbox();
hooks.showTab = showTab;
hooks.watchJobs = watchJobs;
window.showTab = showTab;

window.addEventListener('resize', syncTopHeight);
syncTopHeight();

// Горячая клавиша «/» — фокус в поиск текущей вкладки
document.addEventListener('keydown', e => {
  if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.target.matches('input, textarea, select') || $('dialog[open]') || !$('#drawer').hidden || !$('#lightbox').hidden) return;
  const active = $('.tab.active');
  const inp = active && ($('#ciQ', active) || (!$('#progDbView')?.hidden && active.id === 'tab-program' ? $('#scTreeQ') : null)
    || (!$('#stCards')?.hidden && active.id === 'tab-stats' ? $('#numQ') : null) || $('.rf-q', active)
    || (!$('#set-journal')?.hidden ? $('#jrQ', active) : null));
  if (inp) { e.preventDefault(); inp.focus(); inp.select(); }
});

$$('#tabs button').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));

initCheckin();
initRequests();
initLists();
initProgram();
initPrint();
initMedia();
initBroadcast();
initStats();
initSettings();

// Глубокие ссылки вида #req=123 (например, из C2 Presentation)
function handleHash() {
  const m = (location.hash || '').match(/^#req=(\d+)$/);
  if (!m || !S.meta) return false;
  if (!$('#tab-requests').classList.contains('active')) showTab('requests');
  openRequest(+m[1]);
  return true;
}
window.addEventListener('hashchange', handleHash);

// Старт приложения
(async () => {
  await loadConfig();
  await loadPrefs();
  await loadPlaceholders();
  loadBcTemplates().catch(() => {});
  if (!S.cfg.has_token || !S.cfg.synced) {
    showAuth(true);
    return;
  }
  await loadMeta();
  await loadPlan();
  let tab = null;
  try { tab = localStorage.getItem('c2tab'); } catch (e) { /* без хранилища */ }
  if (!handleHash()) showTab(tab || 'requests');
  watchJobs();
  if (!S.prefs.offline) startSync(true);
})();
