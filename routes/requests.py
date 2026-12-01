"""Заявки, карточка заявки, кэш файлов сайта, комментарии, смена статуса, проверки, изменения и аналитика."""

import json
import os
import shutil
import sqlite3
import threading
import time
import urllib.parse
from typing import List

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

import app as ctx
import changes as changesm
import db as dbm
import media
from c2api import C2Error

router = APIRouter()

FILE_CACHE = 'файлы-с-сайта'  # копии фото и файлов заявок: на сайте под одним именем файл не меняется
FILE_CACHE_MB = 500           # больше — удаляем самые давние
FILE_CACHE_MAX_FILE_MB = 30   # крупные файлы (видео) не копим, а передаём с сайта как есть
FILE_CACHE_PRUNE_SEC = 300    # не обходить весь кэш на каждую картинку (чистим раз в 5 мин или каждые 20 МБ)
FILE_CACHE_PRUNE_BYTES = 20 * 1024 * 1024
_CACHE_PRUNE_STATE = {'at': 0.0, 'bytes': 0}
_CACHE_PRUNE_LOCK = threading.Lock()
_MANIFEST = {'path': None, 'mtime': None, 'by_url': {}}


@router.get('/api/meta')
def meta():
    s = ctx.store()
    try:
        counts = {}
        for r in s.db.execute('SELECT topic_id, status, COUNT(*) FROM requests GROUP BY topic_id, status'):
            counts.setdefault(r[0], {})[r[1]] = r[2]
        topics = [{'id': t['id'], 'code': t.get('card_code') or '', 'title': t.get('title') or '',
                   'duration': t.get('default_duration'), 'counts': counts.get(t['id'], {}),
                   'total': sum(counts.get(t['id'], {}).values())} for t in s.topics()]
        return {'topics': topics, 'statuses': s.statuses(), 'fields': s.field_titles(),
                'synced_at': s.setting('_synced_at'), 'title': s.setting('title') or s.setting('name')}
    finally:
        s.close()


@router.post('/api/requests/search')
def requests_search(body: ctx.Filter):
    s = ctx.store()
    try:
        reqs = s.requests(body.topics or None, body.statuses or None, body.q)
        titles = dbm.form_titles(s, ctx.prefs()['helper_words'])
        notes = s.notes
    finally:
        s.close()
    return {'total': len(reqs), 'rows': [ctx._req_row(r, titles, notes) for r in reqs[:3000]]}


@router.get('/api/request/{request_id}')
def request_view(request_id: int):
    s = ctx.store()
    try:
        p = ctx.prefs()
        res = dbm.request_detail(s, request_id, p['helper_words'], p['stage_limit'])
        note = s.notes.get(request_id, '')
    finally:
        s.close()
    if not res:
        raise HTTPException(404, 'Заявка не найдена в локальной базе — обновите данные')
    d, _ = res
    d['note'] = note
    d['page'] = ctx.client().request_page(request_id)
    if not d.get('voting_title'):
        s = ctx.store()
        try:
            d['form_title'] = dbm.form_titles(s, p['helper_words']).get(request_id, '')
        finally:
            s.close()
    d['stage_limit'] = p['stage_limit']
    marks = ctx._checkin_read()  # отметки на входе — только локальные, на сайт не уходят
    d['checkin_any'] = bool(marks)
    for sec in d['sections']:
        if sec['person']:
            sec['person']['came'] = (marks.get(sec['person']['key']) or {}).get('at', '')
    return d  # комментарии — отдельным запросом (/comments): карточка не ждёт сайт


class NoteIn(BaseModel):
    text: str = ''


@router.post('/api/request/{request_id}/note')
def request_note(request_id: int, body: NoteIn):
    """Локальная текстовая заметка организатора по заявке (на сайт не отправляется)."""
    cfg = ctx.load_config()
    notes = ctx._notes_read(cfg)
    txt = body.text.strip()
    if txt:
        notes[request_id] = txt
    else:
        notes.pop(request_id, None)
    ctx._notes_save(notes, cfg)
    return {'ok': True, 'note': txt}


