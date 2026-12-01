"""Системные действия: выбор папки, встроенный файловый браузер и открытие папки в ОС."""

import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import app as ctx
import media

router = APIRouter()

PICK_SCRIPT = '''
import tkinter as tk
from tkinter import filedialog
import sys
r = tk.Tk(); r.withdraw()
try: r.attributes('-topmost', True)
except Exception: pass
p = filedialog.askdirectory(initialdir=sys.argv[1] if len(sys.argv) > 1 else None, title="Папка для медиафайлов")
sys.stdout.write(p or "")
'''


class PathIn(BaseModel):
    path: str = ''


def _pick_tk(init):
    if getattr(sys, 'frozen', False):
        raise RuntimeError('в собранной программе нет tkinter')
    out = subprocess.run([sys.executable, '-c', PICK_SCRIPT, init], capture_output=True, timeout=600)
    if out.returncode != 0:
        err = out.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise RuntimeError(err[-1] if err else 'tkinter недоступен')
    return out.stdout.decode('utf-8', 'replace').strip()


@router.post('/api/pick-folder')
def pick_folder(body: PathIn):
    """Системный диалог выбора папки. На Windows и там, где диалог не открывается, программа
    показывает свой выбор папки (/api/dirs): системный диалог на Windows открывался не у всех."""
    if sys.platform == 'win32':
        return {'path': '', 'inapp': True}
    init = body.path if os.path.isdir(os.path.expanduser(body.path)) else os.path.expanduser('~')
    try:
        path = _pick_tk(init)
    except Exception:  # noqa: BLE001
        return {'path': '', 'inapp': True}
    return {'path': os.path.normpath(path) if path else ''}


def _roots():
    """Корни для выбора папки: диски на Windows, «/» на остальных — и привычные папки пользователя."""
    if sys.platform == 'win32':
        roots = [{'name': '%s:' % c, 'path': '%s:\\' % c} for c in 'CDEFGHIJKLMNOPQRSTUVWXYZ' if os.path.isdir('%s:\\' % c)]
    else:
        roots = [{'name': '/', 'path': '/'}]
    home = os.path.expanduser('~')
    places = [{'name': 'Домашняя папка', 'path': home}]
    for sub, name in (('Desktop', 'Рабочий стол'), ('Documents', 'Документы'), ('Downloads', 'Загрузки'), ('Music', 'Музыка')):
        p = os.path.join(home, sub)
        if os.path.isdir(p):
            places.append({'name': name, 'path': p})
    return roots, places


def _is_dir(entry):
    try:
        return entry.is_dir()
    except OSError:
        return False


@router.post('/api/dirs')
def list_dirs(body: PathIn):
    """Папки внутри path — для выбора папки прямо в программе (системный диалог на Windows открывается не везде)."""
    path = os.path.expanduser(body.path or '~')
    while path and not os.path.isdir(path):  # несуществующая папка — показываем ближайшую существующую выше
        up = os.path.dirname(path.rstrip('\\/'))
        if up == path:
            break
        path = up
    if not os.path.isdir(path):
        path = os.path.expanduser('~')
    path = os.path.abspath(path)
    try:
        dirs = sorted((e.name for e in os.scandir(path)
                       if not e.name.startswith(('.', '$')) and _is_dir(e)), key=str.lower)
    except OSError as e:
        raise HTTPException(400, 'Нет доступа к папке %s (%s)' % (path, e.strerror or e))
    parent = os.path.dirname(path.rstrip('\\/')) if path.rstrip('\\/') else ''
    if parent == path or (sys.platform == 'win32' and len(path) <= 3):
        parent = ''
    roots, places = _roots()
    return {'path': path, 'parent': parent, 'dirs': dirs, 'roots': roots, 'places': places, 'sep': os.sep}


class MkdirIn(BaseModel):
    path: str
    name: str


@router.post('/api/dirs/mkdir')
def make_dir(body: MkdirIn):
    name = body.name.strip()
    if not name or name in ('.', '..') or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith(('.', ' ')):
        raise HTTPException(400, 'Недопустимое имя папки: нельзя символы < > : " / \\ | ? * и точку или пробел в конце')
    if media.RESERVED.match(name.split('.')[0].strip()):
        raise HTTPException(400, 'Это имя зарезервировано в Windows')
    path = os.path.join(os.path.expanduser(body.path), name)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as e:
        raise HTTPException(400, 'Не удалось создать папку (%s)' % (e.strerror or e))
    return {'path': os.path.abspath(path)}


@router.post('/api/open-folder')
def open_folder(body: PathIn):
    path = os.path.expanduser(body.path)
    os.makedirs(path, exist_ok=True)
    if sys.platform == 'win32':
        os.startfile(path)  # noqa: S606
    elif sys.platform == 'darwin':
        subprocess.Popen(['open', path])
    else:
        subprocess.Popen(['xdg-open', path])
    return {'ok': True}


@router.get('/api/presentation/status')
def presentation_status(source_dir: str = ''):
    """Проверка, запущен ли C2 Presentation (127.0.0.1:8770) в обход системного прокси/VPN,
    и формирование безопасной ссылки для перехода с путями к текущей базе и папке медиа."""
    base = (os.environ.get('C2P_URL') or 'http://127.0.0.1:8770').rstrip('/')
    cfg = ctx.load_config()
    ev = cfg.get('event') or ''
    c2_path = os.path.abspath(os.path.join(ctx.DATA_DIR, ev)) if ev else ''
    raw_src = source_dir.strip() if source_dir and source_dir.strip() else (ctx._media_target(cfg) if ev else '')
    src = os.path.abspath(os.path.expanduser(raw_src)) if raw_src else ''
    params = {}
    if c2_path:
        params['c2_path'] = c2_path
    if src:
        params['source_dir'] = src
    open_url = base + (('/?' + urllib.parse.urlencode(params)) if params else '/')
    running = False
    try:
        # На macOS с VPN стандартный urlopen идёт через системный прокси — явно обходим его для 127.0.0.1
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(base + '/api/health', timeout=0.6) as r:
            data = json.loads(r.read().decode('utf-8'))
            running = bool(isinstance(data, dict) and data.get('ok') and data.get('app', 'c2-presentation') == 'c2-presentation')
    except Exception:  # noqa: BLE001
        running = False
    return {'running': running, 'url': base, 'open_url': open_url, 'c2_path': c2_path, 'source_dir': src}
