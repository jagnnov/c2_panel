"""C2Panel — локальный веб-интерфейс для выгрузок с cosplay2.ru.

Запуск: python app.py  (откроется браузер на http://127.0.0.1:8765)
"""

import copy
import json
import mimetypes
import os
import shutil
import sys
import threading
import time
import urllib.parse
import webbrowser
from typing import List, Optional

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import c2api
import changes as changesm
import db as dbm
import export
import plan as planm
import schedule as sch
from c2api import C2Client, C2Error, parse_event

# Гарантируем корректный MIME-тип для ES-модулей и CSS (на Windows реестр иногда отдаёт .js как text/plain)
mimetypes.init()
mimetypes.add_type('application/javascript', '.js', strict=True)
mimetypes.add_type('text/css', '.css', strict=True)

if getattr(sys, 'frozen', False):  # собрано PyInstaller'ом
    APP_DIR = os.path.dirname(sys.executable)
    STATIC_DIR = os.path.join(sys._MEIPASS, 'static')  # noqa: SLF001
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    STATIC_DIR = os.path.join(APP_DIR, 'static')
DATA_DIR = os.environ.get('C2PANEL_DATA') or os.path.join(APP_DIR, 'data')
CONFIG_PATH = os.path.join(DATA_DIR, 'config.json')
PORT = int(os.environ.get('C2PANEL_PORT', '8765'))

app = FastAPI(title='C2Panel')

LOCAL_HOSTS = {'127.0.0.1:%d' % PORT, 'localhost:%d' % PORT}
LOCAL_ORIGINS = {'http://' + h for h in LOCAL_HOSTS}
WRITE_METHODS = ('POST', 'PUT', 'PATCH', 'DELETE')


@app.middleware('http')
async def local_guard(request, call_next):
    # Программа слушает только этот компьютер, но браузер может обратиться к ней с любой открытой страницы.
    # 1) Host — только наш адрес (защита от подмены DNS, «DNS rebinding»).
    if request.headers.get('host', '') not in LOCAL_HOSTS:
        return JSONResponse({'detail': 'Неизвестный адрес'}, status_code=403)
    # 2) Изменяющие запросы — только со страницы программы: свой заголовок чужая страница без
    #    разрешения CORS отправить не может, а Origin, если браузер его прислал, должен быть наш.
    if request.method in WRITE_METHODS and request.url.path.startswith('/api/'):
        origin = request.headers.get('origin')
        if request.headers.get('x-c2panel') != '1' or (origin and origin not in LOCAL_ORIGINS):
            return JSONResponse({'detail': 'Запрос отклонён: он пришёл не со страницы программы'}, status_code=403)
    response = await call_next(request)
    # интерфейс меняется вместе с программой — браузер не должен держать старые js/css
    if request.url.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'no-cache'
    return response


# ---------------------------------------------------------------- конфиг и общие хелперы

_CFG_LOCK = threading.Lock()
_CFG_CACHE = {}