@router.get('/api/request/{request_id}/comments')
def request_comments(request_id: int, force: int = 0):
    if ctx.prefs()['offline'] and not force:
        return {'comments': [], 'comments_error': None, 'offline': True}
    try:
        return {'comments': ctx.client().comments(request_id), 'comments_error': None}
    except C2Error as e:
        return {'comments': [], 'comments_error': str(e)}


def _media_copy(url):
    """Файл уже скачан во вкладке «Медиа» — путь к нему (по списку скачанного в папке медиа), иначе None."""
    try:
        target = ctx._media_target()
        path = os.path.join(target, media.MANIFEST)
        mtime = os.path.getmtime(path)
    except (OSError, HTTPException):
        return None
    if _MANIFEST['path'] != path or _MANIFEST['mtime'] != mtime:
        try:
            with open(path, encoding='utf-8') as f:
                man = json.load(f)
        except (OSError, ValueError):
            return None
        _MANIFEST.update(path=path, mtime=mtime,
                         by_url={m.get('url'): os.path.join(target, *m['rel'].replace('\\', '/').split('/'))
                                 for m in man.values() if m.get('rel')})
    p = _MANIFEST['by_url'].get(url)
    return p if p and os.path.isfile(p) else None


def _cache_prune(folder):
    files = []
    for root, _, names in os.walk(folder):
        for n in names:
            p = os.path.join(root, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            files.append((st.st_mtime, st.st_size, p))
    total = sum(f[1] for f in files)
    limit = ctx.FILE_CACHE_MB * 1024 * 1024 * 0.8
    for _, size, p in sorted(files):
        if total <= limit:
            break
        try:
            os.remove(p)
            total -= size
        except OSError:
            pass


def _cache_prune_maybe(folder, added_bytes=0):
    now = time.time()
    with _CACHE_PRUNE_LOCK:
        _CACHE_PRUNE_STATE['bytes'] += added_bytes
        due = (now - _CACHE_PRUNE_STATE['at'] >= FILE_CACHE_PRUNE_SEC) or (_CACHE_PRUNE_STATE['bytes'] >= FILE_CACHE_PRUNE_BYTES)
        if not due:
            return
        _CACHE_PRUNE_STATE['at'] = now
        _CACHE_PRUNE_STATE['bytes'] = 0
    _cache_prune(folder)


def _stream_and_close(r, chunk=256 * 1024):
    try:
        while True:
            data = r.read(chunk)
            if not data:
                break
            yield data
    finally:
        r.close()


@router.get('/api/request/{request_id}/file/{index}')
def request_file(request_id: int, index: int, download: int = 0, preview: int = 0):
    """Фото и файлы заявки. Берём по порядку: копия из папки медиа → своя копия на диске → сайт
    (и сохраняем копию). Так каждое фото качается с сайта один раз, а не при каждом открытии карточки."""
    cfg = ctx.load_config()
    s = ctx.store()
    try:
        v, j = dbm.request_file(s, request_id, index)
        event_id = s.setting('id')
    finally:
        s.close()
    if not j or not j.get('filename'):
        raise HTTPException(404, 'Файл не найден')
    c = ctx.client(cfg)
    is_img = v['type'] == 'image' and 'fileext' not in j
    size = 'medium' if preview and is_img and j.get('medium') else ''  # превью — копия сайта 500 px
    url = c.upload_url(event_id, request_id, str(j['filename']), is_img, size)
    ext = j.get('fileext') or '.jpg'
    name = media.to_filename(j.get('origname') or (v['title'] or 'file')) or 'file'
    if not name.lower().endswith(ext.lower()):
        name += ext
    headers = {'Cache-Control': 'private, max-age=86400'}
    if download:
        headers['Content-Disposition'] = "attachment; filename*=UTF-8''%s" % urllib.parse.quote(name)

    local = _media_copy(c.upload_url(event_id, request_id, str(j['filename']), is_img))
    if local:
        return FileResponse(local, headers=headers)
    folder = os.path.join(ctx.DATA_DIR, cfg['event'], FILE_CACHE, str(request_id))
    cached = os.path.join(folder, media.cache_filename(j, size))
    if os.path.isfile(cached):
        return FileResponse(cached, headers=headers)
    if size:
        full_cached = os.path.join(folder, media.cache_filename(j, ''))
        if os.path.isfile(full_cached):
            return FileResponse(full_cached, headers=headers)
    if ctx.prefs(cfg)['offline']:
        raise HTTPException(503, 'Оффлайн-режим: файл не сохранён в локальном кэше')

    try:
        r = c.open_download(url)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, 'Не удалось получить файл с сайта: %s' % e)
    if not is_img and int(j.get('filesize') or 0) > FILE_CACHE_MAX_FILE_MB * 1024 * 1024:
        mime = r.headers.get('Content-Type') or 'application/octet-stream'
        return StreamingResponse(_stream_and_close(r), media_type=mime, headers=headers, background=BackgroundTask(r.close))
    os.makedirs(folder, exist_ok=True)
    part = '%s.%d.part' % (cached, threading.get_ident())
    try:
        with r, open(part, 'wb') as f:
            shutil.copyfileobj(r, f, 256 * 1024)
        os.replace(part, cached)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, 'Не удалось получить файл с сайта: %s' % e)
    finally:
        if os.path.isfile(part):
            os.remove(part)
    try:
        added = os.path.getsize(cached)
    except OSError:
        added = 0
    _cache_prune_maybe(os.path.join(ctx.DATA_DIR, cfg['event'], FILE_CACHE), added)
    return FileResponse(cached, headers=headers)


