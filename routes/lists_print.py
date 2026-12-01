"""Списки, программа (сквозная нумерация) и печатные выгрузки."""

import os
import time
import urllib.parse
from collections import OrderedDict
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

import app as ctx
import db as dbm
import export
import plan as planm
import printing
from c2api import C2Error

router = APIRouter()


class FieldsQuery(ctx.Filter):
    pass


@router.post('/api/fields')
def fields(body: FieldsQuery):
    s = ctx.store()
    try:
        return s.field_titles(body.topics or None)
    finally:
        s.close()


class ListQuery(ctx.Filter):
    kind: str = 'requests'  # requests | participants | helpers | people | program
    fields: List[str] = []
    dedupe: bool = False
    start: Optional[str] = None
    gap: float = 0
    only_scene: bool = True
    by_number: bool = False
    only_overloaded: bool = False
    format: str = 'xlsx'
    group_by: Optional[str] = None
    filename: Optional[str] = None


KIND_TITLES = {'requests': 'Заявки', 'participants': 'Участники', 'helpers': 'Помощники',
               'people': 'Все люди', 'program': 'Программа'}


def _valid_time(v):
    try:
        h, m = v.split(':')
        return 0 <= int(h) < 24 and 0 <= int(m) < 60
    except ValueError:
        return False


def build_rows(q: ListQuery):
    s = ctx.store()
    try:
        t, st = q.topics or None, q.statuses or None
        p = ctx.prefs()
        if q.kind == 'requests':
            return dbm.requests_table(s, t, st, q.fields, q.q)
        if q.kind in ('participants', 'helpers', 'people'):
            mode = {'people': 'all'}.get(q.kind, q.kind)
            return dbm.people(s, t, st, mode=mode, helper_words=p['helper_words'], dedupe=q.dedupe, q=q.q,
                              stage_limit=p['stage_limit'], only_overloaded=q.only_overloaded)
        if q.kind == 'program':
            if q.start and not _valid_time(q.start):
                raise HTTPException(400, 'Время начала укажите как ЧЧ:ММ')
            return dbm.program(s, st or ('approved',), t, only_scene=q.only_scene, start=q.start or None, gap=q.gap,
                               by_number=q.by_number, q=q.q)
        raise HTTPException(400, 'Неизвестный тип списка')
    finally:
        s.close()


@router.post('/api/list/preview')
def list_preview(q: ListQuery):
    rows = build_rows(q)
    return {'total': len(rows), 'columns': export.columns(rows), 'rows': rows[:1000]}


@router.post('/api/list/export')
def list_export(q: ListQuery):
    rows = build_rows(q)
    name = q.filename or KIND_TITLES.get(q.kind, 'Список')
    ev = ctx.load_config().get('event', '')
    return ctx.file_response(rows, q.format, '%s %s' % (ev, name) if ev else name, q.group_by or None)


class RowsExport(BaseModel):
    rows: list
    format: str = 'xlsx'
    filename: str = 'Программа'


@router.post('/api/rows/export')
def rows_export(body: RowsExport):
    return ctx.file_response(body.rows, body.format, body.filename)


def _plan_from_site(c, path, old, tree=None):
    """events/get_plan → строки «Программы». Поверх — только снятые номера и зафиксированная нумерация."""
    tree = c.plan() if tree is None else tree
    rows = planm.from_site(tree)
    old = old or {}
    ov = {k: v for k, v in (old.get('overrides') or {}).items() if k in ('withdrawn', 'fixed_seq')}
    if old and old.get('source') != 'site':  # переходим с файла на сайт — переносим снятых
        ov['withdrawn'] = sorted(planm.withdrawn(old))
    rows = planm.apply_overrides(rows, ov)
    start, pad, keep = old.get('start', 1), old.get('pad', 3), old.get('keep', True)
    s = dbm.Store(path)
    try:
        rows = planm.link(rows, s, start, pad)
    finally:
        s.close()
    planm.renumber(rows, start, pad, planm.fixed({'overrides': ov}))
    planm.save(ctx.DATA_DIR, c.event, rows, 'сайт: Планирование расписания', start, pad, keep,
               time.strftime('%Y-%m-%d %H:%M'), 'site', ov, {'note': old.get('note')})
    return tree


def _plan_response(p):
    if not p:
        return None
    s = ctx.store()
    try:
        info = planm.summary(p, s)
    finally:
        s.close()
    rows = []
    for r in p['rows']:
        row = OrderedDict()
        row['Сквозной №'] = r.get('seq', '')
        row['Время'] = r['time']
        row['Номер'] = ('%s %s' % (r['code'], r['num'])).strip()
        row['Название по программе'] = r['title'] if r['kind'] == 'item' else ''
        row['Номинация'] = r.get('nom', '') if r['kind'] == 'item' else r['title']
        row['_kind'] = r['kind']
        row['_request_id'] = r.get('request_id')
        row['_withdrawn'] = bool(r.get('withdrawn'))
        row['_uid'] = r.get('uid')
        row['_topic_id'] = r.get('topic_id')
        row['_day'] = r.get('day', '')
        row['_status'] = dbm.status_label(r['status']) if r.get('status') and r['status'] != 'approved' else ''
        rows.append(row)
    return dict(info, rows=rows, columns=export.columns(rows))


