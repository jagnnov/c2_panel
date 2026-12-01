"""Локальная база SQLite: загрузка данных из API и выборки для списков."""

import json
import os
import re
import shutil
import sqlite3
import threading
import time
from collections import OrderedDict, defaultdict

# Колонки, на которые опираются выборки. Если API их не вернул, они всё равно будут (пустые).
CORE_COLUMNS = {
    'list': ['id', 'card_code', 'title', 'default_duration', 'order'],
    'requests': ['id', 'topic_id', 'number', 'voting_number', 'voting_title', 'status',
                 'user_id', 'user_title', 'update_time'],
    'values': ['request_id', 'request_section_id', 'section_title', 'title', 'value', 'type'],
}

STATUS_LABELS = {
    'pending': 'Проверяется (новая)',
    'waiting': 'Нужен отклик автора',
    'materials': 'Ждём материалы',
    'review': 'Рассмотрена',
    'approved': 'Принята',
    'disapproved': 'Отклонена',
    'draft': 'Черновик',
}

NAME_FIELDS = ('фамилия', 'имя', 'отчество', 'фио')
YOUNG_AGE = 16  # метка «!» по умолчанию; своё значение — Store.young_age (Настройки → Правила)


def safe_url(u):
    """Ссылку из анкеты делаем кликабельной, только если это http(s) — иначе участник мог бы
    подсунуть «javascript:…», и клик выполнил бы его код внутри программы."""
    u = str(u or '').strip()
    return u if re.match(r'^https?://', u, re.I) else None


def parse_age(v):
    m = re.match(r'^\s*(\d{1,2})(?:[.,]\d+)?\s*(?:лет|год|года)?\s*$', str(v or ''))
    return int(m.group(1)) if m else None


def status_label(status):
    return STATUS_LABELS.get(status, status or '—')


def _cell(v):
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return v


def _write_table(c, name, rows):
    keys = list(OrderedDict.fromkeys(CORE_COLUMNS.get(name, []) + [k for r in rows for k in r.keys()]))
    c.execute('DROP TABLE IF EXISTS [%s]' % name)
    c.execute('CREATE TABLE [%s] (%s)' % (name, ', '.join('[%s]' % k for k in keys)))
    c.executemany('INSERT INTO [%s] VALUES (%s)' % (name, ', '.join('?' * len(keys))),
                  [[_cell(r.get(k)) for k in keys] for r in rows])


def _fingerprint(requests):
    """Отпечаток заявок: id и время изменения каждой. Совпал — ответы анкет на сайте те же."""
    return sorted((str(r.get('id')), str(r.get('update_time'))) for r in requests)


def _same_requests(db_path, requests):
    if not os.path.isfile(db_path):
        return False
    try:
        db = sqlite3.connect(db_path)
        try:
            old = [{'id': i, 'update_time': t} for i, t in db.execute('SELECT id, update_time FROM requests')]
            db.execute('SELECT 1 FROM [values] LIMIT 1')
        finally:
            db.close()
    except sqlite3.Error:
        return False
    return _fingerprint(old) == _fingerprint(requests)


def _build_search_index(c):
    """Индекс текста анкет в нижнем регистре (1 строка на заявку) — быстрый поиск без сканирования values."""
    c.execute('DROP TABLE IF EXISTS _search')
    c.execute('CREATE TABLE _search (request_id INTEGER PRIMARY KEY, text TEXT)')
    by_req = defaultdict(list)
    for rid, val in c.execute("SELECT request_id, value FROM [values] WHERE IFNULL(type, '') NOT IN ('file', 'image') AND value IS NOT NULL AND value != ''"):
        by_req[rid].append(str(val).lower())
    c.executemany('INSERT INTO _search VALUES (?, ?)', [(rid, '\n'.join(parts)) for rid, parts in by_req.items()])


def sync(client, db_path, progress=lambda msg: None, light=False):
    """Скачивает наборы данных и пересоздаёт базу. Возвращает статистику.
    light=True (автообновление): если ни одна заявка не менялась, ответы анкет — самый большой набор —
    не скачиваются, а берутся из прошлой базы."""
    progress('Настройки мероприятия…')
    settings = client.settings()
    event = settings.get('event', settings) if isinstance(settings, dict) else {}
    progress('Номинации…')
    topics = client.topics()
    progress('Заявки…')
    requests = client.requests()
    reuse = light and _same_requests(db_path, requests)
    if reuse:
        values = None
    else:
        progress('Поля заявок (это самый большой набор)…')
        values = client.values()

    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    tmp = db_path + '.tmp'
    if os.path.exists(tmp):
        os.remove(tmp)
    progress('Сохраняю в базу…')
    db = sqlite3.connect(tmp)
    c = db.cursor()
    c.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)')
    c.executemany('INSERT INTO settings VALUES (?, ?)', [(k, _cell(v)) for k, v in event.items()])
    c.execute("INSERT OR REPLACE INTO settings VALUES ('_synced_at', ?)", (time.strftime('%Y-%m-%d %H:%M:%S'),))
    _write_table(c, 'list', topics)
    _write_table(c, 'requests', requests)
    if reuse:  # заявки не менялись — ответы анкет из прошлой базы
        c.execute('ATTACH DATABASE ? AS old', (db_path,))
        c.execute('CREATE TABLE [values] AS SELECT * FROM old.[values]')
        db.commit()
        c.execute('DETACH DATABASE old')
        values_n = c.execute('SELECT COUNT(*) FROM [values]').fetchone()[0]
    else:
        _write_table(c, 'values', values)
        values_n = len(values)
    c.execute('CREATE INDEX values_request ON [values] (request_id)')
    c.execute('CREATE INDEX values_title_request ON [values] (title, request_id)')
    c.execute('CREATE INDEX requests_topic_status ON requests (topic_id, status)')
    _build_search_index(c)
    db.commit()
    db.close()
    if os.path.isfile(db_path):
        _backup(db_path)
    # На Windows кратковременная блокировка файла (чтение из соседнего запроса / C2 Presentation / антивирус)
    # вызывает PermissionError (WinError 32/5) — повторяем замену с короткой паузой.
    for attempt in range(15):
        try:
            os.replace(tmp, db_path)
            break
        except PermissionError:
            if attempt == 14:
                raise
            time.sleep(0.15)
    invalidate_caches()
    return {'topics': len(topics), 'requests': len(requests), 'values': values_n, 'values_reused': reuse}


def _backup(db_path, keep=10, days=14):
    """Предыдущая версия базы → backups/ (как backup-data.py). Храним последние keep штук
    и ещё по одной (последней) за каждый из days дней — чтобы было с чем сравнить «Что изменилось»."""
    folder = os.path.join(os.path.dirname(db_path), 'backups')
    os.makedirs(folder, exist_ok=True)
    stamp = time.strftime('%Y-%m-%d_%H-%M-%S', time.localtime(os.path.getmtime(db_path)))
    shutil.copy2(db_path, os.path.join(folder, stamp + '.db'))
    files = sorted(f for f in os.listdir(folder) if f.endswith('.db'))
    keep_set = set(files[-keep:])
    last_of_day = {}
    for f in files:
        last_of_day[f[:10]] = f
    keep_set.update(sorted(last_of_day.values())[-days:])
    for f in files:
        if f not in keep_set:
            os.remove(os.path.join(folder, f))


