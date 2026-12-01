"""Рассылка комментариев в заявки и уведомление о времени выступления."""

import csv
import json
import os
import threading
import time
from typing import List

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import app as ctx
import db as dbm
import media

router = APIRouter()


class BroadcastQuery(ctx.Filter):
    text: str = ''
    ids: List[int] = []  # получатели из проверки — вместо фильтра


# Готовые тексты. key совпадает с kind проверки (db.checks), для которой он подходит как напоминание.
BC_TEMPLATES = [
    {'key': 'accepted', 'name': 'Заявка принята',
     'text': 'Здравствуйте! Ваша заявка {code} {num} «{title}» принята. Номер в программе — {seq}, '
             'ориентировочное время выхода — {time}. Следите за комментариями: сюда придёт информация о репетиции.'},
    {'key': 'time', 'name': 'Время выступления',
     'text': 'Здравствуйте! Ваш номер {code} {num} «{title}» стоит в программе под номером {seq}. '
             'Ориентировочное время выхода на сцену — {time}. Время может немного сдвигаться, поэтому приходите '
             'за кулисы заранее. Если программа изменится, мы напишем ещё раз.'},
    {'key': 'no_files', 'name': 'Нет материалов',
     'text': 'Здравствуйте! В заявке «{title}» ({nom}) пока нет материалов: фонограммы, видео или референсов. '
             'Пожалуйста, загрузите их в заявку как можно скорее — без них мы не сможем поставить номер в программу.'},
    {'key': 'track', 'name': 'Проблема с фонограммой',
     'text': 'Здравствуйте! Проверьте, пожалуйста, фонограмму в заявке {code} {num} «{title}»: её нет в заявке '
             'или её длительность не совпадает с указанной в анкете / превышает лимит номинации. '
             'Загрузите исправленный файл и поправьте длительность в анкете.'},
    {'key': 'no_title', 'name': 'Нет названия',
     'text': 'Здравствуйте! В заявке №{req} ({nom}) не указано название номера. Пожалуйста, заполните его — '
             'оно нужно для программы и для ведущего.'},
    {'key': 'minor', 'name': 'Участники младше {young_age}',
     'text': 'Здравствуйте! В заявке «{title}» есть участники младше {young_age} лет. Для выступления нужно согласие '
             'родителей (законных представителей) и совершеннолетний сопровождающий. Пожалуйста, ответьте '
             'в комментарии, кто будет сопровождающим.'},
    {'key': 'many_helpers', 'name': 'Несколько помощников',
     'text': 'Здравствуйте! В заявке «{title}» указано несколько помощников. Пожалуйста, оставьте в заявке '
             'только тех, кто действительно нужен на сцене, или напишите нам, зачем нужны остальные.'},
]


class BcTemplatesIn(BaseModel):
    templates: list


@router.get('/api/broadcast/templates')
def bc_templates():
    age = str(ctx.prefs()['young_age'])
    builtin = [{k: v.replace('{young_age}', age) for k, v in t.items()} for t in BC_TEMPLATES]
    return {'builtin': builtin, 'own': ctx.load_config().get('bc_templates') or []}


@router.post('/api/broadcast/templates')
def set_bc_templates(body: BcTemplatesIn):
    cfg = ctx.load_config()
    cfg['bc_templates'] = [{'name': str(t.get('name') or 'Без названия')[:80], 'text': str(t.get('text') or '')}
                           for t in body.templates if isinstance(t, dict) and str(t.get('text') or '').strip()]
    ctx.save_config(cfg)
    return bc_templates()


def _last_sent():
    """{request_id: 'ДД.ММ ЧЧ:ММ'} — когда заявке последний раз ушёл комментарий из рассылки (по рассылки.csv)."""
    ev = ctx.load_config().get('event')
    path = os.path.join(ctx.DATA_DIR, ev, 'рассылки.csv') if ev else ''
    out = {}
    try:
        with open(path, encoding='utf-8-sig', newline='') as f:
            for row in csv.reader(f, delimiter=';'):
                if len(row) >= 5 and row[4] == 'отправлено' and row[1].isdigit():
                    out[int(row[1])] = '%s.%s %s' % (row[0][8:10], row[0][5:7], row[0][11:16])
    except OSError:
        pass
    return out


class BroadcastSend(BaseModel):
    ids: List[int]
    text: str
    email: bool = True
    sms: bool = False
    kind: str = ''  # 'time' — «Ваше время выступления»: запоминаем, какое время сообщили


TIMES_LOCK = threading.Lock()


def _times_path(cfg=None):
    cfg = cfg or ctx.load_config()
    return os.path.join(ctx.DATA_DIR, cfg['event'], 'время-сообщено.json')


def _times_read(cfg=None):
    try:
        with open(_times_path(cfg), encoding='utf-8') as f:
            return {int(k): v for k, v in json.load(f).items()}
    except (OSError, ValueError):
        return {}


def _times_mark(rid, seq, tm, cfg=None):
    with TIMES_LOCK:
        data = _times_read(cfg)
        data[rid] = {'seq': seq, 'time': tm, 'at': time.strftime('%Y-%m-%d %H:%M')}
        with open(_times_path(cfg), 'w', encoding='utf-8') as f:
            json.dump({str(k): v for k, v in data.items()}, f, ensure_ascii=False)


def _minutes(hhmm):
    try:
        h, m = (int(x) for x in str(hhmm).split(':')[:2])
        return h * 60 + m
    except ValueError:
        return None


