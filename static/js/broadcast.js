/** Вкладка «Рассылка»: шаблоны, превью, уведомление о времени выступления и отправка комментариев. */

import { $, esc, toast, api, guard, debounce, ask, askInput, nReq, statusPill, S, hooks } from './core.js';
import { bcF } from './filter.js';
import { insertAtCursor, askPlaceholder } from './media.js';

let bcRows = [];
const bcSel = new Set();
let bcIds = null;

export async function loadBcTemplates() {
  S.bcTpl = await api('broadcast/templates');
  renderBcTpls();
}

function bcTplList() {
  return S.bcTpl.builtin.map((t, i) => Object.assign({ id: 'b' + i }, t)).concat(S.bcTpl.own.map((t, i) => Object.assign({ id: 'u' + i, mine: true }, t)));
}

function renderBcTpls() {
  const cur = $('#bcText').value.trim();
  const all = bcTplList();
  const match = all.find(t => t.text.trim() === cur);
  $('#bcTplSel').innerHTML = `<option value="">${match ? '' : cur ? 'свой текст' : 'выберите…'}</option>` +
    `<optgroup label="Готовые">${all.filter(t => !t.mine).map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join('')}</optgroup>` +
    (all.some(t => t.mine) ? `<optgroup label="Мои">${all.filter(t => t.mine).map(t => `<option value="${t.id}">★ ${esc(t.name)}</option>`).join('')}</optgroup>` : '');
  $('#bcTplSel').value = match ? match.id : '';
  const sel = match && match.mine ? match : null;
  $('#bcTplDelete').hidden = !sel;
  $('#bcTplDelete').dataset.id = sel ? sel.id : '';
}

function bcSetText(text) {
  $('#bcText').value = text;
  $('#bcText').dispatchEvent(new Event('input'));
}

export function bcFromIds(title, ids, key, extra) {
  bcIds = Object.assign({ title, ids }, extra || {});
  bcRows = []; bcSel.clear(); $('#bcTable').innerHTML = '';
  $('#bcCount').textContent = 'Получатели'; $('#bcSend').disabled = true;
  const t = S.bcTpl.builtin.find(x => x.key === key);
  if (t) bcSetText(t.text);
  renderBcIds();
  hooks.showTab('broadcast');
  $('#bcPreview').click();
}

async function bcTimeFlow() {
  const html = `<div class="sc-form"><label>Сообщить ещё раз, если время сдвинулось хотя бы на, минут<input id="fShift" type="number" min="1" value="10"></label></div>
    <p class="hint">Получат время те, кому его ещё не сообщали, и те, у кого с прошлой такой рассылки время сдвинулось на указанное число минут или сменился сквозной номер. Время берётся из программы (вкладка «Расписание с сайта»). Перед отправкой вы увидите список и текст.</p>`;
  if (!await ask('Сообщить время выступления', html, 'Подобрать получателей')) return;
  const r = await api('broadcast/time_recipients?shift=' + (+$('#fShift').value || 10));
  if (!r.rows.length) { toast(`Всем ${r.total_in_plan} номерам программы актуальное время уже сообщено`); return; }
  bcFromIds(`Время выступления: ${r.new} ещё не сообщали, ${r.rows.length - r.new} сдвинулось`, r.rows.map(x => x.id), 'time',
    { kind: 'time', why: Object.fromEntries(r.rows.map(x => [x.id, x.why])) });
}

function renderBcIds() {
  $('#bcIdsBar').hidden = !bcIds;
  $('#bcSummary').hidden = !!bcIds;
  $('#bcFilter').classList.toggle('locked', !!bcIds);
  if (bcIds) $('#bcIdsBar').innerHTML = `<span class="ftag">Получатели</span> <b>${nReq(bcIds.ids.length)}</b> из «${esc(bcIds.title)}» — фильтр слева не действует. <a href="#" id="bcIdsOff">Вернуться к фильтру</a>`;
}

function bcQuery(text) {
  return bcIds ? { ids: bcIds.ids, text } : Object.assign(bcF.get(), { text });
}