class Store:
    """Чтение данных из локальной базы."""

    def __init__(self, db_path):
        if not os.path.isfile(db_path):
            raise FileNotFoundError('База ещё не загружена. Нажмите «Обновить данные».')
        self.path = db_path
        self.db = sqlite3.connect(db_path)
        self.db.row_factory = sqlite3.Row
        # встроенный LOWER в SQLite не понимает кириллицу
        self.db.create_function('ulower', 1, lambda v: str(v).lower() if v is not None else '')
        self.numbering = None  # {request_id: {'seq', 'time', ...}} из расписания (plan.numbering)
        self.withdrawn = set()  # сняты в программе — не показываем нигде, кроме программы
        self.aliases = None  # {'merge': {...}, 'ignore': [...], 'split': {...}, 'ignore_split': [...]}
        self.notes = {}  # {request_id: str} — локальные заметки организатора
        self._minors = None
        self.young_age = YOUNG_AGE  # участники младше — метка «!»
        self._has_search = bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='_search'").fetchone())

    def minors(self):
        """{request_id: [возрасты младше young_age]} по полям «Возраст…» анкеты (кэшируется между запросами)."""
        if self._minors is not None:
            return self._minors
        try:
            stamp = os.stat(self.path).st_mtime_ns
        except OSError:
            stamp = None
        key = (self.path, stamp, self.young_age)
        if stamp is not None:
            with _CACHE_LOCK:
                cached = _MINORS_CACHE.get(key)
            if cached is not None:
                self._minors = cached
                return cached
        res = defaultdict(list)
        for row in self.db.execute("SELECT request_id, value FROM [values] WHERE ulower(title) LIKE 'возраст%'"):
            a = parse_age(row[1])
            if a is not None and a < self.young_age:
                res[row[0]].append(a)
        res = dict(res)
        if stamp is not None:
            with _CACHE_LOCK:
                _MINORS_CACHE.clear()
                _MINORS_CACHE[key] = res
        self._minors = res
        return res

    def close(self):
        self.db.close()

    def setting(self, key, default=None):
        row = self.db.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
        return row[0] if row else default

    def topics(self):
        rows = self.db.execute('SELECT * FROM list ORDER BY [order], id').fetchall()
        return [dict(r) for r in rows]

    def request(self, request_id):
        """Одна заявка (со снятыми) — без перебора всех."""
        rows = self.requests(include_withdrawn=True, only_id=request_id)
        return rows[0] if rows else None

    def requests(self, topic_ids=None, statuses=None, q=None, include_withdrawn=False, only_id=None):
        sql = '''SELECT r.id, r.topic_id, r.number, r.voting_number, r.voting_title, r.status,
                        r.user_id, r.user_title, r.update_time,
                        l.card_code, l.title AS nom, l.default_duration
                 FROM requests r LEFT JOIN list l ON l.id = r.topic_id'''
        if self._has_search and (q or '').strip():
            sql += ' LEFT JOIN _search s ON s.request_id = r.id'
        sql += ' WHERE 1=1'
        args = []
        if only_id is not None:
            sql += ' AND r.id = ?'
            args.append(only_id)
        if topic_ids:
            sql += ' AND r.topic_id IN (%s)' % ','.join('?' * len(topic_ids))
            args += list(topic_ids)
        if statuses:
            sql += ' AND r.status IN (%s)' % ','.join('?' * len(statuses))
            args += list(statuses)
        q = (q or '').strip().lower()
        code = re.fullmatch(r'([a-zа-яё]+)\s*-?\s*(\d+)', q)
        if code and not self.db.execute('SELECT 1 FROM list WHERE ulower(card_code) = ?', (code.group(1),)).fetchone():
            code = None  # «Наруто 2» — это не код номинации, ищем как текст
        if code:  # «CS 3» → номинация CS, номер карточки 3
            sql += ' AND ulower(l.card_code) = ? AND CAST(r.voting_number AS TEXT) = ?'
            args += [code.group(1), code.group(2)]
            q = ''
        for word in q.split():
            num = word.lstrip('№#')
            if num.isdigit():  # число — номера заявки и сквозной номер, а не телефоны в анкетах
                by_seq = [rid for rid, n in (self.numbering or {}).items() if n['seq'].lstrip('0') == num.lstrip('0')]
                sql += ' AND (CAST(r.number AS TEXT) = ? OR CAST(r.voting_number AS TEXT) = ? OR CAST(r.id AS TEXT) = ?'
                sql += ''.join(' OR r.id = %d' % int(x) for x in by_seq) + ')'
                args += [num, num, num]
                continue
            like = '%' + word + '%'
            if self._has_search:
                sql += ''' AND (ulower(r.voting_title) LIKE ? OR ulower(r.user_title) LIKE ?
                           OR ulower(l.card_code || ' ' || IFNULL(r.voting_number, '')) LIKE ?
                           OR CAST(r.number AS TEXT) = ? OR CAST(r.id AS TEXT) = ?
                           OR (s.text IS NOT NULL AND INSTR(s.text, ?) > 0))'''
                args += [like, like, like, word.lstrip('№#'), word, word]
            else:
                sql += ''' AND (ulower(r.voting_title) LIKE ? OR ulower(r.user_title) LIKE ?
                           OR ulower(l.card_code || ' ' || IFNULL(r.voting_number, '')) LIKE ?
                           OR CAST(r.number AS TEXT) = ? OR CAST(r.id AS TEXT) = ?
                           OR r.id IN (SELECT request_id FROM [values]
                                       WHERE IFNULL(type, '') NOT IN ('file', 'image') AND ulower(value) LIKE ?))'''
                args += [like, like, like, word.lstrip('№#'), word, like]
        sql += ' ORDER BY l.[order], l.id, r.voting_number IS NULL, CAST(r.voting_number AS INTEGER), CAST(r.number AS INTEGER)'
        out = []
        minors = self.minors()
        for r in self.db.execute(sql, args).fetchall():
            d = dict(r)
            if d['id'] in self.withdrawn and not include_withdrawn:
                continue
            d['status_label'] = status_label(d['status'])
            d['minor'] = bool(minors.get(d['id']))
            d['withdrawn'] = d['id'] in self.withdrawn
            if self.numbering is not None:
                n = self.numbering.get(d['id']) or {}
                d['seq'], d['plan_time'] = n.get('seq', ''), n.get('time', '')
            out.append(d)
        return out

    def values_by_request(self, request_ids):
        """{request_id: [value rows]} в исходном порядке."""
        res = defaultdict(list)
        ids = list(request_ids)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            q = 'SELECT * FROM [values] WHERE request_id IN (%s) ORDER BY rowid' % ','.join('?' * len(chunk))
            for r in self.db.execute(q, chunk).fetchall():
                res[r['request_id']].append(dict(r))
        return res

    def field_titles(self, topic_ids=None):
        sql = '''SELECT v.title, v.type, COUNT(*) AS n FROM [values] v
                 JOIN requests r ON r.id = v.request_id'''
        args = []
        if topic_ids:
            sql += ' WHERE r.topic_id IN (%s)' % ','.join('?' * len(topic_ids))
            args = list(topic_ids)
        sql += ' GROUP BY v.title, v.type ORDER BY MIN(v.rowid)'
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def statuses(self):
        rows = self.db.execute('SELECT status, COUNT(*) n FROM requests GROUP BY status ORDER BY n DESC')
        return [{'status': r[0], 'label': status_label(r[0]), 'n': r[1]} for r in rows]


