"""Медиафайлы заявок: список, шаблоны имён, скачивание и переименование."""

import binascii
import http.client
import json
import os
import re
import shutil
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

MANIFEST = '.c2panel-manifest.json'

PLACEHOLDERS = [
    ('seq', 'сквозной номер по расписанию', '007'),
    ('time', 'время по расписанию', '12:07'),
    ('code', 'код номинации', 'CS'),
    ('num', 'номер в программе ({num:3} → 007)', '7'),
    ('req', '№ заявки', '15'),
    ('id', 'ID заявки на сайте', '123456'),
    ('nom', 'название номинации', 'Косплей-шоу'),
    ('title', 'название заявки', 'Мой номер'),
    ('user', 'аккаунт подавшего', 'Иван'),
    ('field', 'название поля с файлом', 'Фонограмма'),
    ('section', 'секция анкеты', 'Материалы'),
    ('n', 'порядковый номер файла в заявке', '1'),
    ('orig', 'исходное имя файла', 'track_final'),
    ('status', 'статус заявки', 'Принята'),
    ('f:Поле', 'значение поля анкеты, напр. {f:Ник} (все значения через «; »)', ''),
    ('f1:Поле', 'только первое значение поля, напр. {f1:Ник}', ''),
]

DEFAULT_FOLDER = '{nom}'
DEFAULT_NAME = '{code} {num}. {title} ({field})'


# Длина имени: Windows и macOS допускают 255 символов/байт на одно имя (кириллица в UTF-8 — 2 байта),
# а весь путь в Windows — 260 символов. Оставляем место под «[поле]» и расширение.
NAME_CHARS = 120
NAME_BYTES = 180
MAX_PATH = 250
TAIL = 30  # запас под « [поле]» и расширение (у ссылок расширение заранее неизвестно)
RESERVED = re.compile(r'^(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])$', re.I)


def _cut(s, chars):
    s = s[:chars]
    while len(s.encode('utf-8')) > NAME_BYTES:
        s = s[:-1]
    return s.rstrip('. ')


def to_filename(s, chars=NAME_CHARS):
    """Безопасное для Windows/macOS имя (по мотивам Downloader.to_filename): без запрещённых в Windows
    символов \\ / : * ? " < > |, управляющих символов, точек и пробелов в конце, зарезервированных имён
    (CON, NUL, COM1… — и с расширением тоже) и не длиннее NAME_CHARS символов / NAME_BYTES байт."""
    s = unicodedata.normalize('NFC', str(s or ''))
    s = s.replace(':', ';').replace('|', ';').replace('/', ';').replace('\\', ';')
    s = s.replace('"', "'").replace('×', 'x').replace('\n', ' ').replace('\t', ' ')
    s = ''.join(ch for ch in s if ch not in '*?<>' and ord(ch) >= 32 and ord(ch) != 127)
    s = re.sub(r'\s+', ' ', s).strip().rstrip('. ')
    if RESERVED.match(s.split('.')[0].strip()):
        s = '_' + s
    return _cut(s, chars)


def cache_filename(j, size=''):
    """Единое имя копии файла в кэше «файлы-с-сайта/»: имя на сайте + размер превью + filesize."""
    ext = j.get('fileext') or '.jpg'
    if not ext.startswith('.'):
        ext = '.' + ext
    key = to_filename('%s%s%s' % (j.get('filesize', '') and '%s_' % j['filesize'], j['filename'], '_' + size if size else '')) or 'file'
    return key + (ext if not key.lower().endswith(ext.lower()) else '')