function bcInvalidate() {
  if (!bcRows.length) return;
  bcRows = []; bcSel.clear();
  $('#bcTable').innerHTML = '';
  $('#bcCount').textContent = 'Фильтр изменился — нажмите «Показать получателей»';
  $('#bcSend').disabled = true;
}

const bcLiveSoon = debounce(() => bcLive().catch(e => ($('#bcLive').textContent = e.message)), 400);

async function bcLive() {
  const text = $('#bcText').value.trim();
  if (!text) { $('#bcLive').textContent = 'Напишите текст — здесь появится комментарий так, как его получит участник.'; $('#bcLiveCount').textContent = ''; return; }
  const r = await api('broadcast/preview', bcQuery(text));
  $('#bcLiveCount').textContent = r.total ? `· пример для ${Math.min(2, r.total)} из ${r.total} получателей` : '';
  $('#bcLive').innerHTML = r.rows.slice(0, 2).map(x => `<div class="bubble"><div class="bubble-h">${esc(x.seq ? x.seq + ' · ' : '')}${esc(x.code)} · ${esc(x.title)}</div>${esc(x.text).replace(/\n/g, '<br>')}</div>`).join('')
    || 'Под фильтр не попала ни одна заявка.';
}

function renderBc() {
  $('#bcTable').innerHTML = '<thead><tr><th></th><th>Номер</th><th>Название</th><th>Номинация</th><th>Статус</th><th title="Когда этой заявке последний раз уходила рассылка">Писали</th><th>Текст, который уйдёт</th></tr></thead><tbody>' +
    bcRows.map(r => `<tr><td><input type="checkbox" data-id="${r.id}" ${bcSel.has(r.id) ? 'checked' : ''}></td>
      <td class="nowrap"><a href="#" data-open="${r.id}">${esc(r.code || '№' + r.number)}</a></td><td>${esc(r.title)}</td><td>${esc(r.nom)}</td>
      <td>${statusPill(r.status, r.status_label)}</td><td class="nowrap muted">${esc(r.sent || '')}${bcIds && bcIds.why && bcIds.why[r.id] ? `<br><span class="warnline">${esc(bcIds.why[r.id])}</span>` : ''}</td><td class="pre">${esc(r.text)}</td></tr>`).join('') + '</tbody>';
  bcCount();
}

function bcCount() {
  $('#bcCount').textContent = `Получатели: отмечено ${bcSel.size} из ${bcRows.length}`;
  $('#bcSend').disabled = !bcSel.size;
  $('#bcSend').textContent = bcSel.size ? `Отправить: ${nReq(bcSel.size)}` : 'Отправить';
}

export async function pollBc(quiet) {
  const s = await api('broadcast/job');
  if (!s) return;
  $('#bcProgress').hidden = false;
  $('#bcStop').hidden = s.finished;
  $('#bcSend').disabled = !s.finished;
  $('#bcBar').style.width = (s.total ? 100 * s.done / s.total : 0) + '%';
  $('#bcStat').textContent = `${s.done} / ${s.total} · отправлено ${s.sent}` + (s.errors.length ? ` · ошибок ${s.errors.length}` : '') +
    (s.finished ? (s.cancelled ? ' — остановлено' : ' — готово') + ` · журнал: ${s.log}` : s.current ? ' · ' + s.current : '');
  $('#bcErrors').textContent = s.errors.join('\n');
  if (!s.finished) setTimeout(pollBc, 800);
  else if (s.done && !quiet) toast(s.cancelled ? 'Рассылка остановлена' : `Рассылка завершена: ${s.sent} из ${s.total}`, !!s.errors.length);
}