# ---------------------------------------------------------------- списки

DEFAULT_HELPER_WORDS = ('помощ',)


def _join(vals):
    return '; '.join(OrderedDict.fromkeys(str(v) for v in vals if v not in (None, '')))


def is_scene(r):
    try:
        return float(r['default_duration'] or 0) > 0
    except (TypeError, ValueError):
        return False


def request_code(r):
    return ('%s %s' % (r['card_code'] or '', r['voting_number'] or '')).strip()


def request_base_row(r):
    row = OrderedDict([('Сквозной №', r['seq'])]) if 'seq' in r else OrderedDict()
    row.update([
        ('Код', r['card_code'] or ''),
        ('№ карточки', r['voting_number'] or ''),
        ('№ заявки', r['number'] or ''),
        ('Номинация', r['nom'] or ''),
        ('Название', r['voting_title'] or ''),
        ('Статус', r['status_label']),
        ('Аккаунт', r['user_title'] or ''),
    ])
    return row


def requests_table(store, topic_ids, statuses, fields, q=None):
    """Одна строка на заявку + выбранные поля анкеты."""
    reqs = store.requests(topic_ids, statuses, q)
    vals = store.values_by_request([r['id'] for r in reqs])
    rows = []
    for r in reqs:
        row = request_base_row(r)
        by_title = defaultdict(list)
        for v in vals[r['id']]:
            by_title[v['title']].append(display_value(v))
        for f in fields:
            row[f] = _join(by_title.get(f, []))
        rows.append(row)
    return rows


def display_value(v):
    if v.get('type') in ('file', 'image'):
        try:
            j = json.loads(v['value'] or '{}')
            if not isinstance(j, dict):
                return v['value'] or ''
            return j.get('link') or (str(j.get('filename') or '') + (j.get('fileext') or ''))
        except (ValueError, AttributeError):
            return v['value'] or ''
    return v['value'] or ''


def _pick(fields, *needles, exact=False):
    """Найти значение поля по началу/вхождению названия (без учёта регистра)."""
    for title, value in fields.items():
        t = title.lower()
        for n in needles:
            if (t == n) if exact else (n in t):
                return value
    return ''


def _sections(vals):
    """Секции заявки: {request_section_id: {'title', 'fields': {title: value}}}."""
    sections = OrderedDict()
    for v in vals:
        sec = sections.setdefault(v['request_section_id'], {'title': v['section_title'] or '', 'fields': OrderedDict()})
        if v['title'] not in sec['fields'] and v['value']:
            sec['fields'][v['title']] = v['value']
    return sections


_NICK = re.compile(r'(^|[\s(])ник', re.I)


def _is_nick(title):
    return bool(_NICK.search(title or ''))


def _nick(fields):
    return next((v for t, v in fields.items() if _is_nick(t)), '')


def _is_person(fields):
    return any(t.lower() in NAME_FIELDS or _is_nick(t) for t in fields)


# Поля анкеты помощника, где написано, что он делает (на cosplay2 обычно «Задачи помощника»)
HELPER_TASK_FIELDS = ('задач', 'обязанност', 'что делает', 'функци', 'роль')


def _is_helper(section_title, helper_words):
    return any(w in section_title.lower() for w in helper_words)


def person_key(f):
    """Ключ человека: фамилия+имя, иначе ФИО, иначе ник."""
    last, first = _pick(f, 'фамилия', exact=True).strip().lower(), _pick(f, 'имя', exact=True).strip().lower()
    if last or first:
        return ('fio', last, first)
    fio = _pick(f, 'фио', exact=True).strip().lower()
    if fio:
        return ('fio',) + tuple(fio.split()[:2])
    return ('nick', _nick(f).strip().lower())


def aliases_sig(aliases):
    if not aliases:
        return ''
    return json.dumps(aliases, sort_keys=True, ensure_ascii=False)


def resolve_key(raw_key, request_id=None, aliases=None):
    """Применить ручные склейки дублей (merge) и разведение тёзок (split) к ключу человека."""
    if not aliases:
        return raw_key
    ks = key_str(raw_key)
    merge = aliases.get('merge') or {}
    seen = set()
    while ks in merge and ks not in seen:
        seen.add(ks)
        ks = merge[ks]
    split = aliases.get('split') or {}
    if request_id is not None and ks in split:
        grp = split[ks].get(str(request_id))
        if grp:
            ks = '%s#s%s' % (ks, grp)
    return tuple(ks.split('|'))


def _clean_key_part(s):
    return re.sub(r'#s\w+$', '', s or '')


_CACHE_LOCK = threading.Lock()
_STAGE_CACHE = {}
_TITLE_CACHE = {}
_MINORS_CACHE = {}
_CHECKIN_CACHE = {}


def invalidate_caches():
    """Сбросить кэши в памяти после изменения базы на диске (sync, смена статуса, обновление карточек)."""
    with _CACHE_LOCK:
        _STAGE_CACHE.clear()
        _TITLE_CACHE.clear()
        _MINORS_CACHE.clear()
        _CHECKIN_CACHE.clear()
        _PERF_CACHE.clear()


def form_title(sections, helper_words=DEFAULT_HELPER_WORDS):
    """Название из анкеты — пока сайт не присвоил наименование карточки.
    «Название команды / сценки / работы…», иначе «ники — персонаж (откуда)»."""
    for sec in sections.values():
        for t, v in sec['fields'].items():
            tl = t.lower()
            if tl.startswith('название') and not any(w in tl for w in ('трек', 'произвед', 'фонограм', 'файл')):
                return v.strip()
    nicks, chars = [], []
    for sec in sections.values():
        f = sec['fields']
        if not _is_person(f) or _is_helper(sec['title'], helper_words):
            continue
        n = _nick(f).strip()
        if n and n not in nicks:
            nicks.append(n)
        ch = _pick(f, 'персонаж', exact=True).strip()
        src = _pick(f, 'откуда персонаж', 'фэндом', 'фандом').strip()
        if ch and len(chars) < 2:
            chars.append(ch + (' (%s)' % src if src else ''))
    if not nicks and not chars:
        return ''
    who = ', '.join(nicks[:3]) + (' и др.' if len(nicks) > 3 else '')
    return ' — '.join(x for x in (who, ', '.join(chars)) if x)


