"""Скачивание и переименование медиафайлов, проверка фонограмм и плейлист."""

import json
import os
from typing import List

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import app as ctx
import media
import tracks as tracksm

router = APIRouter()


class MediaQuery(ctx.Filter):
    fields: List[str] = []
    folder_tpl: str = media.DEFAULT_FOLDER
    name_tpl: str = media.DEFAULT_NAME


class MediaDownload(MediaQuery):
    keys: List[str] = []
    target: str = ''
    force: bool = False


def _media_items(q: MediaQuery):
    s = ctx.store()
    try:
        items = media.collect_files(s, ctx.client(), q.topics or None, q.statuses or None, q.fields or None, q.q)
    finally:
        s.close()
    root = os.path.expanduser(getattr(q, 'target', '') or '') or ctx._media_target()
    return media.plan_paths(items, q.folder_tpl, q.name_tpl, len(os.path.abspath(root)))


@router.get('/api/media/placeholders')
def placeholders():
    return {'placeholders': media.PLACEHOLDERS, 'folder': media.DEFAULT_FOLDER, 'name': media.DEFAULT_NAME}


@router.post('/api/media/preview')
def media_preview(q: MediaQuery):
    """Несколько примеров имён — для подсказки под шаблоном."""
    items = _media_items(q)
    seen, out = set(), []
    for it in items:  # по одному примеру с каждого поля, чтобы показать разницу
        if it['field'] not in seen or len(out) < 2:
            seen.add(it['field'])
            out.append({'rel': it['rel'], 'field': it['field'], 'kind': it['kind']})
        if len(out) >= 4:
            break
    adjusted = [it for it in items if it.get('adjusted')]
    return {'examples': out, 'total': len(items), 'adjusted': len(adjusted),
            'adjusted_examples': [{'rel': it['rel'], 'why': it['adjusted']} for it in adjusted[:3]]}


@router.post('/api/media/list')
def media_list(q: MediaQuery):
    items = _media_items(q)
    target = ctx._media_target()
    manifest = {}
    try:
        with open(os.path.join(target, media.MANIFEST), encoding='utf-8') as f:
            manifest = json.load(f)
    except (OSError, ValueError):
        pass
    out = []
    for it in items:
        prev = manifest.get(it['key'])
        state = 'new'
        if prev:
            exists = all(os.path.isfile(os.path.join(target, *r.split('/'))) for r in media.files_of(prev))
            if not exists:
                state = 'new'
            elif prev.get('update_time') != it['update_time']:
                state = 'updated'
            elif (media.base_of(prev) if it['kind'] == 'link' else prev['rel']) != it['rel']:
                state = 'rename'
            else:
                state = 'done'
        out.append({k: it[k] for k in ('key', 'request_id', 'topic_id', 'field', 'kind', 'url', 'rel', 'page')}
                   | {'code': it['vars']['code'], 'num': it['vars']['num'], 'title': it['vars']['title'],
                      'nom': it['vars']['nom'], 'state': state})
    return {'items': out, 'target': target}


JOB = {'job': None}


@router.post('/api/media/download')
def media_download(q: MediaDownload):
    if JOB['job'] and not JOB['job'].snapshot()['finished']:
        raise HTTPException(409, 'Скачивание уже идёт')
    items = _media_items(q)
    if q.keys:
        keys = set(q.keys)
        items = [it for it in items if it['key'] in keys]
    if not items:
        raise HTTPException(400, 'Не выбрано ни одного файла')
    cfg = ctx.load_config()
    target = q.target.strip() or cfg.get('media_dir') or ctx.default_media_dir(cfg.get('event'))
    if q.target.strip() and q.target.strip() != cfg.get('media_dir'):
        cfg['media_dir'] = q.target.strip()
        ev = cfg.get('event')
        if ev:
            profs = ctx._ensure_profiles(cfg)
            profs.setdefault(ev, {'event': ev})['media_dir'] = cfg['media_dir']
        ctx.save_config(cfg)
    cache_dir = os.path.join(ctx.DATA_DIR, cfg['event'], ctx.FILE_CACHE) if cfg.get('event') else None
    JOB['job'] = media.DownloadJob(ctx.client(cfg), items, os.path.expanduser(target), force=q.force, cache_dir=cache_dir).start()
    return JOB['job'].snapshot()


