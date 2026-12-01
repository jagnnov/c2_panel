"""Номера и названия карточек: кнопки «Auto» сайта (requests/generate_*), откат через requests/save_data."""

import csv
import json
import os
import sqlite3
import threading
import time
from collections import OrderedDict
from typing import List

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import app as ctx
import db as dbm
from c2api import C2Error

router = APIRouter()


class CardsQuery(BaseModel):
    statuses: List[str] = ['approved']
    topics: List[int] = []
    kinds: List[str] = ['number', 'title']
    overwrite: bool = False


class CardsApply(CardsQuery):
    ids: List[int]


CARDJOB = {'state': None, 'cancel': False}
CARDS_LAST = 'карточки-последний-запуск.json'
LIST_FIELDS = ('voting_number', 'voting_title')
FIELD_TITLES = {v[0]: v[2] for v in dbm.CARD_FIELDS.values()}


def _numbers_path(name):
    return os.path.join(ctx.DATA_DIR, ctx.load_config()['event'], name)


def _card_kinds(kinds):
    out = [k for k in dbm.CARD_FIELDS if k in (kinds or [])]
    if not out:
        raise HTTPException(400, 'Выберите, что заполнять')
    return out


@router.post('/api/cards/preview')
def cards_preview(q: CardsQuery):
    s = ctx.store()
    try:
        rows = dbm.card_plan(s, _card_kinds(q.kinds), q.statuses or ['approved'], q.topics or None, overwrite=q.overwrite)
    finally:
        s.close()
    return {'total': len(rows), 'rows': rows, 'undo': _last_cards_info(),
            'labels': {k: v[2] for k, v in dbm.CARD_FIELDS.items()}}


def _last_cards_info():
    try:
        with open(_numbers_path(CARDS_LAST), encoding='utf-8') as f:
            b = json.load(f)
        return {'at': b['at'], 'count': len(b['items'])}
    except (OSError, ValueError, KeyError):
        return None


def _set_local_card(rid, field, value):
    """В базе храним только номер и наименование — их видно во всех вкладках сразу, без синхронизации."""
    if field not in ('voting_number', 'voting_title'):
        return
    if field == 'voting_number':
        value = int(value) if str(value or '').strip().isdigit() else (value or None)
    db = sqlite3.connect(ctx.db_path())
    try:
        db.execute('UPDATE requests SET %s = ? WHERE id = ?' % field, (value or None, rid))
        db.commit()
    finally:
        db.close()
    dbm.invalidate_caches()


def _set_local_number(rid, value):
    ctx._set_local_card(rid, 'voting_number', value)


def _card_label(it):
    return '%s №%s' % (it.get('code') or '', it.get('number'))


def _fresh_requests(c):
    """Свежие номера и наименования всех заявок одним запросом (каждый запрос к сайту — около секунды)."""
    return {int(r['id']): r for r in c.requests()}


def _current(c, rid, fields, fresh):
    """Текущие значения полей заявки на сайте: из общего списка, если хватает, иначе — чтением заявки."""
    if fresh is not None and int(rid) in fresh and all(f in LIST_FIELDS for f in fields):
        return fresh[int(rid)]
    return c.request_details(rid).get('request') or {}