def collect_files(store, client, topic_ids, statuses, fields=None, q=None):
    reqs = store.requests(topic_ids, statuses, q)
    vals = store.values_by_request([r['id'] for r in reqs])
    event_id = store.setting('id')
    items = []
    for r in reqs:
        fvals = defaultdict(list)
        for v in vals[r['id']]:
            if v['value'] and v['type'] not in ('file', 'image'):
                fvals[v['title']].append(v['value'])
        n = 0
        counters = defaultdict(int)
        for v in vals[r['id']]:
            if v['type'] not in ('file', 'image') or not v['value']:
                continue
            if fields and v['title'] not in fields:
                continue
            try:
                j = json.loads(v['value'])
            except ValueError:
                continue
            if not isinstance(j, dict):
                continue
            n += 1
            counters[v['title']] += 1
            item = {
                'key': '%s:%s:%s:%d' % (r['id'], v['request_section_id'], v['title'], counters[v['title']]),
                'request_id': r['id'],
                'update_time': r['update_time'],
                'topic_id': r['topic_id'],
                'field': v['title'] or '',
                'section': v['section_title'] or '',
                'n': n,
                'vars': {
                    'code': r['card_code'] or '', 'num': r['voting_number'] or '', 'req': r['number'] or '',
                    'id': r['id'], 'nom': r['nom'] or '', 'title': r['voting_title'] or 'Без названия',
                    'user': r['user_title'] or '', 'field': v['title'] or '', 'section': v['section_title'] or '',
                    'n': n, 'status': r['status_label'], 'seq': r.get('seq', ''), 'time': r.get('plan_time', ''),
                },
                'fields': {k: '; '.join(vs) for k, vs in fvals.items()},
                'page': client.request_page(r['id']),
            }
            if j.get('link'):
                item.update(kind='link', url=j['link'].strip(), ext='', orig='')
            elif j.get('filename'):
                is_img = v['type'] == 'image' or 'fileext' not in j
                ext = j.get('fileext') or '.jpg'
                if not ext.startswith('.'):
                    ext = '.' + ext
                item.update(kind='image' if is_img else 'file', ext=ext.lower(),
                            orig=os.path.splitext(str(j.get('origname') or j.get('name') or j['filename']))[0],
                            url=client.upload_url(event_id, r['id'], str(j['filename']), is_img and 'fileext' not in j),
                            cache_name=cache_filename(j))
            else:
                continue
            item['vars']['orig'] = item['orig']
            items.append(item)
    return items


_PH = re.compile(r'\{([^{}]+)\}')


def render_text(template, item):
    """Подстановки в обычном тексте (комментарии): без чистки пунктуации."""
    def sub(m):
        key = m.group(1)
        if key.startswith('f:'):
            return item['fields'].get(key[2:].strip(), '')
        if key.startswith('f1:'):
            return item['fields'].get(key[3:].strip(), '').split('; ')[0]
        pad = None
        if ':' in key:
            key, pad = key.split(':', 1)
        val = item['vars'].get(key)
        if val is None:
            return m.group(0)
        if pad and pad.isdigit() and str(val).isdigit():
            return str(val).zfill(int(pad))
        return str(val)
    return _PH.sub(sub, template)


def render(template, item):
    """Имя файла: подстановки + чистка следов пустых значений."""
    out = render_text(template, item)
    # подчистить следы пустых подстановок: «CS . Название ()» → «CS. Название»
    out = re.sub(r'\(\s*\)|\[\s*\]', '', out)
    out = re.sub(r'\s+([.,;)\]])', r'\1', out)
    out = re.sub(r'(\s-)+\s*$|^\s*(-\s)+', '', out.strip())
    return re.sub(r'\s{2,}', ' ', out).strip()


def marker(field):
    """Пометка поля для одинаковых имён: «… [Фонограмма].mp3»."""
    return to_filename(field)[:40].strip() or 'файл'


def _clean(s):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', str(s or ''))).strip()