def form_titles(store, helper_words=DEFAULT_HELPER_WORDS):
    """{id заявки: название из анкеты} для всех заявок; пересчитывается, только когда изменилась база."""
    try:
        stamp = os.stat(store.path).st_mtime_ns
    except OSError:
        stamp = None
    key = (store.path, stamp, tuple(helper_words))
    if stamp is not None:
        with _CACHE_LOCK:
            cached = _TITLE_CACHE.get(key)
        if cached is not None:
            return cached
    rows = store.requests(include_withdrawn=True)
    vals = store.values_by_request([r['id'] for r in rows])
    res = {r['id']: form_title(_sections(vals[r['id']]), helper_words) for r in rows}
    if stamp is not None:
        with _CACHE_LOCK:
            _TITLE_CACHE.clear()
            _TITLE_CACHE[key] = res
    return res


def req_ref(r):
    """Короткая ссылка на заявку: для перехода из карточки, списков и проверок."""
    return {'id': r['id'], 'code': request_code(r) or ('№%s' % r['number']), 'title': r['voting_title'] or '',
            'nom': r['nom'] or '', 'status': r['status'], 'status_label': r['status_label']}


def stage_counts(store, helper_words=DEFAULT_HELPER_WORDS):
    """{ключ человека: [req_ref, …]} — сценические заявки (кроме отклонённых), где человек участник, не помощник.
    Считается по всей базе, поэтому запоминаем результат, пока не изменились база, снятые и правило помощников."""
    try:
        stamp = os.stat(store.path).st_mtime_ns
    except OSError:
        return _stage_counts(store, helper_words)
    key = (store.path, stamp, tuple(helper_words), tuple(sorted(store.withdrawn)), aliases_sig(store.aliases))
    with _CACHE_LOCK:
        cached = _STAGE_CACHE.get(key)
    if cached is not None:
        return cached
    res = _stage_counts(store, helper_words)
    with _CACHE_LOCK:
        _STAGE_CACHE.clear()  # держим только актуальный
        _STAGE_CACHE[key] = res
    return res


def _stage_counts(store, helper_words):
    reqs = [r for r in store.requests() if is_scene(r) and r['status'] != 'disapproved']
    vals = store.values_by_request([r['id'] for r in reqs])
    res = defaultdict(OrderedDict)
    for r in reqs:
        for sec in _sections(vals[r['id']]).values():
            if _is_person(sec['fields']) and not _is_helper(sec['title'], helper_words):
                res[resolve_key(person_key(sec['fields']), r['id'], store.aliases)][r['id']] = req_ref(r)
    return {k: list(v.values()) for k, v in res.items()}


_PERF_CACHE = {}


def performers(store, helper_words=DEFAULT_HELPER_WORDS):
    """{request_id: {ключ человека: имя}} — кто выходит на сцену в заявке (без помощников)."""
    try:
        stamp = os.stat(store.path).st_mtime_ns
    except OSError:
        stamp = None
    key = (store.path, stamp, tuple(helper_words), aliases_sig(store.aliases))
    if stamp is not None:
        with _CACHE_LOCK:
            cached = _PERF_CACHE.get(key)
        if cached is not None:
            return cached
    reqs = [r for r in store.requests(include_withdrawn=True) if r['status'] != 'disapproved']
    vals = store.values_by_request([r['id'] for r in reqs])
    out = {}
    for r in reqs:
        for sec in _sections(vals[r['id']]).values():
            f = sec['fields']
            if _is_person(f) and not _is_helper(sec['title'], helper_words):
                name = ' '.join(x for x in (_pick(f, 'фамилия', exact=True), _pick(f, 'имя', exact=True)) if x).strip() \
                    or _pick(f, 'фио', exact=True) or _nick(f)
                out.setdefault(r['id'], {})[resolve_key(person_key(f), r['id'], store.aliases)] = name
    if stamp is not None:
        with _CACHE_LOCK:
            _PERF_CACHE.clear()
            _PERF_CACHE[key] = out
    return out


def people(store, topic_ids, statuses, mode='participants', helper_words=DEFAULT_HELPER_WORDS,
           dedupe=False, q=None, stage_limit=2, only_overloaded=False):
    """Люди из секций заявок. mode: participants | helpers | all.
    Строки с участием в сцене больше stage_limit раз помечаются '_warn'."""
    reqs = store.requests(topic_ids, statuses, q)
    vals = store.values_by_request([r['id'] for r in reqs])
    stages = stage_counts(store, helper_words)
    rows = []
    for r in reqs:
        for sec in _sections(vals[r['id']]).values():
            f = sec['fields']
            if not _is_person(f):
                continue
            helper = _is_helper(sec['title'], helper_words)
            if (mode == 'participants' and helper) or (mode == 'helpers' and not helper):
                continue
            key = resolve_key(person_key(f), r['id'], store.aliases)
            st = stages.get(key, [])
            row = OrderedDict([
                ('Фамилия', _pick(f, 'фамилия', exact=True)),
                ('Имя', _pick(f, 'имя', exact=True)),
                ('Отчество', _pick(f, 'отчество', exact=True)),
                ('ФИО', _pick(f, 'фио', exact=True)),
                ('Ник', _nick(f)),
                ('Город', _pick(f, 'город')),
                ('Возраст', _pick(f, 'возраст')),
                ('Телефон', _pick(f, 'телефон')),
                ('E-mail', _pick(f, 'mail', 'почта')),
                ('ВКонтакте', _pick(f, 'вконтакте', 'vk', 'вк ')),
                ('Роль (секция)', sec['title']),
                ('Что делает', _pick(f, *HELPER_TASK_FIELDS) if helper else ''),
            ])
            row.update(request_base_row(r))
            row['Выступлений на сцене'] = len(st)
            row['Все выступления'] = ', '.join(x['code'] for x in st)
            row['_reqs'] = [req_ref(r)]  # заявки этой строки (после объединения — все заявки человека)
            row['_warn'] = len(st) > stage_limit
            age = parse_age(row['Возраст'])
            row['_minor'] = age is not None and age < store.young_age
            row['_key'] = key
            row['_request_id'] = r['id']
            rows.append(row)

    if dedupe:
        merged = OrderedDict()
        for row in rows:
            k = row['_key']
            if k in merged:
                m = merged[k]
                for c in ('Сквозной №', 'Роль (секция)', 'Что делает', 'Код', '№ карточки', 'Номинация', 'Название', '№ заявки', 'Статус',
                          'Город', 'Возраст', 'Телефон', 'E-mail', 'ВКонтакте', 'Ник', 'Аккаунт'):
                    if c in m:
                        m[c] = _join(str(m[c]).split('; ') + [str(row[c])])
                m['Заявок'] += 1
                m['_reqs'] = m['_reqs'] + [x for x in row['_reqs'] if x['id'] not in {y['id'] for y in m['_reqs']}]
                m['_warn'] = m['_warn'] or row['_warn']
                m['_minor'] = m['_minor'] or row['_minor']  # возраст мог быть указан только в одной из заявок
            else:
                m = OrderedDict(row)
                m['Заявок'] = 1
                merged[k] = m
        rows = sorted(merged.values(), key=lambda x: ((x['Фамилия'] or x['ФИО'] or x['Ник']).lower()))
    if only_overloaded:
        rows = [r for r in rows if r['_warn']]
    for r in rows:
        r.pop('_key', None)
    # Убираем пустые колонки (например, «Отчество», если его нигде не спрашивали)
    if rows:
        empty = [k for k in rows[0] if not k.startswith('_') and all(not str(r.get(k) or '') for r in rows)]
        rows = [OrderedDict((k, v) for k, v in r.items() if k not in empty) for r in rows]
    return rows