@router.get('/api/broadcast/time_recipients')
def time_recipients(shift: int = 10):
    """Кому сообщить время выступления: ещё не сообщали, сдвинулось на shift минут и больше или сменился номер."""
    sent = _times_read()
    s = ctx.store()
    try:
        reqs = [r for r in s.requests(statuses=['approved']) if r.get('seq')]
    finally:
        s.close()
    out = []
    for r in reqs:
        was = sent.get(r['id'])
        if not was:
            why = 'ещё не сообщали'
        else:
            a, b = _minutes(was.get('time')), _minutes(r.get('plan_time'))
            moved = a is not None and b is not None and abs(a - b) >= max(1, shift)
            if not moved and was.get('seq') == r.get('seq'):
                continue
            why = 'время %s → %s' % (was.get('time'), r.get('plan_time')) if moved else 'номер %s → %s' % (was.get('seq'), r.get('seq'))
        out.append({'id': r['id'], 'label': '%s %s · %s' % (r['seq'], dbm.request_code(r), r['voting_title'] or ''), 'why': why})
    return {'rows': out, 'new': sum(1 for x in out if x['why'] == 'ещё не сообщали'), 'total_in_plan': len(reqs)}


def _render_comments(ids_or_filter, text):
    s = ctx.store()
    try:
        if isinstance(ids_or_filter, ctx.Filter):
            f = ids_or_filter
            reqs = s.requests(f.topics or None, f.statuses or None, f.q)
        else:
            wanted = set(ids_or_filter)
            reqs = [r for r in s.requests() if r['id'] in wanted]
        vals = s.values_by_request([r['id'] for r in reqs])
    finally:
        s.close()
    out = []
    for r in reqs:
        fields = {}
        for v in vals[r['id']]:
            if v['value'] and v['type'] not in ('file', 'image'):
                fields.setdefault(v['title'], []).append(v['value'])
        item = {'vars': {'code': r['card_code'] or '', 'num': r['voting_number'] or '', 'req': r['number'] or '',
                         'id': r['id'], 'nom': r['nom'] or '', 'title': r['voting_title'] or '', 'user': r['user_title'] or '',
                         'status': r['status_label'], 'field': '', 'section': '', 'n': '', 'orig': '',
                         'seq': r.get('seq', ''), 'time': r.get('plan_time', '')},
                'fields': {k: '; '.join(v) for k, v in fields.items()}}
        row = ctx._req_row(r)
        row['text'] = media.render_text(text, item)
        out.append(row)
    sent = _last_sent()
    for row in out:
        row['sent'] = sent.get(row['id'], '')
    return out


@router.post('/api/broadcast/preview')
def broadcast_preview(body: BroadcastQuery):
    rows = _render_comments(body.ids or body, body.text)
    return {'total': len(rows), 'rows': rows}


BCAST = {'state': None, 'cancel': False}


def _broadcast_worker(c, rows, email, sms, log_path, kind=''):
    st = BCAST['state']
    delay = 2.5 if sms else 0.7  # у cosplay2 ограничение ~30 SMS в минуту
    with open(log_path, 'a', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f, delimiter=';')
        for i, r in enumerate(rows):
            if BCAST['cancel']:
                break
            st['current'] = r['code'] or r['title']
            try:
                c.add_comment(r['id'], r['text'], email, sms)
                st['sent'] += 1
                ctx.journal('broadcast', 'Рассылка: %s' % r['text'][:300], r['id'], '%s · %s' % (r['code'], r['title']))
                if kind == 'time':
                    _times_mark(r['id'], r.get('seq'), r.get('plan_time'))
                w.writerow([time.strftime('%Y-%m-%d %H:%M:%S'), r['id'], r['code'], r['title'], 'отправлено', r['text']])
            except Exception as e:  # noqa: BLE001
                st['errors'].append('%s %s: %s' % (r['code'], r['title'], e))
                w.writerow([time.strftime('%Y-%m-%d %H:%M:%S'), r['id'], r['code'], r['title'], 'ошибка: %s' % e, r['text']])
            st['done'] = i + 1
            f.flush()
            if i + 1 < len(rows):
                time.sleep(delay)
    st['finished'] = True
    st['cancelled'] = BCAST['cancel']


@router.post('/api/broadcast/send')
def broadcast_send(body: BroadcastSend):
    if BCAST['state'] and not BCAST['state']['finished']:
        raise HTTPException(409, 'Рассылка уже идёт')
    if not body.ids or not body.text.strip():
        raise HTTPException(400, 'Нет получателей или текста')
    cfg = ctx.load_config()
    rows = _render_comments(body.ids, body.text.strip())
    log_path = os.path.join(ctx.DATA_DIR, cfg['event'], 'рассылки.csv')
    BCAST['cancel'] = False
    BCAST['state'] = {'total': len(rows), 'done': 0, 'sent': 0, 'errors': [], 'current': '', 'finished': False,
                      'cancelled': False, 'log': log_path}
    threading.Thread(target=_broadcast_worker, args=(ctx.client(cfg), rows, body.email, body.sms, log_path, body.kind), daemon=True).start()
    return BCAST['state']


@router.get('/api/broadcast/job')
def broadcast_job():
    return BCAST['state']


@router.post('/api/broadcast/cancel')
def broadcast_cancel():
    BCAST['cancel'] = True
    return {'ok': True}
