"""Отметки на входе: локальная система учёта пришедших (на сайт ничего не пишется)."""

import csv
import json
import os
import shutil
import threading
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import app as ctx
import db as dbm

router = APIRouter()

CHECKIN_LOCK = threading.Lock()
CHECKIN_BACKUP_EVERY = 600  # секунд
CHECKIN_BACKUP_KEEP = 30


def _checkin_path(name='отметки.json'):
    return os.path.join(ctx.DATA_DIR, ctx.load_config()['event'], name)


def _fsync_dir(path):
    """Чтобы переименование файла тоже пережило выключение (на Windows папку так не открыть — пропускаем)."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _checkin_read():
    try:
        with open(_checkin_path(), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


@router.get('/api/checkin/people')
def checkin_people():
    s = ctx.store()
    try:
        people = dbm.checkin_people(s, ctx.prefs()['helper_words'])
    finally:
        s.close()
    return {'people': people, 'marks': _checkin_read()}


@router.get('/api/checkin/marks')
def checkin_marks():
    """Только отметки — дёшево; окно «Отметок» опрашивает это, чтобы видеть отметки из других окон."""
    return {'marks': _checkin_read()}


@router.get('/api/checkin/requests')
def checkin_requests():
    """Кто пришёл — по заявкам, для колонки в поиске. Пока отметок нет, колонку не показываем."""
    marks = _checkin_read()
    if not marks:
        return {'any': False, 'reqs': {}}
    s = ctx.store()
    try:
        people = dbm.checkin_people(s, ctx.prefs()['helper_words'])
        titles = dbm.form_titles(s, ctx.prefs()['helper_words'])
        # порядок программы — для блока «Кого ждём» во вкладке «Отметки»
        reqs = [r for r in s.requests() if r['status'] != 'disapproved' and not r.get('withdrawn')]
        planned = [r for r in reqs if r.get('seq')]
        if planned:
            planned.sort(key=lambda r: (len(str(r['seq'])), str(r['seq'])))
        else:  # расписания нет — сценические заявки в порядке номинаций и номеров
            planned = [r for r in reqs if dbm.is_scene(r)]
        order = [{'id': r['id'], 'seq': r.get('seq', ''), 'time': r.get('plan_time', ''),
                  'code': dbm.request_code(r) or '№%s' % r['number'],
                  'title': r['voting_title'] or titles.get(r['id'], ''), 'nom': r['nom'] or ''} for r in planned]
    finally:
        s.close()
    return {'any': True, 'reqs': dbm.attendance(people, marks), 'order': order}


class CheckinIn(BaseModel):
    key: str
    on: bool = True
    name: str = ''


def _checkin_name(key, fallback=''):
    """Имя человека так же, как во вкладке «Отметки» (из карточки заявки оно могло прийти в другом виде)."""
    try:
        s = ctx.store()
    except HTTPException:
        return fallback
    try:
        for p in dbm.checkin_people(s, ctx.prefs()['helper_words']):
            if p['key'] == key:
                return p['name']
    finally:
        s.close()
    return fallback


def _checkin_backup(path):
    """Копия отметок в backups/ не чаще раза в 10 минут; храним последние 30."""
    folder = os.path.join(os.path.dirname(path), 'backups')
    try:
        os.makedirs(folder, exist_ok=True)
        old = sorted(f for f in os.listdir(folder) if f.startswith('отметки-') and f.endswith('.json'))
        if old and time.time() - os.path.getmtime(os.path.join(folder, old[-1])) < CHECKIN_BACKUP_EVERY:
            return
        shutil.copy2(path, os.path.join(folder, time.strftime('отметки-%Y%m%d-%H%M%S.json')))
        for f in old[:max(0, len(old) + 1 - CHECKIN_BACKUP_KEEP)]:
            os.remove(os.path.join(folder, f))
    except OSError:
        pass  # копия — подстраховка, отметку из-за неё не теряем


@router.post('/api/checkin/mark')
def checkin_mark(body: CheckinIn):
    name = _checkin_name(body.key, body.name)
    with CHECKIN_LOCK:
        marks = _checkin_read()
        if body.on:
            if body.key in marks:  # отметили с другого окна — не переписываем время прихода
                return {'marks': marks, 'already': True}
            marks[body.key] = {'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'name': name}
        else:
            marks.pop(body.key, None)
        path = _checkin_path()
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:  # сразу на диск: на входе могут выдернуть питание
            json.dump(marks, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _fsync_dir(os.path.dirname(path))
        _checkin_backup(path)
        with open(_checkin_path('отметки.csv'), 'a', encoding='utf-8-sig', newline='') as f:
            csv.writer(f, delimiter=';').writerow([time.strftime('%Y-%m-%d %H:%M:%S'),
                                                   'отметка' if body.on else 'отметка снята', name, body.key])
            f.flush()
            os.fsync(f.fileno())
    return {'marks': marks}


def checkin_migrate(old_keys, target_key):
    """Перенести существующие отметки на входе со склеенных ключей на основной ключ."""
    old_keys = [k for k in old_keys if k and k != target_key]
    if not old_keys or not target_key:
        return False
    with CHECKIN_LOCK:
        marks = _checkin_read()
        changed = False
        for k in old_keys:
            if k in marks:
                m = marks.pop(k)
                if target_key not in marks:
                    marks[target_key] = m
                changed = True
        if not changed:
            return False
        path = _checkin_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(marks, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _fsync_dir(os.path.dirname(path))
        _checkin_backup(path)
        return True