def key_str(key):
    """Ключ человека строкой — для хранения отметок (переживает обновление базы)."""
    return '|'.join(key)


def checkin_people(store, helper_words=DEFAULT_HELPER_WORDS):
    """Все люди из анкет (кроме отклонённых заявок) — по одному на человека, со всеми его заявками и ролями.
    Для отметок на входе: участник, помощник, автор — как называется секция анкеты.
    Кэшируется, чтобы каждая отметка на входе не перечитывала всю базу."""
    try:
        stamp = os.stat(store.path).st_mtime_ns
    except OSError:
        stamp = None
    seq_sig = tuple(sorted((k, v.get('seq', '')) for k, v in (store.numbering or {}).items()))
    key = (store.path, stamp, tuple(helper_words), store.young_age, tuple(sorted(store.withdrawn)), seq_sig, aliases_sig(store.aliases))
    if stamp is not None:
        with _CACHE_LOCK:
            cached = _CHECKIN_CACHE.get(key)
        if cached is not None:
            return cached
    out = _checkin_people(store, helper_words)
    if stamp is not None:
        with _CACHE_LOCK:
            _CHECKIN_CACHE.clear()
            _CHECKIN_CACHE[key] = out
    return out


def _checkin_people(store, helper_words):
    reqs = [r for r in store.requests(include_withdrawn=True) if r['status'] != 'disapproved']
    vals = store.values_by_request([r['id'] for r in reqs])
    people = OrderedDict()
    for r in reqs:
        secs = _sections(vals[r['id']])
        ft = None
        for sec in secs.values():
            f = sec['fields']
            if not _is_person(f):
                continue
            raw_k = person_key(f)
            if key_str(raw_k).strip('|') in ('fio', 'nick', ''):
                continue  # ни имени, ни ника — не за что зацепиться
            key = key_str(resolve_key(raw_k, r['id'], store.aliases))
            helper = _is_helper(sec['title'], helper_words)
            p = people.get(key)
            if p is None:
                p = people[key] = {'key': key, 'last': '', 'first': '', 'middle': '', 'fio': '', 'nick': '', 'city': '',
                                   'age': '', 'phone': '', 'minor': False, 'reqs': []}
            for field, val in (('last', _pick(f, 'фамилия', exact=True)), ('first', _pick(f, 'имя', exact=True)),
                               ('middle', _pick(f, 'отчество', exact=True)), ('fio', _pick(f, 'фио', exact=True)),
                               ('nick', _nick(f)), ('city', _pick(f, 'город')), ('age', _pick(f, 'возраст')),
                               ('phone', _pick(f, 'телефон'))):
                if val and not p[field]:
                    p[field] = val.strip()
            age = parse_age(_pick(f, 'возраст'))
            p['minor'] = p['minor'] or (age is not None and age < store.young_age)
            ref = req_ref(r)
            if not ref['title']:
                if ft is None:
                    ft = form_title(secs, helper_words)
                ref['title'] = ft
                ref['form_title'] = True
            ref.update(role='помощник' if helper else 'участник', section=sec['title'],
                       task=_pick(f, *HELPER_TASK_FIELDS) if helper else '',
                       withdrawn=r['withdrawn'], seq=r.get('seq', ''), number=r['number'])
            if not any(x['id'] == ref['id'] and x['role'] == ref['role'] for x in p['reqs']):
                p['reqs'].append(ref)
    out = list(people.values())
    for p in out:
        p['name'] = ' '.join(x for x in (p['last'], p['first'], p['middle']) if x) or p['fio'] or p['nick']
    out.sort(key=lambda p: p['name'].lower())
    return out


def attendance(people, marks):
    """Отметки по заявкам: {id заявки: {...}} для поиска и карточки. Только отметки на входе, сайт не участвует.
    Участники и помощники считаются отдельно: заявка готова к выходу, когда пришли все участники;
    недостающий помощник — отдельная пометка. Человек и участник, и помощник в одной заявке — считается участником."""
    out = {}
    for p in people:
        at = (marks.get(p['key']) or {}).get('at', '')
        roles = {}
        for r in p['reqs']:
            if roles.get(r['id']) != 'участник':
                roles[r['id']] = r['role']
        for rid, role in roles.items():
            a = out.setdefault(rid, {'part': 0, 'part_came': 0, 'help': 0, 'help_came': 0, 'missing': [], 'missing_help': []})
            k = 'part' if role == 'участник' else 'help'
            a[k] += 1
            if at:
                a[k + '_came'] += 1
            else:
                a['missing' if k == 'part' else 'missing_help'].append(p['name'])
    return out


def program(store, statuses=('approved',), topic_ids=None, only_scene=True, start=None, gap=0.0, by_number=False, q=None):
    """Программа: сценические заявки блоками по номинациям (или сквозь по номеру, by_number).
    start — 'ЧЧ:ММ' для расчёта времени."""
    reqs = store.requests(topic_ids, statuses, q)
    if only_scene:
        reqs = [r for r in reqs if is_scene(r)]

    def key(r):
        try:
            return (0, int(r['voting_number']))
        except (TypeError, ValueError):
            return (1, 0)
    if by_number:
        reqs.sort(key=key)  # иначе остаётся порядок номинаций из store.requests

    t = None
    if start:
        h, m = start.split(':')
        t = int(h) * 60 + int(m)
    rows = []
    for i, r in enumerate(reqs, 1):
        dur = float(r['default_duration'] or 0)
        row = OrderedDict()
        row['#'] = i
        if t is not None:
            row['Время'] = '%02d:%02d' % divmod(int(round(t)) % (24 * 60), 60)
            t += dur + gap
        row['Номер'] = request_code(r)
        row['Номинация'] = r['nom'] or ''
        row['Название'] = r['voting_title'] or ''
        row['Длительность, мин'] = dur or ''
        row['Аккаунт'] = r['user_title'] or ''
        row['№ заявки'] = r['number'] or ''
        row['_request_id'] = r['id']
        rows.append(row)
    return rows


