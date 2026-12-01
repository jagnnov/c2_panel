/** Единый компонент фильтра заявок (левая колонка на вкладках Заявки, Списки, Медиа, Рассылка). */

import { $, $$, esc, ic, api, debounce, S, hooks, STATUS_NAMES, STATUS_CLASS, statusPill, notRejected } from './core.js';

export const FILTERS = [];

export class RequestFilter {
  /** opts: {statuses: s => bool, topics: t => bool, summary: '#id', onChange: fn} */
  constructor(container, opts) {
    this.el = $(container);
    this.tab = this.el.closest('.tab');
    this.dirty = false;
    this.opts = opts;
    this.summaryEl = opts.summary ? $(opts.summary) : null;
    this.total = null;
    this.el.innerHTML = `
      <div class="rf-head"><h3>Фильтр заявок</h3><span class="rf-count"></span></div>
      <button class="rf-reset ghost" title="Вернуть фильтр к исходному">↺ Сбросить фильтр</button>
      <input class="rf-q" type="search" placeholder="Поиск: название, ник, фамилия, «CS 5», №">
      <div class="rf-label">Статус <a href="#" class="rf-sall">все</a></div>
      <div class="rf-status chips"></div>
      <div class="rf-label">Номинации <span class="rf-ncount muted"></span></div>
      <div class="rf-quick seg">
        <button data-q="all">Все</button><button data-q="scene">Сценические</button>
        <button data-q="offstage">Внесценические</button><button data-q="none">Сбросить</button>
      </div>
      <input class="rf-tq" type="search" placeholder="Найти номинацию…">
      <div class="rf-topics checklist"></div>`;
    this.changed = debounce(() => this.update(), 250);
    $('.rf-q', this.el).addEventListener('input', this.changed);
    $('.rf-reset', this.el).addEventListener('click', () => this.reset());
    $('.rf-tq', this.el).addEventListener('input', () => this.filterTopicList());
    $('.rf-sall', this.el).addEventListener('click', e => { e.preventDefault(); $$('.rf-status .chip', this.el).forEach(c => c.classList.add('on')); this.update(); });
    $('.rf-status', this.el).addEventListener('click', e => {
      const c = e.target.closest('.chip'); if (!c) return;
      c.classList.toggle('on'); this.update();
    });
    $('.rf-topics', this.el).addEventListener('change', () => this.update());
    $('.rf-quick', this.el).addEventListener('click', e => {
      const b = e.target.closest('button'); if (!b) return;
      const pick = { all: () => true, scene: t => +t.duration > 0, offstage: t => !(+t.duration > 0), none: () => false }[b.dataset.q];
      $$('.rf-topics input', this.el).forEach(i => (i.checked = pick(S.meta.topics.find(t => t.id === +i.value))));
      this.update();
    });
    FILTERS.push(this);
  }

  render() {
    if (!S.meta) return;
    const prevT = new Set($$('.rf-topics input:checked', this.el).map(i => +i.value));
    const prevS = new Set($$('.rf-status .chip.on', this.el).map(c => c.dataset.v));
    const had = this.rendered;
    $('.rf-status', this.el).innerHTML = S.meta.statuses.map(s =>
      `<button class="chip ${STATUS_CLASS[s.status] || 's-other'} ${(had ? prevS.has(s.status) : this.opts.statuses(s.status)) ? 'on' : ''}" data-v="${esc(s.status)}">
        <i></i>${esc(s.label)} <span class="n"></span></button>`).join('');
    $('.rf-topics', this.el).innerHTML = S.meta.topics.map(t => `
      <label class="check" data-title="${esc((t.code + ' ' + t.title).toLowerCase())}">
        <input type="checkbox" value="${t.id}" ${(had ? prevT.has(t.id) : this.opts.topics(t)) ? 'checked' : ''}>
        <span class="code">${esc(t.code)}</span><span>${esc(t.title)}${+t.duration > 0 ? ` <span class="scene" title="Сценическая номинация" aria-label="сценическая">${ic('mic')}</span>` : ''}</span>
        <span class="n"></span></label>`).join('');
    this.rendered = true;
    this.filterTopicList();
    this.updateIfVisible();
  }

  updateIfVisible() {
    if (this.tab && !this.tab.classList.contains('active')) { this.dirty = true; return; }
    this.update();
  }

  reset() {
    $('.rf-q', this.el).value = '';
    $('.rf-tq', this.el).value = '';
    $$('.rf-status .chip', this.el).forEach(c => c.classList.toggle('on', this.opts.statuses(c.dataset.v)));
    $$('.rf-topics input', this.el).forEach(i => (i.checked = this.opts.topics(S.meta.topics.find(t => t.id === +i.value))));
    this.filterTopicList();
    this.update();
  }

