"""Конструктор расписания: черновик, пересчёт, предпросмотр, выгрузка на сайт и откат."""

import json
import os
import threading
import time
import urllib.parse
from collections import OrderedDict
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

import app as ctx
import db as dbm
import plan as planm
import schedule as sch

router = APIRouter()

SCHED_LOCK = threading.Lock()
CLOSE_GAP = 30  # минут между выходами одного выступающего — меньше считаем пересечением


def _sched_folder(cfg=None):
    cfg = cfg or ctx.load_config()
    return os.path.dirname(ctx.db_path(cfg))


def _catalog(draft):
    c = draft.get('catalog') or {}
    return sch.Catalog(c.get('topics') or [], c.get('planner') or {})


def _fetch_catalog(c):
    return {'topics': c.topics(), 'planner': c.planner_requests()}


def _sched_numbers(tree, p):
    """Сквозные номера по порядку черновика — тем же правилом, что в «Программе» (с зафиксированными)."""
    p = p or {}
    off = planm.withdrawn(p)
    rows = [{'kind': 'item', 'request_id': rid, 'withdrawn': rid in off} for rid in sch.request_ids(tree)]
    planm.renumber(rows, p.get('start', 1), p.get('pad', 3), planm.fixed(p))
    return {r['request_id']: r['seq'] for r in rows}, bool(planm.fixed(p))


def _performers():
    """Выступающие по заявкам из локальной базы (без помощников) — для пересечений в конструкторе."""
    try:
        s = ctx.store()
    except HTTPException:
        return {}
    try:
        return dbm.performers(s, ctx.prefs()['helper_words'])
    finally:
        s.close()


def _sched_view(draft):
    if not draft:
        return {'draft': None, 'backups': []}
    cat = _catalog(draft)
    tree = draft['tree']
    p = ctx.load_plan()
    seqs, fixed = _sched_numbers(tree, p)
    off = planm.withdrawn(p)
    perf = _performers()
    inter = sch.intersections(tree, perf)
    rows = []
    for n, parent, i, depth in sch.walk(tree):
        t = n.get('type')
        rows.append({'uid': n.get('uid'), 'type': t, 'depth': depth, 'parent': parent.get('uid') if parent else None, 'index': i,
                     'title': n.get('title') or '', 'start': sch.hhmm(n.get('time_start')), 'end': sch.hhmm(n.get('time_end')),
                     'date': sch.ddmm(n.get('date_start')) if t == 'day' else '',
                     'length': round(sch._num(n.get('request_length')), 2), 'length_text': sch.fmt_len(sch._num(n.get('request_length'))),  # noqa: SLF001
                     'base_length': n.get('c2_len'), 'round': n.get('c2_round') or 0,
                     'until': '%02d:%02d' % divmod(int(n['c2_until']), 60) if n.get('c2_until') is not None else '', 'late': bool(n.get('c2_late')),
                     'request_id': n.get('request_id'), 'topic_id': n.get('topic_id'), 'status': n.get('status'),
                     'status_label': dbm.status_label(n.get('status')) if t == 'request' else '',
                     'seq': seqs.get(n.get('request_id'), '') if t == 'request' else '',
                     'withdrawn': t == 'request' and n.get('request_id') in off,
                     'gap': (inter.get(n.get('uid')) or {}).get('gap'),
                     'gap_text': sch.fmt_gap(inter[n['uid']]['gap']) if n.get('uid') in inter else '',
                     'gap_tip': '\n'.join('%s — также в «%s», %s %s' % (nm, other, 'через' if g >= 0 else 'раньше на', sch.fmt_gap(g))
                                          for nm, other, g in inter[n['uid']]['with'][:6]) if n.get('uid') in inter else '',
                     'count': n.get('sum_count') or 0, 'children': len(n.get('nodes') or [])})
    have = set(sch.request_ids(tree))
    avail = []
    for t in sorted(cat.scene_topics(), key=lambda t: (t.get('order') or 0, t['id'])):
        reqs = [r for r in cat.requests.values() if r.get('topic_id') == t['id'] and r['id'] not in have and r.get('status') != 'disapproved']
        reqs.sort(key=lambda r: (r.get('voting_number') is None, sch._num(r.get('voting_number')), sch._num(r.get('number'))))  # noqa: SLF001
        avail.append({'topic_id': t['id'], 'title': t.get('title'), 'code': t.get('card_code'), 'in_plan': any(
            n.get('type') == 'topic' and n.get('topic_id') == t['id'] for n, *_ in sch.walk(tree)),
            'requests': [{'id': r['id'], 'title': cat.title(r), 'status': r.get('status'), 'status_label': dbm.status_label(r.get('status')),
                          'length_text': sch.fmt_len(cat.length(r))} for r in reqs]})
    return {'draft': {'rows': rows, 'dirty': draft.get('dirty'), 'loaded_at': draft.get('loaded_at'), 'uploaded_at': draft.get('uploaded_at'),
                      'can_undo': bool(draft.get('history')), 'fixed': fixed, 'checks': sch.checks(tree, cat, CLOSE_GAP, perf),
                      'close_gap': CLOSE_GAP,
                      'site_changed_at': draft.get('site_changed_at')},
            'available': avail, 'backups': sch.backups(_sched_folder())[:15]}