def plan_paths(items, folder_tpl, name_tpl, root_len=0):
    """Проставляет item['rel'] — относительный путь. У файлов — с расширением, у ссылок — без
    (оно станет известно при скачивании). Файлы одного номера называются одинаково и отличаются
    только расширением (так нужно FestEngine); при совпадении расширения добавляется [поле]."""
    taken = set()
    for it in items:
        raw_parts = [p for p in re.split(r'[/\\]', render(folder_tpl or '', it)) if p.strip()]
        raw_name = render(name_tpl or DEFAULT_NAME, it)
        parts = [to_filename(p) or '_' for p in raw_parts]
        name = to_filename(raw_name) or 'file'
        why = []
        if any(_clean(p) != c for p, c in zip(raw_parts, parts)) or _clean(raw_name) != name:
            why.append('длина' if all(c == _clean(p)[:len(c)] for p, c in zip(raw_parts + [raw_name], parts + [name])) else 'символы')
        # весь путь в Windows — не длиннее MAX_PATH: сначала укорачиваем имя, потом папки
        tail = TAIL + len(it.get('ext') or '')
        over = root_len + 1 + len('/'.join(parts + [name])) + tail - MAX_PATH
        if over > 0:
            name = _cut(name, max(20, len(name) - over))
            over = root_len + 1 + len('/'.join(parts + [name])) + tail - MAX_PATH
            if over > 0:
                parts = [_cut(p, 30) for p in parts]
            why.append('длина')
        it['adjusted'] = sorted(set(why))
        base = '/'.join(parts + [name])
        if it['kind'] == 'link':
            it['rel'] = base
            continue
        ext = it['ext'] or ''
        for cand in _candidates(base, ext, it['field']):
            if cand.lower() not in taken:
                break
        taken.add(cand.lower())
        it['rel'] = cand
    return items


def _candidates(base, ext, field):
    yield base + ext
    m = marker(field)
    yield '%s [%s]%s' % (base, m, ext)
    for n in range(2, 10000):
        yield '%s [%s %d]%s' % (base, m, n, ext)


# ---------------------------------------------------------------- облака

class LinkError(Exception):
    pass


AUDIO_EXT = {'.mp3', '.wav', '.flac', '.m4a', '.aac', '.ogg', '.oga', '.opus', '.wma', '.aif', '.aiff'}
VIDEO_EXT = {'.mp4', '.mov', '.m4v', '.avi', '.mkv', '.webm', '.wmv', '.mpg', '.mpeg'}
AUDIO_VIDEO = AUDIO_EXT | VIDEO_EXT

YANDEX_ERRORS = {
    'DiskResourceDownloadLimitExceededError': 'Яндекс временно ограничил скачивание этого файла (слишком много скачиваний) — попробуйте позже или скачайте вручную',
    'DiskNotFoundError': 'файл или папка не найдены — ссылку удалили или закрыли доступ',
    'DiskPublicResourceNotFoundError': 'файл или папка не найдены — ссылку удалили или закрыли доступ',
}


def _yandex_api(endpoint, params):
    url = 'https://cloud-api.yandex.net/v1/disk/public/resources' + endpoint + '?' + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read())
        except ValueError:
            j = {}
        raise LinkError(YANDEX_ERRORS.get(j.get('error')) or 'Яндекс.Диск: %s' % (j.get('description') or 'HTTP %s' % e.code))


def yandex_files(url):
    """Файлы по публичной ссылке Яндекс.Диска: [(имя, прямая ссылка)], папки — со всеми вложенными."""
    out = []

    def walk(path):
        params = {'public_key': url, 'limit': 1000}
        if path:
            params['path'] = path
        res = _yandex_api('', params)
        if res.get('type') == 'file':
            out.append((res.get('name') or 'file', path))
            return
        for item in (res.get('_embedded') or {}).get('items', []):
            if item.get('type') == 'dir':
                walk(item['path'])
            else:
                out.append((item.get('name') or 'file', item['path']))
    walk('')
    files = []
    for name, path in out:
        params = {'public_key': url}
        if path:
            params['path'] = path
        files.append((name, _yandex_api('/download', params)['href']))
    return files


def _gdown():
    try:
        import gdown  # noqa: F401
        return gdown
    except ImportError:
        return None


def _ytdlp():
    try:
        import yt_dlp  # noqa: F401  (необязательная зависимость)
        return yt_dlp
    except ImportError:
        return None


def is_yandex(url):
    return '://yadi.sk/' in url or 'disk.yandex.' in url


GDRIVE_FILE = re.compile(r'drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:[^#]*&)?id=)([\w-]+)')
GDRIVE_FOLDER = re.compile(r'drive\.google\.com/drive/(?:u/\d+/)?folders/([\w-]+)')


# ---------------------------------------------------------------- задача скачивания

NETWORK_ERRORS = (urllib.error.URLError, OSError, http.client.HTTPException)
FAILED_XLSX = 'нескачанные-файлы.xlsx'