# ---------------------------------------------------------------- заявка целиком

def request_detail(store, request_id, helper_words=DEFAULT_HELPER_WORDS, stage_limit=2):
    r = store.request(request_id)
    if not r:
        return None
    vals = store.values_by_request([request_id])[request_id]
    stages = stage_counts(store, helper_words)
    sections = OrderedDict()
    files = []
    for v in vals:
        sec = sections.setdefault(v['request_section_id'], {'title': v['section_title'] or '', 'fields': [], 'person': None})
        item = {'title': v['title'], 'value': v['value'] or '', 'type': v['type'] or ''}
        if v['type'] in ('file', 'image') and v['value']:
            try:
                j = json.loads(v['value'])
            except ValueError:
                j = {}
            if isinstance(j, dict):
                item['file_index'] = len(files)
                item['value'] = j.get('link') or j.get('origname') or (str(j.get('filename') or '') + (j.get('fileext') or ''))
                item['link'] = j.get('link')
                item['safe_link'] = safe_url(j.get('link'))
                item['is_image'] = bool(j.get('filename')) and (v['type'] == 'image' or 'fileext' not in j or
                                                                (j.get('fileext') or '').lower() in ('.jpg', '.jpeg', '.png', '.gif', '.webp'))
                files.append(j)
        sec['fields'].append(item)
    for sec in sections.values():
        f = OrderedDict((x['title'], x['value']) for x in sec['fields'] if x['type'] not in ('file', 'image') and x['value'])
        if _is_person(f):
            pk = resolve_key(person_key(f), request_id, store.aliases)
            st = stages.get(pk, [])
            age = parse_age(_pick(f, 'возраст'))
            sec['person'] = {'key': key_str(pk), 'helper': _is_helper(sec['title'], helper_words), 'stages': [x['code'] for x in st],
                             'stage_refs': st, 'warn': len(st) > stage_limit,
                             'minor': age is not None and age < store.young_age, 'age': age}
    d = dict(r)
    d['code'] = request_code(r)
    d['scene'] = is_scene(r)
    # Поля, которые есть в других заявках этой номинации, но в этой не пришли вовсе — тоже «не заполнено».
    # Берём только секции, которые в заявке есть (необязательные секции целиком не требуем), и без галочек.
    known = defaultdict(list)
    for t, sec_title, typ in store.db.execute('''SELECT DISTINCT v.title, v.section_title, v.type FROM [values] v
            JOIN requests r ON r.id = v.request_id WHERE r.topic_id = ? ORDER BY v.rowid''', (r['topic_id'],)):
        if typ != 'checkbox' and 'необязательно' not in (t or '').lower() and t not in known[sec_title]:
            known[sec_title].append(t)
    for sec in sections.values():
        have = {x['title'] for x in sec['fields']}
        for t in known.get(sec['title'], []):
            if t not in have:
                have.add(t)
                sec['fields'].append({'title': t, 'value': '', 'type': 'missing'})
    d['sections'] = list(sections.values())
    d['empty_count'] = sum(1 for sec in d['sections'] for x in sec['fields'] if not str(x['value']).strip())
    return d, files


def request_file(store, request_id, index):
    vals = store.values_by_request([request_id])[request_id]
    files = []
    for v in vals:
        if v['type'] in ('file', 'image') and v['value']:
            try:
                j = json.loads(v['value'])
            except ValueError:
                continue
            if isinstance(j, dict):
                files.append((v, j))
    return files[index] if 0 <= index < len(files) else (None, None)


# ---------------------------------------------------------------- аналитика и проверки

def _duration_minutes(vals):
    """Длительность из поля анкеты «Продолжительность…»/«Длительность…» (минуты или ММ:СС)."""
    for v in vals:
        t = (v['title'] or '').lower()
        if (t.startswith('продолжительность') or t.startswith('длительность')) and v['value']:
            s = str(v['value']).strip().replace(',', '.')
            m = re.match(r'^(\d+):(\d{1,2})$', s)
            if m:
                return int(m.group(1)) + int(m.group(2)) / 60
            m = re.match(r'^(\d+(?:\.\d+)?)', s)
            if m:
                return float(m.group(1))
    return None


def checks(store, helper_words=DEFAULT_HELPER_WORDS, stage_limit=2):
    """Типовые проверки из Cosplay2-Automation (check_tracks.sql, helpers_to_pay.sql, validator.py)."""
    reqs = [r for r in store.requests() if r['status'] != 'disapproved']
    vals = store.values_by_request([r['id'] for r in reqs])
    item = lambda r, note='': {'id': r['id'], 'label': '%s · %s' % (request_code(r) or '№%s' % r['number'], r['voting_title'] or 'без названия'),
                               'nom': r['nom'], 'status': r['status_label'], 'note': note}
    no_files, no_title, many_helpers, no_number = [], [], [], []
    for r in reqs:
        v = vals[r['id']]
        if is_scene(r):
            if not any(x['type'] in ('file', 'image') and x['value'] for x in v):
                no_files.append(item(r))
            if r['status'] == 'approved' and not r['voting_number']:
                no_number.append(item(r))
        if not (r['voting_title'] or '').strip():
            no_title.append(item(r))
        helpers = [s for s in _sections(v).values() if _is_person(s['fields']) and _is_helper(s['title'], helper_words)]
        if len(helpers) > 1:
            many_helpers.append(item(r, 'помощников: %d' % len(helpers)))
    over = []
    for key, st in stage_counts(store, helper_words).items():
        if len(st) > stage_limit:
            name = ' '.join(_clean_key_part(x) for x in key[1:] if x).title() if key[0] == 'fio' else _clean_key_part(key[1])
            over.append({'id': None, 'label': name, 'note': '%d выступлений' % len(st), 'links': st})
    minors = store.minors()
    young = [item(r, 'возраст: %s' % ', '.join(str(x) for x in sorted(minors[r['id']]))) for r in reqs if minors.get(r['id'])]
    return [
        {'title': 'Заявки с участниками младше %d лет' % store.young_age, 'items': young, 'kind': 'minor',
         'desc': 'По полю «Возраст» в анкете. Нужны согласие родителей и сопровождающий.'},
        {'title': 'Больше %d выступлений на сцене' % stage_limit, 'items': over, 'kind': 'over',
         'desc': 'Один человек (по фамилии и имени, иначе по нику) участвует в нескольких сценических заявках.'},
        {'title': 'Сценические заявки без файлов', 'items': no_files, 'kind': 'no_files', 'desc': 'Нет ни одного загруженного файла или ссылки.'},
        {'title': 'Принятые сценические без номера карточки', 'items': no_number, 'kind': 'no_number', 'desc': ''},
        {'title': 'Заявки без названия', 'items': no_title, 'kind': 'no_title', 'desc': ''},
        {'title': 'Больше одного помощника', 'items': many_helpers, 'kind': 'many_helpers', 'desc': 'Помощники — секции, в названии которых есть слово из настроек.'},
        {'title': 'Возможные двойники', 'items': possible_duplicates(store, helper_words), 'kind': 'dupes',
         'desc': 'Один человек мог записаться по-разному (тогда он дважды в «Отметках» и списках), '
                 'или двое тёзок считаются одним. Можно склеить, развести тёзок или скрыть прямо здесь (отмена — в Настройках).'},
    ]