def _sched_follow_site(c, tree):
    """После обновления данных: черновик без правок становится таким, как на сайте; если правки есть,
    а на сайте расписание поменяли — запоминаем это, чтобы предупредить сразу, а не при выгрузке."""
    with SCHED_LOCK:
        folder = _sched_folder()
        draft = sch.load_draft(folder)
        if not draft:
            return
        catalog = _fetch_catalog(c)
        if not draft.get('dirty'):
            if sch.digest(tree) != draft.get('base_digest'):
                draft = sch.new_draft(tree)
        elif sch.digest(tree) != draft.get('base_digest'):
            draft['site_changed_at'] = draft.get('site_changed_at') or time.strftime('%d.%m %H:%M')
        draft['catalog'] = catalog
        sch.refresh(draft['tree'], _catalog(draft))
        sch.save_draft(folder, draft)


def _sched_load(cfg=None):
    return sch.load_draft(_sched_folder(cfg))


@router.get('/api/schedule')
def schedule_get():
    return _sched_view(_sched_load())


class SchedLoad(BaseModel):
    force: bool = False


@router.post('/api/schedule/load')
def schedule_load(body: SchedLoad):
    """Взять расписание с сайта в черновик (несохранённые правки — только с подтверждением)."""
    with SCHED_LOCK:
        cfg = ctx.load_config()
        old = _sched_load(cfg)
        if old and old.get('dirty') and not body.force:
            raise HTTPException(409, 'В черновике есть правки, которые ещё не выгружены на сайт. Если загрузить расписание с сайта, они пропадут.')
        c = ctx.client(cfg)
        tree = c.plan()
        draft = sch.new_draft(tree)
        draft['catalog'] = _fetch_catalog(c)
        sch.refresh(draft['tree'], _catalog(draft))
        sch.save_draft(_sched_folder(cfg), draft)
        return _sched_view(draft)


class SchedOp(BaseModel):
    op: str
    uid: str = ''
    parent: Optional[str] = None
    index: int = -1
    kind: str = ''
    request_id: Optional[int] = None
    topic_id: Optional[int] = None
    title: Optional[str] = None
    length: Optional[float] = None
    start: Optional[str] = None
    date: Optional[str] = None
    until: Optional[str] = None
    minutes: int = 0
    kinds: List[str] = ['break']
    by: str = 'number'


@router.post('/api/schedule/op')
def schedule_op(body: SchedOp):
    with SCHED_LOCK:
        folder = _sched_folder()
        draft = sch.load_draft(folder)
        if not draft:
            raise HTTPException(400, 'Сначала загрузите расписание с сайта')
        before = json.dumps(draft['tree'], ensure_ascii=False)
        tree, cat = draft['tree'], _catalog(draft)
        try:
            if body.op == 'move':
                sch.move(tree, body.uid, body.parent, body.index, cat)
            elif body.op == 'add':
                sch.add(tree, body.kind, body.parent, body.index, cat, body.request_id, body.topic_id, body.title, body.length, body.until or None)
            elif body.op == 'remove':
                sch.remove(tree, body.uid)
            elif body.op == 'edit':
                sch.edit(tree, body.uid, body.title, body.length, body.start, body.date, body.until)
            elif body.op == 'sort':
                sch.sort_block(tree, body.uid, body.by, cat)
            elif body.op == 'round':
                sch.set_round(tree, body.minutes, tuple(k for k in body.kinds if k in ('break', 'event')) or ('break',))
            elif body.op == 'undo':
                if not draft.get('history'):
                    raise ValueError('Отменять нечего')
                draft['tree'] = tree = json.loads(draft['history'].pop())
            else:
                raise ValueError('Неизвестное действие')
        except ValueError as e:
            raise HTTPException(400, str(e))
        if body.op != 'undo':
            draft.setdefault('history', []).append(before)
            draft['history'] = draft['history'][-30:]
        sch.refresh(tree, cat)
        draft['dirty'] = sch.skeleton(tree) != sch.skeleton(draft['base'])
        if not draft['dirty']:
            draft.pop('site_changed_at', None)
        sch.save_draft(folder, draft)
        return _sched_view(draft)