@router.get('/api/media/job')
def media_job():
    return JOB['job'].snapshot() if JOB['job'] else None


@router.get('/api/media/failed')
def media_failed():
    """Что не скачалось в последний раз — ссылки и имена, под которыми файлы положить вручную."""
    if not JOB['job'] or not JOB['job'].failed:
        raise HTTPException(404, 'В последнем скачивании ошибок не было')
    ev = ctx.load_config().get('event', '')
    return ctx.file_response(JOB['job'].failed_rows(), 'xlsx', ('%s Скачать вручную' % ev).strip())


@router.post('/api/media/cancel')
def media_cancel():
    if JOB['job']:
        JOB['job'].cancel()
    return {'ok': True}


# ---------------------------------------------------------------- проверка фонограмм

class TracksQuery(BaseModel):
    statuses: List[str] = ['approved']
    tolerance: int = 15
    format: str = 'xlsx'


class TracksDownload(TracksQuery):
    folder_tpl: str = media.DEFAULT_FOLDER
    name_tpl: str = media.DEFAULT_NAME


def _tracks(q):
    s = ctx.store()
    try:
        return tracksm.report(s, ctx.client(), ctx._media_target(), q.statuses or None, max(0, q.tolerance))
    finally:
        s.close()


@router.post('/api/tracks/report')
def tracks_report(q: TracksQuery):
    return _tracks(q)


@router.post('/api/tracks/export')
def tracks_export(q: TracksQuery):
    ev = ctx.load_config().get('event', '')
    return ctx.file_response(tracksm.table(_tracks(q)), q.format, ('%s Фонограммы' % ev).strip())


@router.post('/api/tracks/playlist')
def tracks_playlist(q: TracksQuery):
    rep = _tracks(q)
    if not os.path.isdir(rep['target']):
        raise HTTPException(400, 'Папка медиа ещё не создана — сначала скачайте фонограммы')
    path, n = tracksm.write_playlist(rep)
    if not n:
        raise HTTPException(400, 'Ни одной скачанной фонограммы — сначала скачайте их')
    return {'path': path, 'n': n}


@router.get('/api/tracks/file')
def tracks_file(rel: str):
    """Отдать уже скачанный аудио/видеофайл из папки медиа для прослушивания в браузере."""
    target = os.path.realpath(ctx._media_target())
    parts = [p for p in (rel or '').replace('\\', '/').split('/') if p]
    if not parts or any(p in ('.', '..') for p in parts):
        raise HTTPException(400, 'Некорректный путь к файлу')
    full = os.path.realpath(os.path.join(target, *parts))
    try:
        inside = os.path.normcase(os.path.commonpath([target, full])) == os.path.normcase(target)
    except ValueError:
        inside = False
    if not inside:
        raise HTTPException(403, 'Доступ запрещён')
    if not os.path.isfile(full):
        raise HTTPException(404, 'Файл не найден на диске')
    return FileResponse(full, headers={'Cache-Control': 'no-cache'})


@router.post('/api/tracks/download')
def tracks_download(q: TracksDownload):
    """Докачать треки, которых нет в папке или которые устарели, — с текущими шаблонами имён из «Медиа»."""
    if JOB['job'] and not JOB['job'].snapshot()['finished']:
        raise HTTPException(409, 'Скачивание уже идёт')
    keys = {t['key'] for r in _tracks(q)['rows'] for t in r['tracks'] if t['state'] in ('missing', 'outdated')}
    items = [it for it in _media_items(MediaQuery(statuses=q.statuses, folder_tpl=q.folder_tpl, name_tpl=q.name_tpl))
             if it['key'] in keys]
    if not items:
        raise HTTPException(400, 'Все фонограммы уже скачаны')
    cfg = ctx.load_config()
    cache_dir = os.path.join(ctx.DATA_DIR, cfg['event'], ctx.FILE_CACHE) if cfg.get('event') else None
    JOB['job'] = media.DownloadJob(ctx.client(cfg), items, ctx._media_target(cfg), cache_dir=cache_dir).start()
    return JOB['job'].snapshot()