  filterTopicList() {
    const q = $('.rf-tq', this.el).value.trim().toLowerCase();
    $$('.rf-topics label', this.el).forEach(l => (l.hidden = q && !l.dataset.title.includes(q)));
  }

  value() {
    return {
      topics: $$('.rf-topics input:checked', this.el).map(i => +i.value),
      statuses: $$('.rf-status .chip.on', this.el).map(c => c.dataset.v),
      q: $('.rf-q', this.el).value.trim(),
    };
  }

  get() {
    const v = this.value();
    if (!v.topics.length) throw new Error('В фильтре не выбрано ни одной номинации');
    if (!v.statuses.length) throw new Error('В фильтре не выбрано ни одного статуса');
    return v;
  }

  async update() {
    if (!S.meta) return;
    this.dirty = false;
    const v = this.value();
    const sset = new Set(v.statuses);
    const tset = new Set(v.topics);
    $$('.rf-status .chip', this.el).forEach(c => {
      c.querySelector('.n').textContent = S.meta.topics.filter(t => tset.has(t.id)).reduce((a, t) => a + (t.counts[c.dataset.v] || 0), 0);
    });
    $$('.rf-topics label', this.el).forEach(l => {
      const t = S.meta.topics.find(x => x.id === +l.querySelector('input').value);
      l.querySelector('.n').textContent = Object.entries(t.counts).reduce((a, [s, n]) => a + (sset.has(s) ? n : 0), 0);
    });
    $('.rf-ncount', this.el).textContent = `выбрано ${v.topics.length} из ${S.meta.topics.length}`;

    let rows = null;
    if (v.topics.length && v.statuses.length) {
      const r = await api('requests/search', v).catch(() => null);
      this.total = r ? r.total : null;
      rows = r ? r.rows : null;
    } else {
      this.total = 0;
    }
    $('.rf-count', this.el).innerHTML = `<b>${this.total ?? '…'}</b> заявок`;
    if (this.summaryEl) this.summaryEl.innerHTML = this.summaryHtml(v);
    if (this.opts.onChange) this.opts.onChange(v, rows);
  }

  summaryHtml(v) {
    if (!v.statuses.length && !S.meta.statuses.some(s => this.opts.statuses(s.status))) {
      const want = Object.keys(STATUS_NAMES).filter(k => this.opts.statuses(k)).map(k => STATUS_NAMES[k]);
      return `<span class="muted">Заявок со статусом «${esc(want.join('», «'))}» пока нет. Чтобы выбрать другие заявки, отметьте статус слева.</span>`;
    }
    if (!v.topics.length || !v.statuses.length) return '<span class="err">Фильтр пуст: выберите хотя бы одну номинацию и статус слева.</span>';
    const sl = S.meta.statuses.filter(s => v.statuses.includes(s.status));
    const tl = S.meta.topics.filter(t => v.topics.includes(t.id));
    const scene = S.meta.topics.filter(t => +t.duration > 0);
    let noms;
    if (tl.length === S.meta.topics.length) noms = 'все номинации';
    else if (scene.length && tl.length === scene.length && tl.every(t => +t.duration > 0)) noms = 'все сценические номинации';
    else noms = tl.length > 4 ? `${tl.length} номинаций: ${tl.slice(0, 4).map(t => t.title).join(', ')}…` : tl.map(t => t.title).join(', ');
    return `<span class="ftag">Фильтр</span> <b>${this.total ?? '…'}</b> заявок · ` +
      (sl.length === S.meta.statuses.length ? 'любой статус' : sl.map(s => statusPill(s.status, s.label)).join(' ')) +
      ` · ${esc(noms)}` + (v.q ? ` · поиск «${esc(v.q)}»` : '');
  }
}

export const reqF = new RequestFilter('#reqFilter', { statuses: () => true, topics: () => true, summary: '#reqSummary', onChange: (v, rows) => hooks.renderRequests?.(rows) });
export const listF = new RequestFilter('#listFilter', { statuses: notRejected, topics: () => true, summary: '#listSummary' });
export const mediaF = new RequestFilter('#mediaFilter', { statuses: notRejected, topics: () => true, summary: '#mediaSummary', onChange: () => hooks.refreshMediaSoon?.() });
export const bcF = new RequestFilter('#bcFilter', { statuses: s => s === 'approved', topics: () => true, summary: '#bcSummary', onChange: () => hooks.onBcFilterChange?.() });