def _digits(phone):
    d = re.sub(r'\D', '', phone or '')
    return d[-10:] if len(d) >= 10 else ''


def possible_duplicates(store, helper_words=DEFAULT_HELPER_WORDS):
    """Подозрения на одного человека под разными ключами (то же имя в другом порядке, тот же телефон или ник)
    и на тёзок под одним ключом (у одного «человека» разные телефоны). Учитывает ручные склейки/разведения."""
    aliases = store.aliases or {}
    ignore_pairs = {tuple(sorted(pair)) for pair in (aliases.get('ignore') or []) if len(pair) >= 2}
    ignore_splits = set(aliases.get('ignore_split') or [])
    reqs = [r for r in store.requests(include_withdrawn=True) if r['status'] != 'disapproved']
    vals = store.values_by_request([r['id'] for r in reqs])
    people = OrderedDict()
    for r in reqs:
        for sec in _sections(vals[r['id']]).values():
            f = sec['fields']
            if not _is_person(f):
                continue
            raw_k = person_key(f)
            if not any(raw_k[1:]):
                continue
            key = resolve_key(raw_k, r['id'], aliases)
            p = people.setdefault(key, {'names': [], 'phones': set(), 'nicks': set(), 'refs': OrderedDict(), 'by_phone': defaultdict(list)})
            name = ' '.join(x for x in (_pick(f, 'фамилия', exact=True), _pick(f, 'имя', exact=True)) if x.strip()) \
                or _pick(f, 'фио', exact=True) or _nick(f)
            if name.strip() and name.strip() not in p['names']:
                p['names'].append(name.strip())
            ph = _digits(_pick(f, 'телефон'))
            if ph:
                p['phones'].add(ph)
                if r['id'] not in p['by_phone'][ph]:
                    p['by_phone'][ph].append(r['id'])
            n = _nick(f).strip().lower()
            if n:
                p['nicks'].add(n)
            p['refs'].setdefault(r['id'], req_ref(r))
    out, seen = [], set()

    def add(keys, why):
        keys = tuple(sorted(set(keys)))
        if len(keys) < 2 or keys in seen:
            return
        # Если ключи различаются только суффиксом #sN (уже разведённые тёзки) — не склеиваем обратно
        if len({tuple(_clean_key_part(x) for x in k) for k in keys}) < 2:
            return
        kstrs = tuple(sorted(key_str(k) for k in keys))
        if all((kstrs[i], kstrs[j]) in ignore_pairs for i in range(len(kstrs)) for j in range(i + 1, len(kstrs))):
            return
        seen.add(keys)
        refs = OrderedDict()
        for k in keys:
            refs.update(people[k]['refs'])
        out.append({'id': None, 'label': ' / '.join(people[k]['names'][0] for k in keys if people[k]['names']),
                    'note': why, 'links': list(refs.values()), 'dup_kind': 'merge', 'keys': list(kstrs)})

    groups = defaultdict(lambda: defaultdict(list))
    for k, p in people.items():
        if k[0] == 'fio':
            groups['order'][tuple(sorted(_clean_key_part(x) for x in k[1:] if x))].append(k)
        for ph in p['phones']:
            groups['phone'][ph].append(k)
        for n in p['nicks']:
            groups['nick'][n].append(k)
    for kind, why in (('order', 'имя и фамилия в другом порядке'), ('phone', 'один телефон'), ('nick', 'один ник')):
        for keys in groups[kind].values():
            add(keys, why)
    for k, p in people.items():
        ks = key_str(k)
        if len(p['phones']) > 1 and ks not in ignore_splits:
            ph_groups = [rids for _, rids in sorted(p['by_phone'].items())]
            out.append({'id': None, 'label': p['names'][0] if p['names'] else ' '.join(_clean_key_part(x) for x in k[1:]),
                        'note': 'разные телефоны в заявках — возможно, тёзки', 'links': list(p['refs'].values()),
                        'dup_kind': 'split', 'key': ks, 'groups': ph_groups})
    return out


def analytics(store):
    topics = {t['id']: t for t in store.topics()}
    stats = OrderedDict()
    for t in topics.values():
        stats[t['id']] = {'id': t['id'], 'code': t['card_code'], 'title': t['title'], 'total': 0,
                          'by_status': defaultdict(int), 'minutes': 0.0, 'scene': is_scene(t)}
    reqs = store.requests()
    vals = store.values_by_request([r['id'] for r in reqs if r['status'] == 'approved' and is_scene(r)])
    for r in reqs:
        s = stats.setdefault(r['topic_id'], {'id': r['topic_id'], 'code': '', 'title': str(r['topic_id']), 'total': 0,
                                             'by_status': defaultdict(int), 'minutes': 0.0, 'scene': False})
        s['total'] += 1
        s['by_status'][r['status']] += 1
        if r['status'] == 'approved' and is_scene(r):
            dur = _duration_minutes(vals[r['id']])
            s['minutes'] += dur if dur is not None else float(r['default_duration'] or 0)
    days = defaultdict(int)
    for row in store.db.execute('SELECT substr(update_time, 1, 10) d, COUNT(*) FROM requests GROUP BY d ORDER BY d'):
        if row[0]:
            days[row[0]] += row[1]
    return {
        'topics': [dict(s, by_status=dict(s['by_status']), minutes=round(s['minutes'], 1)) for s in stats.values()],
        'statuses': store.statuses(),
        'updated_by_day': [{'day': d, 'n': n} for d, n in sorted(days.items())],
        'synced_at': store.setting('_synced_at'),
        'event_title': store.setting('title') or store.setting('name'),
    }


# ---------------------------------------------------------------- аудитория

def _norm_label(v):
    v = re.sub(r'\s+', ' ', str(v or '')).strip().strip('.,;"«»\'')
    return v


# Частые фэндомы, которые пишут по-разному. Ключ — буквы без пробелов и знаков в нижнем регистре.
FANDOM_ALIASES = {
    'Genshin Impact': ['genshinimpact', 'геншинимпакт', 'геншин', 'genshin'],
    'Honkai: Star Rail': ['honkaistarrail', 'хонкайстаррейл', 'хонкайстаррэил', 'хонкайстаррэйл', 'hsr', 'хср'],
    'Zenless Zone Zero': ['zenlesszonezero', 'зенлесззонзиро', 'ззз', 'zzz'],
    'Identity V': ['identityv', 'идентитиv', 'идентитипять', 'идентити5', 'identity5'],
    'Благословение небожителей': ['благословениенебожителей', 'бн', 'tgcf', 'heavenofficialsblessing'],
    'Магистр дьявольского культа': ['магистрдьявольскогокульта', 'мдк', 'mdzs'],
    'Alien Stage': ['alienstage', 'алиенстейдж', 'инопланетнаясцена'],
    'Arcane': ['arcane', 'аркейн', 'arcaneleagueoflegends'],
    'Mobile Legends': ['mobilelegends', 'mobilelegendsbangbang', 'мобайллегендс'],
}
_ALIAS = {k: label for label, keys in FANDOM_ALIASES.items() for k in keys}