class DownloadJob:
    def __init__(self, client, items, target, force=False, workers=3, cache_dir=None):
        self.client = client
        self.items = items
        self.target = target
        self.force = force
        self.workers = workers
        self.cache_dir = cache_dir
        self.lock = threading.Lock()
        self.cancelled = False
        self.state = {'total': len(items), 'done': 0, 'downloaded': 0, 'renamed': 0, 'skipped': 0,
                      'links': 0, 'errors': [], 'current': [], 'finished': False, 'bytes': 0,
                      'started': time.time(), 'target': target, 'failed': 0, 'failed_file': ''}
        self.manifest_path = os.path.join(target, MANIFEST)
        self.manifest = {}
        self.failed = []  # для списка «скачать вручную»
        self.taken = {}   # путь → ключ файла, который его занимает (чтобы ссылки не затёрли чужие файлы)
        self.claimed = set()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def cancel(self):
        self.cancelled = True

    def snapshot(self):
        with self.lock:
            s = dict(self.state)
            s['errors'] = list(s['errors'][-200:])
            s['current'] = list(s['current'])
            return s

    def _path(self, rel):
        return os.path.join(self.target, *rel.split('/'))

    def _run(self):
        os.makedirs(self.target, exist_ok=True)
        try:
            with open(self.manifest_path, encoding='utf-8') as f:
                self.manifest = json.load(f)
        except (OSError, ValueError):
            self.manifest = {}
        mine = {it['key'] for it in self.items}
        for key, m in self.manifest.items():  # файлы, которые сейчас не качаем, остаются на своих местах
            if key not in mine:
                for rel in files_of(m):
                    self.taken[os.path.normcase(self._path(rel))] = key
        for it in self.items:
            if it['kind'] != 'link':
                p = os.path.normcase(self._path(it['rel']))
                self.taken[p] = it['key']
                self.claimed.add(p)
        try:
            with ThreadPoolExecutor(self.workers) as ex:
                list(ex.map(self._one, self.items))
        finally:
            self._save_manifest()
            self._write_failed()
            shutil.rmtree(os.path.join(self.target, '.c2panel-tmp'), ignore_errors=True)
            self._remove_empty_dirs()
            with self.lock:
                self.state['finished'] = True
                self.state['cancelled'] = self.cancelled

    def failed_rows(self):
        rows = []
        for it, why in sorted(self.failed, key=lambda x: x[0]['rel']):
            folder, _, name = it['rel'].rpartition('/')
            rows.append({'Номер': ' '.join(x for x in (str(it['vars'].get('seq') or ''), it['vars']['code'], str(it['vars']['num'])) if x),
                         'Название': it['vars']['title'], 'Номинация': it['vars']['nom'], 'Поле': it['field'],
                         'Ссылка': it['url'] if it['kind'] == 'link' else it['page'],
                         'Папка': folder, 'Имя файла (без расширения)': os.path.splitext(name)[0] if it['kind'] != 'link' else name,
                         'Причина': why, 'Заявка на сайте': it['page']})
        return rows

    def _write_failed(self):
        path = os.path.join(self.target, FAILED_XLSX)
        old_txt = os.path.join(self.target, 'ссылки-не-скачались.txt')
        if os.path.isfile(old_txt):
            os.remove(old_txt)
        if not self.failed:
            if os.path.isfile(path):
                os.remove(path)
            return
        import export  # тяжёлый openpyxl грузим только когда нужно
        try:
            with open(path, 'wb') as f:
                f.write(export.to_xlsx(self.failed_rows(), 'Скачать вручную'))
        except OSError:  # файл открыт в Excel — список всё равно доступен кнопкой в программе
            return
        with self.lock:
            self.state['failed_file'] = path

    def _save_manifest(self):
        with self.lock:
            data = json.dumps(self.manifest, ensure_ascii=False, indent=1)
        with open(self.manifest_path, 'w', encoding='utf-8') as f:
            f.write(data)

    def _remove_empty_dirs(self):
        for root, dirs, files in os.walk(self.target, topdown=False):
            if root != self.target and not dirs and not files:
                try:
                    os.rmdir(root)
                except OSError:
                    pass

    def _bump(self, key, current=None, error=None):
        with self.lock:
            self.state['done'] += 1
            if key:
                self.state[key] += 1
            if error:
                self.state['errors'].append(error)
            if current in self.state['current']:
                self.state['current'].remove(current)

    def _fail(self, it, why, counter=None):
        with self.lock:
            self.failed.append((it, why))
            self.state['failed'] += 1
        label = 'Ссылка не скачалась: %s' % it['url'] if it['kind'] == 'link' else it['rel']
        self._bump(counter, it['rel'], '%s (%s)' % (label, why))

    def _claim(self, key, base, ext, field):
        """Свободное имя для файла из ссылки: «база.расш», при занятости — «база [поле].расш» и т.д."""
        with self.lock:
            for cand in _candidates(base, ext, field):
                p = os.path.normcase(self._path(cand))
                if p not in self.claimed and self.taken.get(p, key) == key:
                    self.claimed.add(p)
                    self.taken[p] = key
                    return cand

    def _one(self, it):
        if self.cancelled:
            self._bump(None)
            return
        with self.lock:
            self.state['current'].append(it['rel'])
            prev = self.manifest.get(it['key'])
        try:
            up_to_date = prev and prev.get('update_time') == it['update_time'] and not self.force
            if it['kind'] == 'link':
                self._one_link(it, prev, up_to_date)
            else:
                self._one_file(it, prev, up_to_date)
        except LinkError as e:
            self._fail(it, str(e), 'links')
        except Exception as e:  # noqa: BLE001 — любую ошибку показываем в интерфейсе
            self._fail(it, str(e))

    def _one_file(self, it, prev, up_to_date):
        dest = self._path(it['rel'])
        prev_path = self._path(prev['rel']) if prev else None
        if up_to_date and prev_path and os.path.isfile(prev_path):  # уже скачан и заявка не менялась
            if os.path.normcase(prev_path) == os.path.normcase(dest):
                self._bump('skipped', it['rel'])
                return
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.move(prev_path, dest)
            self._remember(it, it['rel'], [it['rel']])
            self._bump('renamed', it['rel'])
            return
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        cached = (os.path.join(self.cache_dir, str(it['request_id']), it['cache_name'])
                  if (self.cache_dir and it.get('cache_name')) else None)
        if cached and not self.force and os.path.isfile(cached):
            shutil.copy2(cached, dest)
            with self.lock:
                self.state['bytes'] += os.path.getsize(dest)
        else:
            self._fetch(it['url'], dest)
        if prev_path and os.path.normcase(prev_path) != os.path.normcase(dest) and os.path.isfile(prev_path):
            os.remove(prev_path)  # старая версия файла под старым именем
        self._remember(it, it['rel'], [it['rel']])
        self._bump('downloaded', it['rel'])

    def _one_link(self, it, prev, up_to_date):
        old = files_of(prev) if prev else []
        if up_to_date and old and all(os.path.isfile(self._path(r)) for r in old):
            old_base = base_of(prev)
            if old_base == it['rel']:
                with self.lock:
                    self.claimed.update(os.path.normcase(self._path(r)) for r in old)
                self._bump('skipped', it['rel'])
                return
            new = []  # шаблон имени поменялся — переименовываем, имена выдаём заново (звук и видео первыми)
            for r in sorted(old, key=lambda r: (os.path.splitext(r)[1].lower() not in AUDIO_VIDEO, r.lower())):
                rel = self._claim(it['key'], it['rel'], os.path.splitext(r)[1].lower(), it['field'])
                if os.path.normcase(rel) != os.path.normcase(r):
                    os.makedirs(os.path.dirname(self._path(rel)), exist_ok=True)
                    shutil.move(self._path(r), self._path(rel))
                new.append(rel)
            self._remember(it, it['rel'], new)
            self._bump('renamed', it['rel'])
            return
        tmp = os.path.join(self.target, '.c2panel-tmp', binascii.b2a_hex(os.urandom(6)).decode())
        os.makedirs(tmp)
        got = self._download_link(it['url'], tmp)  # [(исходное имя, временный путь)]
        if not got:
            raise LinkError('по ссылке нет файлов')
        # звук и видео — первыми: они получают имя без пометки
        got.sort(key=lambda x: (os.path.splitext(x[0])[1].lower() not in AUDIO_VIDEO, x[0].lower()))
        for r in old:
            p = self._path(r)
            if os.path.isfile(p):
                os.remove(p)  # прошлая версия
        new = []
        for name, path in got:
            rel = self._claim(it['key'], it['rel'], os.path.splitext(name)[1].lower(), it['field'])
            os.makedirs(os.path.dirname(self._path(rel)), exist_ok=True)
            shutil.move(path, self._path(rel))
            new.append(rel)
        self._remember(it, it['rel'], new)
        self._bump('downloaded', it['rel'])

    def _remember(self, it, base, rels):
        with self.lock:
            self.manifest[it['key']] = {'rel': rels[0], 'base': base, 'files': rels,
                                        'ext': rels[0][len(base):] if rels[0].startswith(base) else '',
                                        'update_time': it['update_time'], 'url': it['url']}

    def _fetch(self, url, dest, use_client=True, attempts=3):
        """Скачать в dest; обрыв связи (например, WinError 10054) — повторяем с начала."""
        part = dest + '.part'
        opener = self.client.open_download if use_client else (lambda u: urllib.request.urlopen(u, timeout=60))
        for attempt in range(attempts):
            got = 0
            try:
                with opener(url) as r, open(part, 'wb') as f:
                    while True:
                        if self.cancelled:
                            raise RuntimeError('остановлено')
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        with self.lock:
                            self.state['bytes'] += len(chunk)
                os.replace(part, dest)
                return
            except urllib.error.HTTPError:
                raise
            except NETWORK_ERRORS:
                with self.lock:
                    self.state['bytes'] -= got
                if attempt == attempts - 1 or self.cancelled:
                    raise
                time.sleep(3 * (attempt + 1))
            finally:
                if os.path.isfile(part):
                    os.remove(part)

    def _download_link(self, url, tmp):
        if is_yandex(url):
            out = []
            for name, href in yandex_files(url):
                path = os.path.join(tmp, '%d_%s' % (len(out), to_filename(name) or 'file'))
                self._fetch(href, path, use_client=False)
                out.append((name, path))
            return out
        folder, file = GDRIVE_FOLDER.search(url), GDRIVE_FILE.search(url)
        if folder or file:
            gd = _gdown()
            if not gd:
                raise LinkError('для Google Drive нужна библиотека gdown — перезапустите программу, она доустановится')
            ids = [file.group(1)] if file else [f.id for f in (gd.download_folder(url=url, skip_download=True, quiet=True, output=tmp + os.sep) or [])]
            out = []
            for n, fid in enumerate(ids):
                if self.cancelled:
                    raise RuntimeError('остановлено')
                d = os.path.join(tmp, str(n))
                os.makedirs(d)
                path = gd.download(id=fid, output=d + os.sep, quiet=True)
                if not path or not os.path.isfile(path):
                    raise LinkError('Google Drive не отдал файл — нет доступа по ссылке или превышен лимит скачиваний')
                with self.lock:
                    self.state['bytes'] += os.path.getsize(path)
                out.append((os.path.basename(path), path))
            return out
        ydl = _ytdlp()
        if ydl:
            opts = {'outtmpl': os.path.join(tmp, 'video.%(ext)s'), 'quiet': True, 'noprogress': True,
                    'format': 'bv*+ba/b', 'merge_output_format': 'mp4'}
            try:
                with ydl.YoutubeDL(opts) as y:
                    path = y.prepare_filename(y.extract_info(url, download=True))
            except Exception as e:  # noqa: BLE001
                raise LinkError('yt-dlp: %s' % e)
            return [(os.path.basename(path), path)]
        raise LinkError('этот сервис программа скачивать не умеет — скачайте вручную')


def files_of(m):
    return m.get('files') or [m['rel']]


def base_of(m):
    if m.get('base'):
        return m['base']
    ext = m.get('ext') or ''
    return m['rel'][:-len(ext)] if ext and m['rel'].endswith(ext) else os.path.splitext(m['rel'])[0]
