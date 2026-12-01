/** Вкладка «Печать»: шаблоны бланков, конструктор колонок, предпросмотр, HTML-печать и Excel. */

import { $, $$, esc, ic, toast, api, download, guard, debounce, ask, askInput, S, hooks } from './core.js';

let PT = null;
let PT_SRC = null;
let PDOC = null;
let printWarned = false;

const WIDTH_LABEL = { num: 'под номер 001', tick: 'клетка', short: 'узкая', mid: 'средняя', wide: 'широкая', blank: 'широкая пустая' };
const COLW = { tick: 4, short: 9, mid: 20, wide: 36, blank: 40 };
const FIXED_W = { num: '13mm' };

const srcTitle = src => src.startsWith('f:') ? src.slice(2) : ((S.pmeta.sources.find(s => s.id === src) || {}).title || src);

export async function loadPrintMeta() {
  S.pmeta = await api('print/meta').catch(() => null);
  if (!S.pmeta) return;
  $('#ptAdd').innerHTML = '<optgroup label="Готовые колонки">' + S.pmeta.sources.map(s => `<option value="${esc(s.id)}">${esc(s.title)}${s.desc ? ' — ' + esc(s.desc) : ''}</option>`).join('') +
    '</optgroup><optgroup label="Любое поле анкеты (сценические номинации)">' +
    S.pmeta.fields.map(f => `<option value="f:${esc(f.title)}">${esc(f.title)} (${f.n})</option>`).join('') + '</optgroup>';
  renderPtList();
  if (!PT) pickTemplate('builtin', S.pmeta.builtin[0].id);
}

function renderPtList() {
  const card = (t, kind) => `<button class="tplcard ${PT_SRC && PT_SRC.kind === kind && PT_SRC.id === t.id ? 'on' : ''}" data-kind="${kind}" data-id="${esc(t.id)}">
    <b>${kind === 'mine' ? ic('star', 'mine-ic') + ' ' : ''}${esc(t.name)}</b><code>${esc(t.columns.map(c => c.title || srcTitle(c.src)).join(' · '))}</code></button>`;
  $('#ptList').innerHTML = S.pmeta.builtin.map(t => card(t, 'builtin')).join('') + S.pmeta.templates.map(t => card(t, 'mine')).join('');
}

function pickTemplate(kind, id) {
  const src = (kind === 'builtin' ? S.pmeta.builtin : S.pmeta.templates).find(t => t.id === id);
  if (!src) return;
  PT = JSON.parse(JSON.stringify(src));
  PT_SRC = { kind, id };
  renderPtEditor(); renderPtList(); previewSoon();
}

