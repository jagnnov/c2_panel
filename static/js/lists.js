/** Вкладка «Списки»: участники, помощники, все люди и заявки с выбранными полями анкеты. */

import { $, $$, esc, toast, api, download, guard, renderTable, S, hooks } from './core.js';
import { listF } from './filter.js';

let listKind = 'participants';
const FIELD_PRESETS = [
  { name: 'Реквизит и пожелания', words: ['реквизит', 'оборудован', 'пожелан', 'свет'] },
  { name: 'Для звукорежиссёра', words: ['начало', 'трек', 'фонограм', 'продолжительн', 'длительн', 'микрофон'] },
  { name: 'Для ведущего', words: ['фэндом', 'фандом', 'персонаж', 'описание', 'транскрип', 'ник'] },
  { name: 'Контакты', words: ['телефон', 'mail', 'почта', 'вконтакте', 'telegram', 'телеграм'] },
];
const chosenFields = new Set();

export function renderFieldPicker() {
  if (!S.meta) return;
  $('#fieldPresets').innerHTML = '<option value="">Добавить набор полей…</option>' + FIELD_PRESETS.map((p, i) => `<option value="${i}">${esc(p.name)}</option>`).join('') + '<option value="clear">— очистить выбор</option>';
  const q = $('#fieldSearch').value.trim().toLowerCase();
  const titles = [...new Set(S.meta.fields.map(f => f.title))].filter(t => !q || t.toLowerCase().includes(q));
  $('#fieldList').innerHTML = titles.map(t => `<label class="check"><input type="checkbox" value="${esc(t)}" ${chosenFields.has(t) ? 'checked' : ''}><span>${esc(t)}</span></label>`).join('');
}

function listQuery(format) {
  return Object.assign(listF.get(), {
    kind: listKind, fields: [...chosenFields], dedupe: $('#optDedupe').checked, only_overloaded: $('#optOver').checked, format,
    group_by: $('#listGroup').checked && !(listKind !== 'requests' && $('#optDedupe').checked) ? 'Номинация' : null,
  });
}

export function initLists() {
  hooks.renderFieldPicker = renderFieldPicker;

  $('#listKind').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    listKind = b.dataset.v;
    $$('#listKind button').forEach(x => x.classList.toggle('on', x === b));
    $('#peopleOpts').hidden = listKind === 'requests';
    $('#reqOpts').hidden = listKind !== 'requests';
  });
  $('#fieldPresets').addEventListener('change', () => {
    const v = $('#fieldPresets').value; $('#fieldPresets').value = '';
    if (v === 'clear') chosenFields.clear();
    else if (v !== '') {
      const words = FIELD_PRESETS[+v].words;
      S.meta.fields.forEach(f => { if (words.some(w => f.title.toLowerCase().includes(w))) chosenFields.add(f.title); });
    }
    renderFieldPicker();
    toast(`Выбрано полей: ${chosenFields.size}`);
  });
  $('#fieldSearch').addEventListener('input', renderFieldPicker);
  $('#fieldList').addEventListener('change', e => {
    if (e.target.checked) chosenFields.add(e.target.value); else chosenFields.delete(e.target.value);
  });
  const listSort = { col: null, dir: 1 };
  $('#listPreview').addEventListener('click', guard(async () => {
    const r = await api('list/preview', listQuery());
    const warn = r.rows.filter(x => x._warn).length;
    $('#listInfo').innerHTML = `Строк: ${r.total}` + (r.total > r.rows.length ? ` (показаны первые ${r.rows.length})` : '') +
      (warn ? ` · <span class="warn-key">жёлтым</span> — выступают больше ${S.prefs.stage_limit} раз (${warn})` : '');
    listSort.col = null; listSort.dir = 1;
    renderTable($('#listTable'), r.columns, r.rows, row => {
      const list = r.rows.map(x => x._request_id).filter(Boolean);
      if (row._reqs && row._reqs.length > 1) hooks.chooseRequest(row, list);
      else if (row._request_id) hooks.openRequest(row._request_id, list);
    }, listSort);
  }));
  $('#listXlsx').addEventListener('click', guard(() => download('list/export', listQuery('xlsx'))));
  $('#listCsv').addEventListener('click', guard(() => download('list/export', listQuery('csv'))));
}