@router.post('/api/schedule/refresh')
def schedule_refresh():
    """Подтянуть с сайта свежие длительности, статусы и участников заявок (расписание не трогаем)."""
    with SCHED_LOCK:
        folder = _sched_folder()
        draft = sch.load_draft(folder)
        if not draft:
            raise HTTPException(400, 'Сначала загрузите расписание с сайта')
        draft['catalog'] = _fetch_catalog(ctx.client())
        sch.refresh(draft['tree'], _catalog(draft))
        sch.save_draft(folder, draft)
        return _sched_view(draft)


@router.post('/api/schedule/preview')
def schedule_preview():
    """Перед выгрузкой: что изменится на сайте, предупреждения и не меняли ли расписание на сайте за это время."""
    draft = _sched_load()
    if not draft:
        raise HTTPException(400, 'Сначала загрузите расписание с сайта')
    site = ctx.client().plan()
    site_changed = sch.digest(site) != draft.get('base_digest')
    return {'diff': sch.diff(site, draft['tree']), 'checks': sch.checks(draft['tree'], _catalog(draft), CLOSE_GAP, _performers()),
            'site_changed': site_changed, 'site_diff': sch.diff(draft['base'], site) if site_changed else None}


class SchedUpload(BaseModel):
    accept_site_changed: bool = False


def _sched_write(c, folder, tree, why):
    """Записать дерево на сайт: копия текущего расписания с сайта → save_plan → перечитать и сверить."""
    site = c.plan()
    name = sch.backup(folder, site, why)
    c.save_plan(tree)
    after = c.plan()
    if sch.skeleton(after) != sch.skeleton(tree):
        raise HTTPException(502, 'Сайт принял запрос, но расписание на сайте не совпало с отправленным. '
                                 'Копия расписания до выгрузки: «%s» — её можно вернуть кнопкой «Откатить».' % name)
    return name, after


def _sched_sync_program(cfg):
    """После записи на сайт «Программа» тоже берёт свежее расписание с сайта."""
    p = ctx.load_plan(cfg)
    if p and p.get('source') != 'site':
        return
    try:
        ctx._plan_from_site(ctx.client(cfg), ctx.db_path(cfg), p)
    except Exception:  # noqa: BLE001 — программа обновится при следующем обновлении данных
        pass


@router.post('/api/schedule/upload')
def schedule_upload(body: SchedUpload):
    with SCHED_LOCK:
        cfg = ctx.load_config()
        folder = _sched_folder(cfg)
        draft = sch.load_draft(folder)
        if not draft:
            raise HTTPException(400, 'Сначала загрузите расписание с сайта')
        c = ctx.client(cfg)
        if sch.digest(c.plan()) != draft.get('base_digest') and not body.accept_site_changed:
            raise HTTPException(409, 'Расписание на сайте изменили после того, как вы загрузили его в конструктор. '
                                     'Если выгрузить черновик, эти изменения пропадут.')
        sch.refresh(draft['tree'], _catalog(draft))
        name, after = _sched_write(c, folder, draft['tree'], 'до выгрузки')
        draft.update(base=after, base_digest=sch.digest(after), dirty=False, uploaded_at=time.strftime('%Y-%m-%d %H:%M:%S'))
        draft.pop('site_changed_at', None)
        ctx.journal('schedule', 'Расписание выгружено на сайт из конструктора', undo={'kind': 'schedule', 'backup': name}, cfg=cfg)
        sch.save_draft(folder, draft)
    _sched_sync_program(cfg)
    return dict(_sched_view(draft), backup=name)


class SchedRollback(BaseModel):
    name: str