def _cards_fill(c, it, kinds, first, st, fresh=None, overwrite=False, prev_out=None):
    """Одна заявка: свежие значения с сайта → «Auto» (для пустых, а при overwrite=True — принудительно для всех)
    → (для первой) проверка. Возвращает {поле: новое значение}."""
    cur = _current(c, it['id'], [dbm.CARD_FIELDS[k][0] for k in kinds], fresh)
    got = OrderedDict()
    for k in kinds:
        field = dbm.CARD_FIELDS[k][0]
        old_val = cur.get(field)
        if not overwrite and not dbm._blank(old_val):  # заполнено — не трогаем (и вручную заданное тоже)
            continue
        if CARDJOB['cancel']:
            break
        if prev_out is not None:
            prev_out.setdefault(field, '' if dbm._blank(old_val) else str(old_val))
        if overwrite and k == 'number' and not dbm._blank(old_val):
            # Освобождаем текущий номер перед перегенерацией, чтобы сайт выдал новый
            c.save_request_value(it['id'], 'voting_number', '')
        st['current'] = '%s · %s' % (_card_label(it), dbm.CARD_FIELDS[k][2].lower())
        value = c.generate_card_field(it['id'], k)
        if value.strip():
            got[field] = value
    if first and got:  # первую заявку перечитываем с сайта: если значение не сохранилось — дальше не идём
        now = c.request_details(it['id']).get('request') or {}
        bad = [f for f, v in got.items() if str(now.get(f) or '') != v]
        if bad:
            raise C2Error('сайт ответил, но значение не сохранилось (%s). Запуск остановлен, остальные заявки не тронуты'
                          % ', '.join(bad))
    return got


def _cards_clear(c, it, fresh=None):
    """Откат одной заявки: возвращаем прежние значения (или очищаем, если было пусто) только для полей,
    которые с тех пор никто не менял."""
    cur = _current(c, it['id'], list(it['fields']), fresh)
    prev = it.get('prev') or {}
    cleared, kept = [], []
    for field, value in it['fields'].items():
        if str(cur.get(field) or '') != str(value):
            kept.append(field)
            continue
        old_val = str(prev.get(field) or '')
        c.save_request_value(it['id'], field, old_val)
        ctx._set_local_card(it['id'], field, old_val)
        cleared.append(field)
    return cleared, kept


def _cards_worker(c, items, kinds, undo, overwrite=False):
    st = CARDJOB['state']
    done = []
    log = _numbers_path('карточки.csv')
    try:
        st['current'] = 'читаю заявки с сайта'
        fresh = _fresh_requests(c)
    except Exception as e:  # noqa: BLE001
        st['errors'].append('Не удалось прочитать заявки с сайта: %s' % e)
        st['stopped'] = st['finished'] = True
        return
    # При принудительном перенумеровании сначала освобождаем старые номера у всех выбранных карточек,
    # чтобы сайт пронумеровал их заново с первого свободного номера (1, 2, 3…), а не в конец списка.
    orig_nums = {}
    if not undo and overwrite and 'number' in kinds:
        for it in items:
            if CARDJOB['cancel']:
                break
            planned = set(it.get('todo') or []) | set(it.get('unknown') or []) | set(it.get('overwrite') or [])
            if planned and 'number' not in planned:
                continue
            rid = int(it['id'])
            cur_num = (fresh.get(rid) or {}).get('voting_number')
            if not dbm._blank(cur_num):
                orig_nums[rid] = str(cur_num)
                st['current'] = '%s · освобождаю старый номер' % _card_label(it)
                try:
                    c.save_request_value(rid, 'voting_number', '')
                    ctx._set_local_card(rid, 'voting_number', '')
                    if rid in fresh:
                        fresh[rid]['voting_number'] = None
                except Exception as e:  # noqa: BLE001
                    st['errors'].append('%s (сброс номера): %s' % (_card_label(it), e))
                    if len(st['errors']) >= 3:
                        st['stopped'] = st['finished'] = True
                        return
    with open(log, 'a', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f, delimiter=';')
        for i, it in enumerate(items):
            if CARDJOB['cancel']:
                break
            st['current'] = _card_label(it)
            try:
                if undo:
                    cleared, kept = _cards_clear(c, it, fresh)
                    if kept:
                        st['skipped'].append('%s: не тронуто, с тех пор изменено — %s' % (
                            _card_label(it), ', '.join(FIELD_TITLES.get(x, x).lower() for x in kept)))
                    if cleared:
                        ctx.journal('cards', 'Откат карточки: %s' % ', '.join(FIELD_TITLES.get(x, x).lower() for x in cleared),
                                    it['id'], _card_label(it), None)
                        w.writerow([time.strftime('%Y-%m-%d %H:%M:%S'), it['id'], _card_label(it), 'откат',
                                    ', '.join(cleared)])
                else:
                    planned = set(it.get('todo') or []) | set(it.get('unknown') or []) | set(it.get('overwrite') or [])
                    item_kinds = [k for k in kinds if k in planned] if planned else kinds
                    prev = {}
                    if int(it['id']) in orig_nums:
                        prev['voting_number'] = orig_nums[int(it['id'])]
                    got = _cards_fill(c, it, item_kinds, i == 0, st, fresh, overwrite=overwrite, prev_out=prev)
                    for field, value in got.items():
                        ctx._set_local_card(it['id'], field, value)
                        w.writerow([time.strftime('%Y-%m-%d %H:%M:%S'), it['id'], _card_label(it), FIELD_TITLES[field], value])
                    if got:
                        prev_saved = {k: prev[k] for k in got if prev.get(k)}
                        undo_payload = {'kind': 'cards', 'request_id': it['id'], 'fields': got}
                        if prev_saved:
                            undo_payload['prev'] = prev_saved
                        ctx.journal('cards', '; '.join('%s: %s' % (FIELD_TITLES[k], v) for k, v in got.items()),
                                    it['id'], _card_label(it), undo_payload)
                        done.append(dict(it, fields=got, prev=prev_saved))
                        st['filled'] += len(got)
                    else:
                        st['skipped'].append('%s: всё уже заполнено' % _card_label(it))
                st['done'] += 1
            except Exception as e:  # noqa: BLE001
                st['errors'].append('%s: %s' % (_card_label(it), e))
                if i == 0 or len(st['errors']) >= 3:
                    st['stopped'] = True
                    break
            f.flush()
    path = _numbers_path(CARDS_LAST)
    if not undo and done:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'at': time.strftime('%Y-%m-%d %H:%M'), 'items': done}, f, ensure_ascii=False)
    if undo and not st['errors'] and not CARDJOB['cancel']:
        try:
            os.remove(path)
        except OSError:
            pass
    st['finished'] = True