def fandom_key(v):
    k = re.sub(r'[^0-9a-zа-яё]', '', (v or '').lower().replace('ё', 'е'))
    return _ALIAS.get(k, k)


def _top(counter, labels, n=20):
    return [{'label': labels[k], 'n': c} for k, c in counter.most_common(n)]


def audience(store, helper_words=DEFAULT_HELPER_WORDS):
    """Кто участвует: города, возраст, фэндомы, персонажи — по уникальным людям в непринятых-отклонённых заявках."""
    from collections import Counter
    reqs = [r for r in store.requests() if r['status'] != 'disapproved']
    vals = store.values_by_request([r['id'] for r in reqs])
    people_seen = {}
    cities, city_l = Counter(), {}
    fandoms, fandom_l = Counter(), {}
    chars, char_l = Counter(), {}
    ages = []
    announce = 0
    vk = set()
    by_nom = Counter()
    for r in reqs:
        v = vals[r['id']]
        req_fandoms = set()
        for x in v:
            t = (x['title'] or '').lower()
            if not x['value'] or x['type'] in ('file', 'image'):
                continue
            if t.startswith('откуда персонаж') or t.startswith('фэндом') or t.startswith('фандом'):
                for part in re.split(r'[;/]|\s\|\s', x['value']):
                    lab = _norm_label(part)
                    if lab:
                        k = fandom_key(lab)
                        req_fandoms.add(k)
                        fandom_l.setdefault(k, k if k in FANDOM_ALIASES else lab)
            elif t == 'персонаж' or t.startswith('имя персонажа'):
                lab = _norm_label(x['value'])
                chars[lab.lower()] += 1
                char_l.setdefault(lab.lower(), lab)
            elif 'анонс' in t:
                announce += 1
        for f in req_fandoms:
            fandoms[f] += 1
        for sec in _sections(v).values():
            f = sec['fields']
            if not _is_person(f) or _is_helper(sec['title'], helper_words):
                continue
            key = person_key(f)
            by_nom[r['nom']] += 1
            if key in people_seen:
                continue
            people_seen[key] = True
            city = _norm_label(_pick(f, 'город'))
            if city:
                for c in re.split(r',\s*', city):  # «Нижний Новгород, Бор» в групповых заявках
                    c = re.sub(r'^г\.?\s*', '', c).strip()
                    if c:
                        cities[c.lower()] += 1
                        city_l.setdefault(c.lower(), c)
            age = parse_age(_pick(f, 'возраст'))
            if age is not None and 3 <= age <= 99:
                ages.append(age)
            link = _pick(f, 'вконтакте', 'vk')
            if link:
                vk.add(link.strip().lower())
    buckets = [('до 12', 0, 11), ('12–13', 12, 13), ('14–15', 14, 15), ('16–17', 16, 17), ('18–20', 18, 20),
               ('21–25', 21, 25), ('26–30', 26, 30), ('31–40', 31, 40), ('старше 40', 41, 200)]
    home = cities.most_common(1)[0][0] if cities else None
    return {
        'people': len(people_seen),
        'requests': len(reqs),
        'minors': sum(1 for a in ages if a < store.young_age),
        'young_age': store.young_age,
        'age_median': sorted(ages)[len(ages) // 2] if ages else None,
        'ages_known': len(ages),
        'home_city': city_l.get(home),
        'guests': sum(n for c, n in cities.items() if c != home),
        'city_count': len(cities),
        'cities': _top(cities, city_l, 25),
        'ages': [{'label': b, 'n': sum(1 for a in ages if lo <= a <= hi), 'minor': hi < store.young_age} for b, lo, hi in buckets],
        'fandoms': _top(fandoms, fandom_l, 25),
        'characters': _top(chars, char_l, 20),
        'fandom_count': len(fandoms),
        'announce_links': announce,
        'vk_profiles': len(vk),
        'people_by_nom': [{'label': k, 'n': n} for k, n in by_nom.most_common()],
    }


# ---------------------------------------------------------------- номера карточек

# Поля карточки, которые сайт заполняет кнопкой «Auto» в панели координатора.
# kind: (поле заявки, правило номинации или None, подпись)
CARD_FIELDS = OrderedDict([
    ('number', ('voting_number', None, 'Номер карточки')),
    ('title', ('voting_title', 'card_name_rule', 'Наименование карточки')),
    ('announcement', ('announcement_title', 'card_announcement_rule', 'Строка для ведущих')),
    ('diplom', ('diplom_title', 'card_diplom_rule', 'Строка для диплома')),
])


def _blank(v):
    return v is None or str(v).strip() == ''


def card_plan(store, kinds, statuses=('approved',), topic_ids=None, overwrite=False):
    """Заявки, где сайт может заполнить выбранные поля карточки.
    По умолчанию (overwrite=False) берём только пустые поля (и неизвестные строки для ведущих/диплома).
    При overwrite=True включаем и уже заполненные поля (список overwrite) — они будут принудительно перезаписаны.
    Поле без правила в номинации пропускаем, как сайт."""
    rules = {r['id']: dict(r) for r in store.db.execute(
        'SELECT id, card_name_rule, card_announcement_rule, card_diplom_rule FROM list')}
    reqs = store.requests(topic_ids, list(statuses) or None, include_withdrawn=True)
    reqs.sort(key=lambda r: (r['topic_id'], int(r['number'] or 0), r['id']))
    out = []
    for r in reqs:
        rule = rules.get(r['topic_id']) or {}
        todo, unknown, over = [], [], []
        for k in kinds:
            field, rule_key, _ = CARD_FIELDS[k]
            if rule_key and _blank(rule.get(rule_key)):
                continue
            if field in r:
                if _blank(r[field]):
                    todo.append(k)
                elif overwrite:
                    over.append(k)
            else:
                if overwrite:
                    over.append(k)
                else:
                    unknown.append(k)
        if todo or unknown or over:
            out.append({'id': r['id'], 'topic_id': r['topic_id'], 'code': r['card_code'] or '', 'nom': r['nom'] or '',
                        'number': r['number'], 'voting_number': r['voting_number'],
                        'title': r['voting_title'] or r['user_title'] or '', 'status': r['status'],
                        'status_label': r['status_label'], 'todo': todo, 'unknown': unknown, 'overwrite': over})
    return out