@router.get('/api/plan')
def get_plan():
    return _plan_response(ctx.load_plan())


@router.post('/api/plan/fetch')
def plan_fetch():
    cfg = ctx.load_config()
    try:
        _plan_from_site(ctx.client(cfg), ctx.db_path(cfg), ctx.load_plan(cfg))
    except C2Error as e:
        raise HTTPException(502, 'Сайт не отдал расписание: %s' % e)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return get_plan()


@router.post('/api/plan/import')
async def plan_import(file: UploadFile = File(...), start: int = Form(1), pad: int = Form(3)):
    cfg = ctx.load_config()
    content = await file.read()
    try:
        rows = planm.parse(content)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, 'Не удалось разобрать расписание: %s' % e)
    old = ctx.load_plan(cfg)
    keep_off = planm.withdrawn(old)  # снятые вручную остаются снятыми и в новом файле
    s = ctx.store()
    try:
        rows = planm.link(rows, s, max(0, start), min(max(1, pad), 5))
    finally:
        s.close()
    for r in rows:
        if r.get('request_id') in keep_off:
            r['withdrawn'] = True
    keep = old.get('keep', True) if old else True
    planm.renumber(rows, max(0, start), min(max(1, pad), 5), planm.fixed(old))
    ov = {'withdrawn': sorted(keep_off)}
    if planm.fixed(old):
        ov['fixed_seq'] = old['overrides']['fixed_seq']
    planm.save(ctx.DATA_DIR, cfg['event'], rows, file.filename, max(0, start), min(max(1, pad), 5), keep, source='file',
               overrides=ov)
    return get_plan()


class PlanEdit(BaseModel):
    op: str
    index: int = 0


@router.post('/api/plan/edit')
def plan_edit(body: PlanEdit):
    cfg = ctx.load_config()
    p = ctx.load_plan(cfg)
    if not p:
        raise HTTPException(400, 'Расписание не загружено')
    try:
        planm.edit(p, body.op, body.index)
    except ValueError as e:
        raise HTTPException(400, str(e))
    planm.resave(ctx.DATA_DIR, cfg['event'], p)
    return get_plan()


@router.post('/api/plan/delete')
def plan_delete():
    path = planm.path(ctx.DATA_DIR, ctx.load_config()['event'])
    if os.path.isfile(path):
        os.remove(path)
    return {'ok': True}


@router.post('/api/plan/export')
def plan_export(fmt: str = 'xlsx'):
    p = _plan_response(ctx.load_plan())
    if not p:
        raise HTTPException(400, 'Расписание не загружено')
    return ctx.file_response(p['rows'], fmt, '%s Программа' % ctx.load_config().get('event', ''))


# ---------------------------------------------------------------- печать

class PrintQuery(BaseModel):
    template: dict
    days: List[str] = []
    topics: List[int] = []
    format: str = 'json'


@router.get('/api/print/meta')
def print_meta():
    s = ctx.store()
    try:
        fields_list = printing.field_catalog(s)
    finally:
        s.close()
    return {'sources': [{'id': k, 'title': v[0], 'desc': v[1], 'width': v[2]} for k, v in printing.SOURCES.items()],
            'builtin': printing.BUILTIN, 'templates': ctx.load_config().get('print_templates') or [], 'fields': fields_list}


@router.post('/api/print/build')
def print_build(q: PrintQuery):
    p = ctx.load_plan()
    if not p:
        raise HTTPException(400, 'Сначала загрузите расписание на вкладке «Программа».')
    try:
        tpl = printing.normalize_template(q.template)
    except ValueError as e:
        raise HTTPException(400, str(e))
    s = ctx.store()
    try:
        doc = printing.build(s, p, tpl, q.days, q.topics)
        title = s.setting('title') or s.setting('name') or ''
    finally:
        s.close()
    if q.format == 'xlsx':
        name = '%s %s %s.xlsx' % (ctx.load_config().get('event', ''), doc['title'], time.strftime('%Y-%m-%d'))
        return Response(printing.to_xlsx(doc, title), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        headers={'Content-Disposition': "attachment; filename*=UTF-8''%s" % urllib.parse.quote(name.strip())})
    doc['event_title'] = title
    return doc


class PrintTemplates(BaseModel):
    templates: list


@router.post('/api/print/templates')
def print_templates(body: PrintTemplates):
    try:
        tpls = [printing.normalize_template(t) for t in body.templates]
    except ValueError as e:
        raise HTTPException(400, str(e))
    for i, t in enumerate(tpls):
        t['id'] = t['id'] or 'u%d' % int(time.time() * 1000 + i)
    cfg = ctx.load_config()
    cfg['print_templates'] = tpls
    ctx.save_config(cfg)
    return {'templates': tpls}