class CommentIn(BaseModel):
    text: str
    email: bool = True
    sms: bool = False


@router.post('/api/request/{request_id}/comment')
def request_comment(request_id: int, body: CommentIn):
    if not body.text.strip():
        raise HTTPException(400, 'Пустой комментарий')
    c = ctx.client()
    c.add_comment(request_id, body.text.strip(), body.email, body.sms)
    ctx.journal('comment', 'Комментарий: %s' % body.text.strip()[:300], request_id)
    return {'ok': True, 'comments': c.comments(request_id)}


class StatusIn(BaseModel):
    status: str


@router.post('/api/request/{request_id}/status')
def request_status(request_id: int, body: StatusIn, journal_ref=None):
    """Смена статуса через requests/set_status с проверкой: перечитываем заявку с сайта и сравниваем."""
    if body.status not in dbm.STATUS_LABELS:
        raise HTTPException(400, 'Неизвестный статус')
    s = ctx.store()
    try:
        r = s.request(request_id) or {}
    finally:
        s.close()
    old, label = r.get('status'), '%s · %s' % (dbm.request_code(r) or '№%s' % r.get('number', ''), r.get('voting_title') or '') if r else str(request_id)
    c = ctx.client()
    try:
        answer = c.set_status(request_id, body.status)
    except C2Error as e:
        raise HTTPException(502, 'Сайт не принял смену статуса, статус не изменён: %s' % e)
    now = None
    try:
        fresh = c.request_details(request_id)
        now = (fresh.get('request') or {}).get('status') if isinstance(fresh, dict) else None
        if now is None:  # в карточке нет статуса — сверяем по общему списку заявок
            now = next((r.get('status') for r in c.requests() if r.get('id') == request_id), None)
    except C2Error:
        pass
    if now != body.status:
        raise HTTPException(502, 'Сайт ответил, но статус не изменился (сейчас: %s; ответ сайта: %s). '
                                 'Проверьте заявку на сайте.'
                            % (dbm.status_label(now) if now else 'не удалось прочитать', str(answer)[:200]))
    db = sqlite3.connect(ctx.db_path())
    try:
        db.execute('UPDATE requests SET status = ? WHERE id = ?', (body.status, request_id))
        db.commit()
    finally:
        db.close()
    dbm.invalidate_caches()
    text = 'Статус: %s → %s' % (dbm.status_label(old), dbm.status_label(body.status))
    if journal_ref:
        ctx.journal('undo', text, request_id, label, {'ref': journal_ref})
    else:
        ctx.journal('status', text, request_id, label, {'kind': 'status', 'request_id': request_id, 'status': old} if old else None)
    return {'ok': True, 'status': body.status, 'status_label': dbm.status_label(body.status)}