def _start_cards(items, kinds, undo, overwrite=False):
    if CARDJOB['state'] and not CARDJOB['state']['finished']:
        raise HTTPException(409, 'Заполнение карточек уже идёт')
    if not items:
        raise HTTPException(400, 'Нечего менять')
    CARDJOB['cancel'] = False
    CARDJOB['state'] = {'total': len(items), 'done': 0, 'filled': 0, 'errors': [], 'skipped': [], 'current': '',
                        'finished': False, 'stopped': False, 'undo': undo}
    threading.Thread(target=_cards_worker, args=(ctx.client(), items, kinds, undo, overwrite), daemon=True).start()
    return CARDJOB['state']


@router.post('/api/cards/apply')
def cards_apply(q: CardsApply):
    kinds = _card_kinds(q.kinds)
    s = ctx.store()
    try:  # список пересчитываем по свежей базе — на случай, если что-то уже заполнили
        rows = dbm.card_plan(s, kinds, q.statuses or ['approved'], q.topics or None, overwrite=q.overwrite)
    finally:
        s.close()
    want = set(q.ids)
    return _start_cards([r for r in rows if r['id'] in want], kinds, undo=False, overwrite=q.overwrite)


@router.post('/api/cards/undo')
def cards_undo():
    try:
        with open(_numbers_path(CARDS_LAST), encoding='utf-8') as f:
            items = json.load(f)['items']
    except (OSError, ValueError, KeyError):
        raise HTTPException(400, 'Нет запуска, который можно откатить')
    return _start_cards(items, [], undo=True)


@router.get('/api/cards/job')
def cards_job():
    return CARDJOB['state']


@router.post('/api/cards/cancel')
def cards_cancel():
    CARDJOB['cancel'] = True
    return {'ok': True}