export function initBroadcast() {
  hooks.loadBcTemplates = loadBcTemplates;
  hooks.bcFromIds = bcFromIds;
  hooks.pollBc = pollBc;
  hooks.onBcFilterChange = () => { if (bcIds) return; bcInvalidate(); bcLiveSoon(); };

  $('#bcTplSel').addEventListener('change', () => {
    const t = bcTplList().find(x => x.id === $('#bcTplSel').value);
    if (t) bcSetText(t.text);
  });
  $('#bcText').addEventListener('input', debounce(renderBcTpls, 300));
  $('#bcText').addEventListener('input', bcLiveSoon);
  $('#bcText').addEventListener('input', () => { if (bcRows.length) { $('#bcSend').disabled = true; $('#bcCount').textContent = 'Текст изменился — нажмите «Показать получателей»'; } });
  $('#bcTime').addEventListener('click', guard(bcTimeFlow));
  $('#bcTplSave').addEventListener('click', guard(async () => {
    const text = $('#bcText').value.trim();
    if (!text) throw new Error('Сначала напишите текст');
    const name = await askInput('Сохранить шаблон рассылки', 'Название шаблона', '', 'Например: Приглашение на репетицию');
    if (!name) return;
    const own = S.bcTpl.own.filter(t => t.name !== name).concat([{ name, text }]);
    S.bcTpl = await api('broadcast/templates', { templates: own });
    renderBcTpls(); toast('Шаблон сохранён');
  }));
  $('#bcTplDelete').addEventListener('click', guard(async () => {
    const id = $('#bcTplDelete').dataset.id; if (!id) return;
    S.bcTpl = await api('broadcast/templates', { templates: S.bcTpl.own.filter((_, i) => i !== +id.slice(1)) });
    renderBcTpls();
  }));
  $('#bcIdsBar').addEventListener('click', e => {
    if (e.target.id !== 'bcIdsOff') return;
    e.preventDefault();
    bcIds = null; renderBcIds(); bcInvalidate(); bcLiveSoon();
  });
  $('#bcPh').addEventListener('click', guard(async e => {
    const b = e.target.closest('button'); if (!b) return;
    const ph = await askPlaceholder(b.dataset.ph); if (ph) { insertAtCursor($('#bcText'), ph); bcLiveSoon(); }
  }));
  $('#bcPreview').addEventListener('click', guard(async () => {
    const text = $('#bcText').value.trim();
    if (!text) throw new Error('Напишите текст комментария');
    const r = await api('broadcast/preview', bcQuery(text));
    bcRows = r.rows; bcSel.clear(); bcRows.forEach(x => bcSel.add(x.id));
    renderBc();
  }));
  $('#bcTable').addEventListener('change', e => { const id = +e.target.dataset.id; if (e.target.checked) bcSel.add(id); else bcSel.delete(id); bcCount(); });
  $('#bcTable').addEventListener('click', e => { const o = e.target.closest('[data-open]'); if (o) { e.preventDefault(); hooks.openRequest(+o.dataset.open, bcRows.map(r => r.id)); } });
  $('#bcAll').addEventListener('click', e => { e.preventDefault(); bcRows.forEach(r => bcSel.add(r.id)); renderBc(); });
  $('#bcNone').addEventListener('click', e => { e.preventDefault(); bcSel.clear(); renderBc(); });
  $('#bcSend').addEventListener('click', guard(async () => {
    const ids = bcRows.filter(r => bcSel.has(r.id)).map(r => r.id);
    const how = [$('#bcEmail').checked && 'e-mail', $('#bcSms').checked && 'SMS'].filter(Boolean).join(' и ') || 'без уведомления';
    const summary = bcIds ? `Получатели из «${bcIds.title}»` : $('#bcSummary').textContent.replace(/^Фильтр\s*/, '');
    if (!await ask('Отправить рассылку?', `<p><b>${nReq(ids.length)}</b> получат комментарий (${esc(how)}).</p><p class="muted">${esc(summary)}</p>` +
      `<div class="ask-warn">Отменить отправку будет нельзя: сайт не даёт удалять комментарии.</div>`, `Отправить: ${nReq(ids.length)}`, true)) return;
    await api('broadcast/send', { ids, text: $('#bcText').value.trim(), email: $('#bcEmail').checked, sms: $('#bcSms').checked, kind: (bcIds && bcIds.kind) || '' });
    pollBc();
  }));
  $('#bcStop').addEventListener('click', guard(() => api('broadcast/cancel', {})));
}