BULK_STATUS = {'state': None, 'cancel': False}


class BulkStatusIn(BaseModel):
    ids: List[int]
    status: str


def _bulk_status_worker(ids, status):
    st = BULK_STATUS['state']
    for i, rid in enumerate(ids):
        if BULK_STATUS['cancel']:
            break
        st['current'] = '№%s' % rid
        try:
            s = ctx.store()
            try:
                r = s.request(rid)
            finally:
                s.close()
            if r and r.get('status') == status:
                st['skipped'] += 1
            else:
                if r:
                    st['current'] = dbm.request_code(r) or ('№%s' % r.get('number', rid))
                request_status(rid, StatusIn(status=status))
                st['changed'] += 1
        except HTTPException as e:
            st['errors'].append('ID %s: %s' % (rid, e.detail))
        except Exception as e:  # noqa: BLE001
            st['errors'].append('ID %s: %s' % (rid, e))
        st['done'] = i + 1
    st['finished'] = True
    st['cancelled'] = BULK_STATUS['cancel']


@router.post('/api/requests/bulk_status')
def bulk_status_start(body: BulkStatusIn):
    if body.status not in dbm.STATUS_LABELS:
        raise HTTPException(400, 'Неизвестный статус')
    if BULK_STATUS['state'] and not BULK_STATUS['state']['finished']:
        raise HTTPException(409, 'Массовая смена статуса уже идёт')
    ids = list(dict.fromkeys(int(x) for x in body.ids))
    if not ids:
        raise HTTPException(400, 'Не выбрано ни одной заявки')
    BULK_STATUS['cancel'] = False
    BULK_STATUS['state'] = {'total': len(ids), 'done': 0, 'changed': 0, 'skipped': 0, 'errors': [],
                            'current': '', 'status': body.status, 'status_label': dbm.status_label(body.status),
                            'finished': False, 'cancelled': False}
    threading.Thread(target=_bulk_status_worker, args=(ids, body.status), daemon=True).start()
    return BULK_STATUS['state']


@router.get('/api/requests/bulk_status/job')
def bulk_status_job():
    return BULK_STATUS['state']


@router.post('/api/requests/bulk_status/cancel')
def bulk_status_cancel():
    BULK_STATUS['cancel'] = True
    return {'ok': True}


@router.get('/api/checks')
def get_checks():
    s = ctx.store()
    try:
        p = ctx.prefs()
        out = dbm.checks(s, p['helper_words'], p['stage_limit'])
    finally:
        s.close()
    sent = ctx._last_sent()
    for c in out:
        for i in c['items']:
            if i.get('id') in sent:
                i['sent'] = sent[i['id']]
    return out


@router.get('/api/changes')
def get_changes(base: str = ''):
    path = ctx.db_path()
    if not os.path.isfile(path):
        raise HTTPException(400, 'База ещё не загружена')
    folder = os.path.dirname(path)
    options = changesm.bases(folder)
    pick = next((b for b in options if b['id'] == base), None) or (options[0] if options else None)
    out = {'bases': [{'id': b['id'], 'label': b['label']} for b in options], 'base': pick and pick['id'],
           'items': [], 'counts': {}}
    if pick:
        out.update(changesm.diff(pick['path'], path))
        out['base'] = pick['id']
    return out


@router.post('/api/changes/seen')
def changes_seen():
    path = ctx.db_path()
    changesm.mark_seen(os.path.dirname(path), path)
    return get_changes('seen')


@router.get('/api/audience')
def audience():
    s = ctx.store()
    try:
        return dbm.audience(s, ctx.prefs()['helper_words'])
    finally:
        s.close()


@router.get('/api/analytics')
def analytics():
    s = ctx.store()
    try:
        return dbm.analytics(s)
    finally:
        s.close()