def load_config():
    try:
        st = os.stat(CONFIG_PATH)
        key = (CONFIG_PATH, st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    with _CFG_LOCK:
        cached = _CFG_CACHE.get(key)
    if cached is not None:
        return copy.deepcopy(cached)
    try:
        with open(CONFIG_PATH, encoding='utf-8') as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return {}
    with _CFG_LOCK:
        _CFG_CACHE.clear()
        _CFG_CACHE[key] = cfg
    return copy.deepcopy(cfg)


def _private(path, mode=0o600):
    """Токен и анкеты — только владельцу учётной записи (на Windows chmod почти ничего не делает — не мешает)."""
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def save_config(cfg):
    os.makedirs(DATA_DIR, exist_ok=True)
    _private(DATA_DIR, 0o700)
    tmp = CONFIG_PATH + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # файл сразу закрыт для других
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    _private(tmp)
    os.replace(tmp, CONFIG_PATH)
    with _CFG_LOCK:
        _CFG_CACHE.clear()


def protect_data():
    """При запуске: закрыть для других уже существующие данные."""
    if os.path.isdir(DATA_DIR):
        _private(DATA_DIR, 0o700)
    if os.path.exists(CONFIG_PATH):
        _private(CONFIG_PATH)


def db_path(cfg=None):
    cfg = cfg or load_config()
    if not cfg.get('event'):
        raise HTTPException(400, 'Сначала укажите мероприятие и токен на вкладке «Подключение».')
    return os.path.join(DATA_DIR, cfg['event'], 'c2.db')


def client(cfg=None):
    cfg = cfg or load_config()
    if not (cfg.get('event') and cfg.get('api_key') and cfg.get('api_secret')):
        raise HTTPException(400, 'Сначала укажите мероприятие и токен на вкладке «Подключение».')
    c2api.set_route(cfg.get('net_route', 'auto'))
    return C2Client(cfg['event'], cfg['api_key'], cfg['api_secret'])


def load_plan(cfg=None):
    cfg = cfg or load_config()
    return planm.load(DATA_DIR, cfg['event']) if cfg.get('event') else None


ALIASES_LOCK = threading.Lock()
NOTES_LOCK = threading.Lock()


def _aliases_path(cfg=None):
    cfg = cfg or load_config()
    return os.path.join(DATA_DIR, cfg['event'], 'aliases.json')


def _aliases_read(cfg=None):
    cfg = cfg or load_config()
    empty = {'merge': {}, 'ignore': [], 'split': {}, 'ignore_split': []}
    if not cfg.get('event'):
        return empty
    try:
        with open(_aliases_path(cfg), encoding='utf-8') as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return empty
    if not isinstance(raw, dict):
        return empty
    return {
        'merge': dict(raw.get('merge') or {}),
        'ignore': [list(p) for p in (raw.get('ignore') or []) if isinstance(p, (list, tuple)) and len(p) == 2],
        'split': {str(k): dict(v) for k, v in (raw.get('split') or {}).items() if isinstance(v, dict)},
        'ignore_split': list(dict.fromkeys(str(k) for k in (raw.get('ignore_split') or []) if k)),
    }


def _aliases_save(data, cfg=None):
    cfg = cfg or load_config()
    path = _aliases_path(cfg)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with ALIASES_LOCK:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def _notes_path(cfg=None):
    cfg = cfg or load_config()
    return os.path.join(DATA_DIR, cfg['event'], 'заметки.json')


def _notes_read(cfg=None):
    cfg = cfg or load_config()
    if not cfg.get('event'):
        return {}
    try:
        with open(_notes_path(cfg), encoding='utf-8') as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        txt = str(v or '').strip()
        if not txt:
            continue
        out[int(k) if str(k).isdigit() else k] = txt
    return out


def _notes_save(notes, cfg=None):
    cfg = cfg or load_config()
    path = _notes_path(cfg)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    clean = {str(k): str(v).strip() for k, v in notes.items() if str(v or '').strip()}
    tmp = path + '.tmp'
    with NOTES_LOCK:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def store():
    cfg = load_config()
    try:
        s = dbm.Store(db_path(cfg))
    except FileNotFoundError as e:
        raise HTTPException(400, str(e))
    s.young_age = prefs(cfg)['young_age']  # Настройки → Правила
    s.aliases = _aliases_read(cfg)
    s.notes = _notes_read(cfg)
    p = load_plan(cfg)
    if p:
        s.numbering = planm.numbering(p)
        s.withdrawn = planm.withdrawn(p)
    return s


def default_media_dir(event):
    return os.path.join(os.path.expanduser('~'), 'Downloads', 'C2Panel', event or 'event')


def _media_target(cfg=None):
    cfg = cfg or load_config()
    return os.path.expanduser(cfg.get('media_dir') or default_media_dir(cfg.get('event')))


class Filter(BaseModel):
    topics: List[int] = []
    statuses: List[str] = []
    q: str = ''


def _req_row(r, titles=None, notes=None):
    return {'form_title': (titles or {}).get(r['id'], '') if not r['voting_title'] else '',
            'seq': r.get('seq', ''), 'plan_time': r.get('plan_time', ''), 'minor': r.get('minor', False),
            'id': r['id'], 'code': dbm.request_code(r), 'number': r['number'], 'title': r['voting_title'] or '',
            'nom': r['nom'] or '', 'topic_id': r['topic_id'], 'status': r['status'], 'status_label': r['status_label'],
            'user': r['user_title'] or '', 'update_time': r['update_time'], 'scene': dbm.is_scene(r),
            'note': (notes or {}).get(r['id'], '')}


def file_response(rows, fmt, name, group_by=None):
    stamp = time.strftime('%Y-%m-%d')
    if fmt == 'csv':
        data, ext, mime = export.to_csv(rows), 'csv', 'text/csv'
    else:
        data, ext = export.to_xlsx(rows, name, group_by), 'xlsx'
        mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    fn = '%s %s.%s' % (name, stamp, ext)
    return Response(data, media_type=mime, headers={
        'Content-Disposition': "attachment; filename*=UTF-8''%s" % urllib.parse.quote(fn)})


@app.exception_handler(C2Error)
def c2_error(_, exc):
    return JSONResponse({'detail': str(exc)}, status_code=502)


# ---------------------------------------------------------------- настройки и подключение

class ConfigIn(BaseModel):
    event: str
    api_key: str = ''
    api_secret: str = ''
    media_dir: str = ''


def _mask(s):
    return (s[:10] + '…' + s[-4:]) if s and len(s) > 16 else ('••••' if s else '')


def _ensure_profiles(cfg):
    profs = cfg.setdefault('profiles', {})
    if not isinstance(profs, dict):
        profs = cfg['profiles'] = {}
    ev = cfg.get('event')
    if ev and ev not in profs:
        profs[ev] = {
            'event': ev,
            'api_key': cfg.get('api_key', ''),
            'api_secret': cfg.get('api_secret', ''),
            'media_dir': cfg.get('media_dir', ''),
        }
    return profs


def _event_db_info(ev):
    path = os.path.join(DATA_DIR, ev, 'c2.db')
    if not ev or not os.path.isfile(path):
        return None
    s = dbm.Store(path)
    try:
        return {'at': s.setting('_synced_at'), 'title': s.setting('title') or s.setting('name')}
    finally:
        s.close()


def _profile_public(ev, p, active_ev):
    info = _event_db_info(ev)
    return {
        'event': ev,
        'url': 'https://%s.cosplay2.ru' % ev,
        'title': (info or {}).get('title') or p.get('title') or '',
        'synced_at': (info or {}).get('at'),
        'active': ev == active_ev,
        'has_token': bool(p.get('api_key') and p.get('api_secret')),
        'api_key_masked': _mask(p.get('api_key')),
    }


def _apply_profile(cfg, ev):
    profs = _ensure_profiles(cfg)
    p = profs[ev]
    cfg['event'] = ev
    if p.get('api_key'):
        cfg['api_key'] = p['api_key']
    else:
        cfg.pop('api_key', None)
    if p.get('api_secret'):
        cfg['api_secret'] = p['api_secret']
    else:
        cfg.pop('api_secret', None)
    if p.get('media_dir'):
        cfg['media_dir'] = p['media_dir']
    else:
        cfg.pop('media_dir', None)


@app.get('/api/config')
def get_config():
    cfg = load_config()
    ev = cfg.get('event', '')
    profs = _ensure_profiles(cfg)
    synced = _event_db_info(ev) if ev else None
    profiles = [_profile_public(k, v, ev) for k, v in profs.items() if k]
    profiles.sort(key=lambda x: (not x['active'], x['event']))
    return {
        'event': ev,
        'url': 'https://%s.cosplay2.ru' % ev if ev else '',
        'api_key_masked': _mask(cfg.get('api_key')),
        'has_token': bool(cfg.get('api_key') and cfg.get('api_secret')),
        'media_dir': cfg.get('media_dir') or default_media_dir(ev),
        'templates': cfg.get('templates') or [],
        'synced': synced,
        'profiles': profiles,
        'data_dir': DATA_DIR,
    }


@app.post('/api/config')
def set_config(body: ConfigIn):
    cfg = load_config()
    profs = _ensure_profiles(cfg)
    ev = parse_event(body.event)
    prev_ev = cfg.get('event')
    if prev_ev and prev_ev in profs:
        profs[prev_ev].update({
            'event': prev_ev,
            'api_key': cfg.get('api_key', profs[prev_ev].get('api_key', '')),
            'api_secret': cfg.get('api_secret', profs[prev_ev].get('api_secret', '')),
            'media_dir': cfg.get('media_dir', profs[prev_ev].get('media_dir', '')),
        })
    prof = dict(profs.get(ev) or {'event': ev})
    if body.api_key.strip():
        prof['api_key'] = body.api_key.strip()
    if body.api_secret.strip():
        prof['api_secret'] = body.api_secret.strip()
    if body.media_dir.strip():
        prof['media_dir'] = body.media_dir.strip()
    profs[ev] = prof
    _apply_profile(cfg, ev)
    save_config(cfg)
    if ev != prev_ev:
        dbm.invalidate_caches()
        SYNC.update(running=False, message='', error=None, result=None, last_ok=None, fails=0, last_fail=None, last_full=None)
    return get_config()


def _assert_idle(wait_sync=False):
    if wait_sync:
        for _ in range(180):
            if not SYNC['running']:
                break
            time.sleep(0.5)
    if SYNC['running']:
        raise HTTPException(409, 'Сейчас идёт обновление данных — дождитесь окончания')
    if JOB['job'] and not JOB['job'].snapshot()['finished']:
        raise HTTPException(409, 'Сейчас идёт скачивание медиа — дождитесь конца или остановите его')
    if BCAST['state'] and not BCAST['state']['finished']:
        raise HTTPException(409, 'Сейчас идёт рассылка — дождитесь конца')
    if CARDJOB['state'] and not CARDJOB['state']['finished']:
        raise HTTPException(409, 'Сейчас идёт заполнение карточек — дождитесь конца')
    if BULK_STATUS['state'] and not BULK_STATUS['state']['finished']:
        raise HTTPException(409, 'Сейчас идёт смена статусов — дождитесь конца')


class ProfileIn(BaseModel):
    event: str


class ProfileDeleteIn(BaseModel):
    event: str = ''


@app.post('/api/profiles/switch')
def switch_profile(body: ProfileIn):
    """Переключиться на другое сохранённое мероприятие без удаления данных текущего."""
    _assert_idle(wait_sync=False)
    cfg = load_config()
    profs = _ensure_profiles(cfg)
    ev = parse_event(body.event)
    if ev not in profs:
        raise HTTPException(404, 'Профиль мероприятия «%s» не найден' % ev)
    _apply_profile(cfg, ev)
    save_config(cfg)
    dbm.invalidate_caches()
    SYNC.update(running=False, message='', error=None, result=None, last_ok=None, fails=0, last_fail=None, last_full=None)
    return get_config()


def _delete_event_data(ev, cfg):
    if ev:
        folder = os.path.join(DATA_DIR, ev)
        for name in ('c2.db', 'c2.db.tmp', 'plan.json', changesm.SEEN, sch.DRAFT, 'заметки.json', 'aliases.json'):
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                os.remove(path)
        shutil.rmtree(os.path.join(folder, 'backups'), ignore_errors=True)
        shutil.rmtree(os.path.join(folder, FILE_CACHE), ignore_errors=True)
    profs = _ensure_profiles(cfg)
    profs.pop(ev, None)
    if ev == cfg.get('event'):
        if profs:
            nxt = sorted(profs.keys())[0]
            _apply_profile(cfg, nxt)
        else:
            for k in ('event', 'api_key', 'api_secret', 'media_dir'):
                cfg.pop(k, None)
    save_config(cfg)
    dbm.invalidate_caches()
    SYNC.update(running=False, message='', error=None, result=None, last_ok=None, fails=0, last_fail=None, last_full=None)


@app.post('/api/profiles/delete')
def delete_profile(body: ProfileDeleteIn):
    """Удалить профиль и локальную базу указанного (или текущего) мероприятия с компьютера."""
    _assert_idle(wait_sync=True)
    cfg = load_config()
    ev = parse_event(body.event) if body.event.strip() else cfg.get('event')
    if not ev:
        return {'ok': True, 'config': get_config()}
    _delete_event_data(ev, cfg)
    return {'ok': True, 'config': get_config()}


@app.post('/api/test')
def test_connection():
    s = client().settings()
    ev = s.get('event', s) if isinstance(s, dict) else {}
    return {'ok': True, 'title': ev.get('title') or ev.get('name') or ev.get('subdomain')}


class TemplatesIn(BaseModel):
    templates: list


@app.post('/api/templates')
def set_templates(body: TemplatesIn):
    cfg = load_config()
    cfg['templates'] = body.templates
    save_config(cfg)
    return {'ok': True}


def prefs(cfg=None):
    cfg = cfg or load_config()
    words = tuple(w.strip().lower() for w in (cfg.get('helper_words') or 'помощ').split(',') if w.strip()) or ('помощ',)
    return {'helper_words': words, 'stage_limit': int(cfg.get('stage_limit') or 2),
            'young_age': int(cfg.get('young_age') or 16),
            'auto_sync_min': int(cfg.get('auto_sync_min', 15) or 0), 'net_route': cfg.get('net_route', 'auto'),
            'offline': bool(cfg.get('offline', False))}


class PrefsIn(BaseModel):
    helper_words: str = 'помощ'
    stage_limit: int = 2
    young_age: int = 16
    auto_sync_min: int = 15
    net_route: str = 'auto'
    offline: bool = False


@app.get('/api/prefs')
def get_prefs():
    p = prefs()
    return dict(c2api.route_state(), helper_words=', '.join(p['helper_words']), stage_limit=p['stage_limit'],
                young_age=p['young_age'], auto_sync_min=p['auto_sync_min'], net_route=p['net_route'],
                offline=p['offline'])


@app.post('/api/prefs')
def set_prefs(body: PrefsIn):
    cfg = load_config()
    cfg['helper_words'] = body.helper_words
    cfg['stage_limit'] = max(1, body.stage_limit)
    cfg['young_age'] = min(max(1, body.young_age), 30)
    cfg['auto_sync_min'] = body.auto_sync_min if body.auto_sync_min in (0, 5, 15, 30, 60) else 15
    cfg['net_route'] = body.net_route if body.net_route in ('auto', 'proxy', 'direct') else 'auto'
    cfg['offline'] = bool(body.offline)
    c2api.set_route(cfg['net_route'])
    save_config(cfg)
    return get_prefs()


# ---------------------------------------------------------------- синхронизация

SYNC = {'running': False, 'message': '', 'error': None, 'result': None, 'finished_at': None, 'plan_note': None,
        'version': 0, 'last_ok': None, 'auto': False, 'fails': 0, 'last_fail': None, 'next_auto': None}

RETRY_FIRST_MIN, RETRY_MAX_MIN = 2, 60  # после ошибки: 2, 4, 8, 16, 32, 60, 60… минут
FULL_SYNC_MIN = 60  # автообновление качает ответы анкет целиком не реже раза в час


def _next_auto(cfg=None):
    """Когда фоновое обновление пойдёт в следующий раз (unix time) или None, если выключено."""
    cfg = cfg or load_config()
    if cfg.get('offline'):
        return None
    minutes = int(cfg.get('auto_sync_min', 15) or 0)
    if not minutes or not (cfg.get('event') and cfg.get('api_key') and cfg.get('api_secret')):
        return None
    if SYNC['fails']:
        wait = min(RETRY_FIRST_MIN * 2 ** (SYNC['fails'] - 1), RETRY_MAX_MIN)
        return SYNC['last_fail'] + wait * 60
    last = SYNC['last_ok']
    if last is None and os.path.isfile(db_path(cfg)):
        last = SYNC['last_ok'] = os.path.getmtime(db_path(cfg))
    return (last or 0) + minutes * 60


def _sync_worker(c, path, auto=False):
    try:
        light = auto and SYNC.get('last_full') and time.time() - SYNC['last_full'] < FULL_SYNC_MIN * 60
        SYNC['result'] = dbm.sync(c, path, progress=lambda m: SYNC.update(message=m), light=bool(light))
        if not SYNC['result'].get('values_reused'):
            SYNC['last_full'] = time.time()
        if not os.path.isfile(os.path.join(os.path.dirname(path), changesm.SEEN)):
            changesm.mark_seen(os.path.dirname(path), path)
        p = planm.load(DATA_DIR, c.event)
        SYNC['plan_note'] = None
        if not p or p.get('source') == 'site':
            SYNC['message'] = 'Расписание…'
            try:
                tree = _plan_from_site(c, path, p)
                p = None
                try:
                    _sched_follow_site(c, tree)
                except Exception:  # noqa: BLE001
                    pass
            except Exception as e:  # noqa: BLE001
                SYNC['plan_note'] = 'Расписание с сайта не загрузилось: %s' % e
        if p:
            s = dbm.Store(path)
            try:
                rows = planm.link(p['rows'], s, p.get('start', 1), p.get('pad', 3))
                planm.renumber_plan(p, rows)
                planm.resave(DATA_DIR, c.event, p, rows)
            finally:
                s.close()
        SYNC['message'] = 'Готово'
        SYNC['version'] += 1
        SYNC['last_ok'] = time.time()
        SYNC['fails'] = 0
    except Exception as e:  # noqa: BLE001
        SYNC['error'] = str(e)
        SYNC['fails'] += 1
        SYNC['last_fail'] = time.time()
    finally:
        SYNC['running'] = False
        SYNC['finished_at'] = time.strftime('%H:%M:%S')


class SyncIn(BaseModel):
    force: bool = False


@app.post('/api/sync')
def start_sync(body: Optional[SyncIn] = None, auto: bool = False, force: bool = False):
    if SYNC['running']:
        return SYNC
    cfg = load_config()
    if prefs(cfg)['offline'] and not (force or (body and body.force)):
        raise HTTPException(503, 'Включён оффлайн-режим — синхронизация с сайтом отключена (Настройки → Сеть и оффлайн)')
    c, path = client(cfg), db_path(cfg)
    SYNC.update(running=True, message='Подключаюсь…', error=None, result=None, auto=auto)
    threading.Thread(target=_sync_worker, args=(c, path, auto), daemon=True).start()
    return SYNC


def _auto_sync_loop():
    """Пока программа запущена, обновляем базу каждые N минут (Настройки → Автообновление)."""
    while True:
        time.sleep(30)
        try:
            if SYNC['running']:
                continue
            due = _next_auto()
            if due is not None and time.time() >= due:
                start_sync(auto=True)
        except Exception:  # noqa: BLE001
            pass


threading.Thread(target=_auto_sync_loop, daemon=True).start()


@app.post('/api/logout')
def logout():
    """Удаление текущего мероприятия с компьютера: забываем токен и удаляем локальную базу (скачанные медиафайлы не трогаем)."""
    _assert_idle(wait_sync=True)
    cfg = load_config()
    ev = cfg.get('event')
    _delete_event_data(ev, cfg)
    return {'ok': True}


@app.get('/api/sync')
def sync_status():
    try:
        SYNC['next_auto'] = _next_auto()
    except Exception:  # noqa: BLE001
        SYNC['next_auto'] = None
    return SYNC


# ---------------------------------------------------------------- журнал действий на сайте

JOURNAL_LOCK = threading.Lock()


def _journal_path(cfg=None):
    cfg = cfg or load_config()
    return os.path.join(DATA_DIR, cfg['event'], 'журнал.jsonl')


def binascii_id():
    return os.urandom(6).hex()


def journal(action, text, request_id=None, label='', undo=None, cfg=None):
    """action: status / comment / broadcast / number / cards / schedule / rollback / undo."""
    try:
        entry = {'id': binascii_id(), 'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'action': action, 'text': text,
                 'request_id': request_id, 'label': label, 'undo': undo}
        with JOURNAL_LOCK, open(_journal_path(cfg), 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')
        return entry['id']
    except Exception:  # noqa: BLE001
        return None


def _journal_read(cfg=None):
    try:
        with open(_journal_path(cfg), encoding='utf-8') as f:
            rows = [json.loads(line) for line in f if line.strip()]
    except (OSError, ValueError):
        return []
    undone = {r['undo']['ref'] for r in rows if r.get('action') == 'undo' and (r.get('undo') or {}).get('ref')}
    for r in rows:
        r['undone'] = r['id'] in undone
    return rows


@app.get('/api/journal')
def journal_get(limit: int = 300):
    rows = _journal_read()
    return {'rows': list(reversed(rows))[:max(1, min(limit, 5000))], 'total': len(rows)}


class JournalUndo(BaseModel):
    id: str


@app.post('/api/journal/undo')
def journal_undo(body: JournalUndo):
    """Отменить действие из журнала: вернуть статус, убрать присвоенный номер/карточку, откатить расписание."""
    cfg = load_config()
    entry = next((r for r in _journal_read(cfg) if r['id'] == body.id), None)
    if not entry or not entry.get('undo'):
        raise HTTPException(400, 'Это действие отменить нельзя')
    if entry.get('undone'):
        raise HTTPException(400, 'Это действие уже отменено')
    u = entry['undo']
    if u['kind'] == 'status':
        request_status(u['request_id'], StatusIn(status=u['status']), journal_ref=entry['id'])
    elif u['kind'] == 'number':
        c = client(cfg)
        c.set_voting_number(u['request_id'], u.get('value') or '')
        _set_local_number(u['request_id'], int(u['value']) if str(u.get('value') or '').isdigit() else None)
        journal('undo', 'Номер карточки возвращён: %s' % (u.get('value') or 'без номера'), u['request_id'],
                entry.get('label', ''), {'ref': entry['id']}, cfg)
    elif u['kind'] == 'cards':
        cleared, kept = _cards_clear(client(cfg), {'id': u['request_id'], 'fields': u['fields'], 'prev': u.get('prev') or {}})
        if not cleared:
            raise HTTPException(400, 'На сайте уже другие значения — отменять нечего')
        text = 'Возвращено: %s' % ', '.join(FIELD_TITLES.get(x, x).lower() for x in cleared)
        if kept:
            text += ' (не тронуто, изменено после: %s)' % ', '.join(FIELD_TITLES.get(x, x).lower() for x in kept)
        journal('undo', text, u['request_id'], entry.get('label', ''), {'ref': entry['id']}, cfg)
    elif u['kind'] == 'schedule':
        schedule_rollback(SchedRollback(name=u['backup']), journal_ref=entry['id'])
    else:
        raise HTTPException(400, 'Это действие отменить нельзя')
    return journal_get()


# ---------------------------------------------------------------- подключение роутеров и совместимость

# При прямом запуске (`python app.py`, start-mac.command, PyInstaller) модуль загружается как '__main__'.
# Регистрируем его под именем 'app', чтобы `import app as ctx` в routes/* брал тот же самый модуль, а не грузил копию.
if __name__ == '__main__':
    sys.modules.setdefault('app', sys.modules[__name__])

from routes import broadcast as broadcast_r  # noqa: E402
from routes import cards as cards_r  # noqa: E402
from routes import checkin as checkin_r  # noqa: E402
from routes import lists_print as lists_print_r  # noqa: E402
from routes import media_tracks as media_tracks_r  # noqa: E402
from routes import requests as requests_r  # noqa: E402
from routes import schedule as schedule_r  # noqa: E402
from routes import system as system_r  # noqa: E402

for _mod in (requests_r, cards_r, checkin_r, broadcast_r, lists_print_r, schedule_r, media_tracks_r, system_r):
    app.include_router(_mod.router)

# Реэкспорт символов, на которые опираются роутеры и автотесты
FILE_CACHE = requests_r.FILE_CACHE
FILE_CACHE_MB = requests_r.FILE_CACHE_MB
_MANIFEST = requests_r._MANIFEST  # noqa: SLF001
_media_copy = requests_r._media_copy  # noqa: SLF001
_cache_prune = requests_r._cache_prune  # noqa: SLF001
request_status = requests_r.request_status
StatusIn = requests_r.StatusIn
BULK_STATUS = requests_r.BULK_STATUS

CARDJOB = cards_r.CARDJOB
FIELD_TITLES = cards_r.FIELD_TITLES
_set_local_card = cards_r._set_local_card  # noqa: SLF001
_set_local_number = cards_r._set_local_number  # noqa: SLF001
_fresh_requests = cards_r._fresh_requests  # noqa: SLF001
_cards_fill = cards_r._cards_fill  # noqa: SLF001
_cards_clear = cards_r._cards_clear  # noqa: SLF001

CheckinIn = checkin_r.CheckinIn
checkin_mark = checkin_r.checkin_mark
checkin_marks = checkin_r.checkin_marks
checkin_migrate = checkin_r.checkin_migrate
_checkin_read = checkin_r._checkin_read  # noqa: SLF001

BCAST = broadcast_r.BCAST
_last_sent = broadcast_r._last_sent  # noqa: SLF001

_plan_from_site = lists_print_r._plan_from_site  # noqa: SLF001

SchedRollback = schedule_r.SchedRollback
schedule_rollback = schedule_r.schedule_rollback
_sched_follow_site = schedule_r._sched_follow_site  # noqa: SLF001

JOB = media_tracks_r.JOB

PathIn = system_r.PathIn
MkdirIn = system_r.MkdirIn
list_dirs = system_r.list_dirs
make_dir = system_r.make_dir


@app.get('/')
def index():
    return FileResponse(os.path.join(STATIC_DIR, 'index.html'), headers={'Cache-Control': 'no-store'})


app.mount('/static', StaticFiles(directory=STATIC_DIR), name='static')


if __name__ == '__main__':
    url = 'http://127.0.0.1:%d' % PORT
    if '--no-browser' not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    protect_data()
    print('C2Panel запущен: %s  (закройте это окно, чтобы остановить)' % url)
    uvicorn.run(app, host='127.0.0.1', port=PORT, log_level='warning')