function renderPtEditor() {
  $('#ptName').value = PT.name;
  $('#ptHeaders').value = PT.headers || 'all';
  $('#ptOrient').value = PT.orientation || 'portrait';
  $('#ptColor').checked = !!PT.color;
  $('#ptPage').checked = !!PT.page_per_nom;
  $('#ptTall').checked = PT.row_height === 'tall';
  $('#ptReview').checked = !!PT.only_review;
  $('#ptCols').innerHTML = PT.columns.map((c, i) => {
    const def = S.pmeta.sources.find(s => s.id === c.src);
    const w = c.width || (def ? def.width : 'wide');
    return `<div class="ptcol" data-i="${i}">
      <span class="ptsrc" title="${esc(def ? def.desc : 'поле анкеты')}">${esc(srcTitle(c.src))}</span>
      <input data-k="title" value="${esc(c.title || '')}" placeholder="заголовок: ${esc(srcTitle(c.src))}">
      <select data-k="width">${Object.entries(WIDTH_LABEL).map(([k, l]) => `<option value="${k}" ${k === w ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <button data-a="up" title="Выше" ${i === 0 ? 'disabled' : ''}>↑</button>
      <button data-a="down" title="Ниже" ${i === PT.columns.length - 1 ? 'disabled' : ''}>↓</button>
      <button data-a="del" title="Убрать колонку" class="ghost">${ic('x')}</button></div>`;
  }).join('');
  const mine = PT_SRC && PT_SRC.kind === 'mine';
  $('#ptUpdate').hidden = !mine;
  $('#ptDelete').hidden = !mine;
  $('#ptDirty').textContent = PT_SRC && PT_SRC.kind === 'builtin' ? 'Готовый шаблон: изменения можно сохранить как свой.' : '';
}

async function savePrintTemplates(list) {
  const r = await api('print/templates', { templates: list });
  S.pmeta.templates = r.templates;
}

function ptNomCount() {
  $('#ptNomCount').textContent = `${$$('#ptNoms input:checked').length} из ${S.plan.noms.length}`;
}

export function renderPrintFilters() {
  const ok = !!S.plan;
  $('#printNoPlan').hidden = ok;
  $('#printMain').hidden = !ok;
  if (!ok) return;
  const prevN = new Set($$('#ptNoms input:not(:checked)').map(i => i.value));
  const prevD = new Set($$('#ptDays input:not(:checked)').map(i => i.value));
  $('#ptDaysBox').hidden = S.plan.days.length < 2;
  $('#ptDays').innerHTML = S.plan.days.map(d => `<label class="check"><input type="checkbox" value="${esc(d)}" ${prevD.has(d) ? '' : 'checked'}><span>${esc(d)}</span></label>`).join('');
  $('#ptNoms').innerHTML = S.plan.noms.map(n => `<label class="check"><input type="checkbox" value="${n.topic_id || ''}" ${prevN.has(String(n.topic_id || '')) ? '' : 'checked'}>
    <span class="code">${esc(n.code)}</span><span>${esc(n.title)}</span><span class="n">${n.n}</span></label>`).join('');
  ptNomCount();
}

function printQuery(format) {
  const all = $$('#ptNoms input').length === $$('#ptNoms input:checked').length;
  const topics = all ? [] : $$('#ptNoms input:checked').map(i => +i.value).filter(Boolean);
  if (!all && !topics.length) throw new Error('Не выбрано ни одной номинации');
  const days = $$('#ptDays input:checked').map(i => i.value);
  return { template: Object.assign({}, PT, { name: $('#ptName').value || PT.name }), topics, days: days.length === S.plan.days.length ? [] : days, format };
}

const previewDebounced = debounce(() => buildPreview().catch(e => toast(e.message, true)), 300);
export function previewSoon() { previewDebounced(); }

async function buildPreview() {
  if (!S.plan || !PT) return;
  PDOC = await api('print/build', printQuery('json'));
  $('#ptCount').textContent = ` · ${PDOC.count} номеров`;
  $('#ptLegend').innerHTML = legendHtml(PDOC);
  $('#ptPreview').innerHTML = docTable(PDOC);
}

function legendHtml(doc) {
  if (!doc.legend.length) return '';
  return '<div class="clegend"><div class="clegend-h">Цвет ячейки с номером = номинация</div>' + doc.legend.map(l =>
    `<div class="cl"><span class="sw" style="background:#${l.color};color:#${l.ink}">${esc(l.code)}</span>${esc(l.title)} <span class="cn">(${l.n})</span></div>`).join('') + '</div>';
}

function docTable(doc) {
  const total = doc.columns.reduce((a, c) => a + (FIXED_W[c.width] ? 0 : (COLW[c.width] || 20)), 0) || 1;
  const ncol = doc.columns.length;
  let firstHeader = true;
  return `<table class="pdoc ${doc.row_height === 'tall' ? 'tall' : ''}"><colgroup>` +
    doc.columns.map(c => `<col style="width:${FIXED_W[c.width] || (100 * (COLW[c.width] || 20) / total).toFixed(1) + '%'}">`).join('') + '</colgroup>' +
    '<thead><tr>' + doc.columns.map(c => `<th>${esc(c.title)}</th>`).join('') + '</tr></thead><tbody>' +
    doc.rows.map(r => {
      if (r.type === 'item') {
        return `<tr class="it${r.missing ? ' missing' : ''}">` +
          r.cells.map((v, i) => `<td class="w-${doc.columns[i].width}"${r.color && i === r.color_col ? ` style="background:#${r.color};color:#${r.ink};font-weight:700"` : ''}>${esc(v).replace(/\n/g, '<br>').replace('📎', '<span class="clip">📎</span>')}</td>`).join('') + '</tr>';
      }
      const brk = doc.page_per_nom && r.type === 'header' && !firstHeader ? ' brk' : '';
      if (r.type === 'header') firstHeader = false;
      return `<tr class="ph ph-${r.type}${brk}"><td colspan="${ncol}"><span class="t">${esc(r.time)}</span> ${esc(r.text)}</td></tr>`;
    }).join('') + '</tbody></table>';
}

async function printGuard() {
  if (printWarned || !S.plan) return true;
  const warn = [];
  if (!S.plan.fixed) warn.push('Сквозные номера <b>не зафиксированы</b>: если потом переставить номера в конструкторе, напечатанные номера разойдутся с программой. Зафиксировать — во вкладке «Программа» → «Расписание с сайта».');
  const sc = S.sc || await api('schedule').catch(() => null);
  if (sc && sc.draft && sc.draft.dirty) warn.push('В конструкторе есть <b>невыгруженные правки</b>: печать идёт по расписанию с сайта, без них.');
  if (!warn.length) return true;
  const ok = await ask('Печатать сейчас?', warn.map(w => `<div class="ask-warn">${w}</div>`).join(''), 'Всё равно печатать');
  if (ok) printWarned = true;
  return ok;
}

export function initPrint() {
  hooks.loadPrintMeta = loadPrintMeta;
  hooks.renderPrintFilters = renderPrintFilters;
  hooks.previewSoon = previewSoon;

  $('#ptList').addEventListener('click', e => {
    const b = e.target.closest('.tplcard'); if (b) pickTemplate(b.dataset.kind, b.dataset.id);
  });
  $('#ptNew').addEventListener('click', () => {
    PT = { name: 'Новая выгрузка', orientation: 'portrait', headers: 'all', color: true, columns: [{ src: 'seq' }, { src: 'title' }] };
    PT_SRC = null; renderPtEditor(); renderPtList(); previewSoon();
    $('#ptBuilder').open = true;
  });
  $('#ptCols').addEventListener('click', e => {
    const b = e.target.closest('button[data-a]'); if (!b) return;
    const i = +b.closest('.ptcol').dataset.i;
    const c = PT.columns;
    if (b.dataset.a === 'up') [c[i - 1], c[i]] = [c[i], c[i - 1]];
    if (b.dataset.a === 'down') [c[i + 1], c[i]] = [c[i], c[i + 1]];
    if (b.dataset.a === 'del') c.splice(i, 1);
    renderPtEditor(); previewSoon();
  });
  $('#ptCols').addEventListener('input', e => {
    const k = e.target.dataset.k; if (!k) return;
    PT.columns[+e.target.closest('.ptcol').dataset.i][k] = e.target.value;
    previewSoon();
  });
  $('#ptAddBtn').addEventListener('click', () => { PT.columns.push({ src: $('#ptAdd').value }); renderPtEditor(); previewSoon(); });
  $('#ptName').addEventListener('input', () => { PT.name = $('#ptName').value; });
  [['#ptHeaders', 'headers', 'value'], ['#ptOrient', 'orientation', 'value'], ['#ptColor', 'color', 'checked'], ['#ptPage', 'page_per_nom', 'checked'],
    ['#ptReview', 'only_review', 'checked']].forEach(([sel, key, prop]) => $(sel).addEventListener('change', () => { PT[key] = $(sel)[prop]; previewSoon(); }));
  $('#ptTall').addEventListener('change', () => { PT.row_height = $('#ptTall').checked ? 'tall' : 'normal'; previewSoon(); });
  $('#ptSave').addEventListener('click', guard(async () => {
    const name = await askInput('Сохранить шаблон печати', 'Название шаблона', PT.name + (PT_SRC && PT_SRC.kind === 'builtin' ? ' (мой)' : ''));
    if (!name) return;
    const t = Object.assign({}, PT, { id: '', name });
    await savePrintTemplates(S.pmeta.templates.concat([t]));
    const saved = S.pmeta.templates[S.pmeta.templates.length - 1];
    pickTemplate('mine', saved.id);
    toast('Шаблон сохранён');
  }));
  $('#ptUpdate').addEventListener('click', guard(async () => {
    await savePrintTemplates(S.pmeta.templates.map(t => t.id === PT_SRC.id ? Object.assign({}, PT, { id: t.id }) : t));
    renderPtList(); toast('Изменения сохранены');
  }));
  $('#ptDelete').addEventListener('click', guard(async () => {
    if (!await ask('Удалить шаблон?', `<p>Свой шаблон печати «${esc(PT.name)}» удалится. Готовые шаблоны не затрагиваются.</p>`, 'Удалить шаблон', true)) return;
    await savePrintTemplates(S.pmeta.templates.filter(t => t.id !== PT_SRC.id));
    pickTemplate('builtin', S.pmeta.builtin[0].id);
  }));
  $('#ptNoms').addEventListener('change', () => { ptNomCount(); previewSoon(); });
  $('#ptDays').addEventListener('change', previewSoon);
  $('#tab-print .rf-quick').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    $$('#ptNoms input').forEach(i => (i.checked = b.dataset.p === 'all'));
    ptNomCount(); previewSoon();
  });
  $('#ptXlsx').addEventListener('click', guard(async () => { if (await printGuard()) await download('print/build', printQuery('xlsx')); }));
  $('#ptPrint').addEventListener('click', guard(async () => {
    if (!await printGuard()) return;
    await buildPreview();
    const doc = PDOC;
    const w = window.open('', '_blank');
    if (!w) throw new Error('Браузер заблокировал новое окно — разрешите всплывающие окна для этой страницы');
    const css = `
      @page { size: A4 ${doc.orientation}; margin: 10mm; }
      * { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
      body { font: 11pt/1.35 -apple-system, "Segoe UI", Roboto, Arial, sans-serif; color: #000; margin: 0; padding: 12px; }
      h1 { font-size: 15pt; margin: 0 0 2px; } .sub { color: #555; font-size: 9.5pt; margin-bottom: 8px; }
      .clegend { border: 1px solid #777; padding: 6px 8px; margin-bottom: 10px; columns: 2; column-gap: 16px; font-size: 9pt; page-break-inside: avoid; }
      .clegend-h { font-weight: 700; column-span: all; margin-bottom: 4px; }
      .cl { break-inside: avoid; margin: 2px 0; } .cn { color: #666; }
      .sw { display: inline-block; min-width: 46px; text-align: center; font-weight: 700; padding: 1px 4px; margin-right: 6px; border: 1px solid #333; }
      table { width: 100%; border-collapse: collapse; table-layout: fixed; }
      th, td { border: 1px solid #777; padding: 4px 6px; vertical-align: top; text-align: left; overflow-wrap: anywhere; }
      th { background: #e8eef7; font-size: 9.5pt; }
      thead { display: table-header-group; }
      tr { page-break-inside: avoid; break-inside: avoid; }
      td.w-short, td.w-tick, td.w-num { white-space: nowrap; }
      td.w-num, th:first-child { text-align: center; padding-left: 2px; padding-right: 2px; }
      table.tall tr.it td { height: 15mm; }
      tr.ph td { background: #f0f2f5; font-weight: 700; }
      tr.ph-day td, tr.ph-block td { background: #d0d7e2; font-size: 12pt; }
      tr.ph-break td { font-style: italic; font-weight: 400; }
      tr.ph .t { color: #555; font-weight: 400; margin-right: 6px; }
      tr.brk { page-break-before: always; break-before: page; }
      .clip { font-weight: 700; }
      @media screen { body { max-width: 1100px; margin: 0 auto; } .bar { margin-bottom: 10px; } }
      @media print { .bar { display: none; } }`;
    w.document.write(`<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>${esc(doc.title)}</title><style>${css}</style></head><body>
      <div class="bar"><button onclick="print()">Печать / сохранить в PDF</button></div>
      <h1>${esc(doc.title)}</h1><div class="sub">${esc(doc.event_title || '')} · ${doc.count} номеров · ${new Date().toLocaleString('ru-RU')}</div>
      ${legendHtml(doc)}
      ${docTable(doc)}</body></html>`);
    w.document.close();
    setTimeout(() => w.print(), 400);
  }));
}