# ---------------------------------------------------------------- склейка дублей и разведение тёзок

class AliasMergeIn(BaseModel):
    keys: List[str]


class AliasIgnoreIn(BaseModel):
    keys: List[str] = []
    split_key: str = ''


class AliasSplitIn(BaseModel):
    key: str
    groups: List[List[int]]


class AliasResetIn(BaseModel):
    kind: str
    target: str = ''
    pair: List[str] = []


@router.get('/api/aliases')
def aliases_get():
    return ctx._aliases_read()


@router.post('/api/aliases/merge')
def aliases_merge(body: AliasMergeIn):
    keys = list(dict.fromkeys(k.strip() for k in body.keys if k and k.strip()))
    if len(keys) < 2:
        raise HTTPException(400, 'Нужно минимум два ключа для склейки')
    cfg = ctx.load_config()
    data = ctx._aliases_read(cfg)
    merge = data['merge']
    target = keys[0]
    seen = set()
    while target in merge and target not in seen:
        seen.add(target)
        target = merge[target]
    merged_from = []
    for k in keys[1:]:
        if k == target:
            continue
        merge[k] = target
        merged_from.append(k)
        for mk, mv in list(merge.items()):
            if mv == k:
                merge[mk] = target
    merged_set = set(merged_from) | {target}
    data['ignore'] = [p for p in data['ignore'] if not (p[0] in merged_set and p[1] in merged_set)]
    ctx._aliases_save(data, cfg)
    ctx.checkin_migrate(merged_from, target)
    dbm.invalidate_caches()
    return data


@router.post('/api/aliases/ignore')
def aliases_ignore(body: AliasIgnoreIn):
    cfg = ctx.load_config()
    data = ctx._aliases_read(cfg)
    sk = body.split_key.strip()
    if sk:
        if sk not in data['ignore_split']:
            data['ignore_split'].append(sk)
    else:
        keys = list(dict.fromkeys(k.strip() for k in body.keys if k and k.strip()))
        if len(keys) < 2:
            raise HTTPException(400, 'Укажите пару ключей для скрытия')
        existing = {tuple(sorted(p)) for p in data['ignore']}
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                pair = tuple(sorted((keys[i], keys[j])))
                if pair not in existing:
                    existing.add(pair)
                    data['ignore'].append(list(pair))
    ctx._aliases_save(data, cfg)
    dbm.invalidate_caches()
    return data


@router.post('/api/aliases/split')
def aliases_split(body: AliasSplitIn):
    key = body.key.strip()
    groups = [[int(x) for x in g] for g in body.groups if g]
    if not key or len(groups) < 2:
        raise HTTPException(400, 'Нужно минимум две группы заявок для разведения тёзок')
    cfg = ctx.load_config()
    data = ctx._aliases_read(cfg)
    mapping = {}
    for idx, grp in enumerate(groups, 1):
        for rid in grp:
            mapping[str(rid)] = str(idx)
    data['split'][key] = mapping
    data['ignore_split'] = [k for k in data['ignore_split'] if k != key]
    ctx._aliases_save(data, cfg)
    dbm.invalidate_caches()
    return data


@router.post('/api/aliases/reset')
def aliases_reset(body: AliasResetIn):
    cfg = ctx.load_config()
    data = ctx._aliases_read(cfg)
    if body.kind == 'merge':
        data['merge'].pop(body.target, None)
    elif body.kind == 'split':
        data['split'].pop(body.target, None)
    elif body.kind == 'ignore_split':
        data['ignore_split'] = [k for k in data['ignore_split'] if k != body.target]
    elif body.kind == 'ignore':
        pair = sorted(body.pair) if len(body.pair) == 2 else sorted(body.target.split('||', 1))
        data['ignore'] = [p for p in data['ignore'] if sorted(p) != pair]
    else:
        raise HTTPException(400, 'Неизвестный тип правила')
    ctx._aliases_save(data, cfg)
    dbm.invalidate_caches()
    return data