@router.post('/api/schedule/rollback')
def schedule_rollback(body: SchedRollback, journal_ref=None):
    """Вернуть на сайт сохранённую копию расписания (и взять её в черновик)."""
    with SCHED_LOCK:
        cfg = ctx.load_config()
        folder = _sched_folder(cfg)
        try:
            tree = sch.read_backup(folder, body.name)
        except (OSError, ValueError):
            raise HTTPException(404, 'Нет такой копии')
        c = ctx.client(cfg)
        name, after = _sched_write(c, folder, tree, 'до отката')
        if journal_ref:
            ctx.journal('undo', 'Расписание на сайте возвращено к копии «%s»' % body.name[:-5], undo={'ref': journal_ref}, cfg=cfg)
        else:
            ctx.journal('rollback', 'Расписание на сайте возвращено к копии «%s»' % body.name[:-5],
                        undo={'kind': 'schedule', 'backup': name}, cfg=cfg)
        draft = sch.new_draft(after)
        old = sch.load_draft(folder) or {}
        draft['catalog'] = old.get('catalog') or _fetch_catalog(c)
        sch.refresh(draft['tree'], _catalog(draft))
        sch.save_draft(folder, draft)
    _sched_sync_program(cfg)
    return _sched_view(draft)


TYPE_LABELS = {'day': 'День', 'block': 'Блок', 'topic': 'Номинация', 'request': 'Номер',
               'break': 'Перерыв', 'event': 'Событие', 'header': 'Номинация', 'item': 'Номер'}


def _stage_export_rows():
    draft = _sched_load()
    if draft and draft.get('tree'):
        p = ctx.load_plan()
        seqs, _ = _sched_numbers(draft['tree'], p)
        out, cur_nom = [], ''
        for n, *_ in sch.walk(draft['tree']):
            t = n.get('type') or ''
            if t == 'topic':
                cur_nom = n.get('title') or ''
            elif t in ('day', 'block'):
                cur_nom = ''
            rid = n.get('request_id') if t == 'request' else None
            length_min = sch._num(n.get('request_length'))  # noqa: SLF001
            out.append({
                'seq': seqs.get(rid, '') if rid else '',
                'start': sch.hhmm(n.get('time_start')),
                'end': sch.hhmm(n.get('time_end')),
                'type': t,
                'type_label': TYPE_LABELS.get(t, t),
                'title': n.get('title') or '',
                'duration_sec': int(round(length_min * 60)) if length_min else 0,
                'request_id': rid,
                'nom': cur_nom if t == 'request' else '',
            })
        return out
    p = ctx.load_plan()
    if p and p.get('rows'):
        out = []
        for r in p['rows']:
            t = r.get('kind') or ''
            out.append({
                'seq': r.get('seq', ''),
                'start': r.get('time', ''),
                'end': '',
                'type': 'request' if t == 'item' else t,
                'type_label': TYPE_LABELS.get(t, t),
                'title': r.get('title', ''),
                'duration_sec': 0,
                'request_id': r.get('request_id'),
                'nom': r.get('nom', ''),
            })
        return out
    raise HTTPException(400, 'Сначала загрузите расписание в конструктор или вкладку «Программа»')


@router.get('/api/schedule/export')
def schedule_export(fmt: str = 'json'):
    """Экспорт расписания для сценического ПО (звук/свет/суфлёр) в JSON или CSV."""
    items = _stage_export_rows()
    ev = ctx.load_config().get('event', '')
    base = ('%s Расписание для сцены' % ev).strip()
    if fmt == 'csv':
        rows = [OrderedDict([
            ('Сквозной №', it['seq']),
            ('Начало', it['start']),
            ('Конец', it['end']),
            ('Тип', it['type_label']),
            ('Название', it['title']),
            ('Длительность (сек)', it['duration_sec'] or ''),
            ('ID заявки', it['request_id'] or ''),
            ('Номинация', it['nom']),
        ]) for it in items]
        return ctx.file_response(rows, 'csv', base)
    stamp = time.strftime('%Y-%m-%d')
    fn = '%s %s.json' % (base, stamp)
    payload = json.dumps({'event': ev, 'exported_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'items': items},
                         ensure_ascii=False, indent=2).encode('utf-8')
    return Response(payload, media_type='application/json; charset=utf-8', headers={
        'Content-Disposition': "attachment; filename*=UTF-8''%s" % urllib.parse.quote(fn)})
