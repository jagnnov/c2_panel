"""Клиент API Cosplay2 (по мотивам Cosplay2-Automation/lib/api.py)."""

import binascii
import gzip
import http.client
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
from urllib.error import HTTPError, URLError

USER_AGENT = 'C2Panel/1.0 (+https://github.com/Himura2la/Cosplay2-Automation)'



BUSY_CODES = (429, 502, 503, 504)  # «сайт занят»: чтение повторяем
BUSY_RETRIES = 4


SITE_FILES_AT_ONCE = 2
SITE_FILES = threading.BoundedSemaphore(SITE_FILES_AT_ONCE)
_BUSY = {'until': 0.0}
_BUSY_LOCK = threading.Lock()


def _site_busy(seconds):
    """Сайт ответил «занят»: пауза для всех запросов программы, а не только для этого — и подождать её."""
    with _BUSY_LOCK:
        _BUSY['until'] = max(_BUSY['until'], time.time() + seconds)
    _wait_site()


def _wait_site():
    left = _BUSY['until'] - time.time()
    if left > 0:
        time.sleep(left)


class _Held:
    """Ответ с файлом сайта, занимающий место в общей очереди SITE_FILES до закрытия."""

    def __init__(self, r):
        self._r = r
        self.headers = r.headers
        self._lock = threading.Lock()

    def read(self, *a):
        return self._r.read(*a)

    def close(self):
        with self._lock:
            r, self._r = self._r, None
        if r is not None:
            try:
                r.close()
            finally:
                SITE_FILES.release()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        self.close()


def _busy_pause(e, n):
    """Пауза перед повтором: Retry-After сайта (не дольше 5 с) или 0.7, 1.4, 2.1… с."""
    try:
        return min(5.0, float(e.headers.get('Retry-After')))
    except (TypeError, ValueError):
        return 0.7 * n

class C2Error(Exception):
    pass


def parse_event(text):
    """Принимает 'ff26summer', 'ff26summer.cosplay2.ru' или полный URL и возвращает поддомен."""
    text = (text or '').strip()
    if not text:
        raise C2Error('Не указан адрес мероприятия')
    if '://' not in text:
        text = 'https://' + text
    host = urllib.parse.urlparse(text).hostname or ''
    sub = host.split('.')[0] if host.endswith('cosplay2.ru') else host
    if not re.fullmatch(r'[a-z0-9-]+', sub or ''):
        raise C2Error('Не получилось распознать адрес мероприятия: %s' % text)
    return sub


def _error_text(e):
    """Что сайт написал в ответе с ошибкой — чтобы было понятно, что ему не понравилось."""
    try:
        body = e.read().decode('utf-8-sig', errors='replace').strip()
    except Exception:  # noqa: BLE001
        return ''
    try:
        j = json.loads(body)
        body = j.get('message') or j.get('error') or body if isinstance(j, dict) else body
    except ValueError:
        body = re.sub(r'<[^>]+>', ' ', body)
    body = re.sub(r'\s+', ' ', str(body)).strip()
    return (' — ' + body[:300]) if body else ''


def _check_action(method, text):
    """Ответ на действие: если сайт прислал JSON с ошибкой — это ошибка, иначе успех."""
    try:
        j = json.loads(text)
    except ValueError:
        return text
    if isinstance(j, dict) and (j.get('error') or j.get('success') is False):
        raise C2Error('%s: %s' % (method, j.get('message') or j.get('error')))
    return j


# Как ходить на сайт: через системный прокси/VPN или напрямую. В режиме auto пробуем оба пути
# и дальше пользуемся тем, что сработал (VPN-клиенты иногда обрывают TLS к cosplay2: «EOF occurred…»).
_ROUTE = {'mode': 'auto', 'working': None}
_OPENERS = {'proxy': urllib.request.build_opener(),
            'direct': urllib.request.build_opener(urllib.request.ProxyHandler({}))}
ROUTE_LABELS = {'proxy': 'через системный прокси/VPN', 'direct': 'напрямую'}
_NETWORK_ERRORS = (URLError, OSError, http.client.HTTPException, ssl.SSLError, socket.timeout)


def set_route(mode):
    mode = mode if mode in ('auto', 'proxy', 'direct') else 'auto'
    if mode != _ROUTE['mode']:
        _ROUTE.update(mode=mode, working=None)


def system_proxy():
    p = urllib.request.getproxies()
    return p.get('https') or p.get('http') or ''


def route_state():
    return {'mode': _ROUTE['mode'], 'working': _ROUTE['working'], 'system_proxy': system_proxy()}


def _routes():
    if _ROUTE['mode'] in ('proxy', 'direct'):
        return [_ROUTE['mode']]
    if not system_proxy():
        return ['direct']
    first = _ROUTE['working'] or 'proxy'
    return [first, 'direct' if first == 'proxy' else 'proxy']


def _reason(e):
    r = getattr(e, 'reason', e)
    return str(r) or r.__class__.__name__


class C2Client:
    def __init__(self, event, api_key, api_secret, timeout=60):
        self.event = event
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout = timeout
        self.wid = binascii.b2a_hex(os.urandom(8)).decode()
        # Для тестов можно подменить сервер: C2_BASE_URL=http://127.0.0.1:9000
        self.base = os.environ.get('C2_BASE_URL') or 'https://%s.cosplay2.ru' % event

    def _headers(self):
        return {
            'X-API-Key': self.api_key,
            'X-API-Secret': self.api_secret,
            'Content-Type': 'application/json',
            'User-Agent': USER_AGENT,
            'Accept-Encoding': 'gzip',  # сайт сжимает ответы: «поля заявок» 6 МБ → 0,6 МБ
        }

    def call(self, method, params=None, raw=False):
        """raw=True — для действий, где сайт отвечает не JSON (set_status, add_comment): вернуть текст ответа."""
        url = '%s/api/%s' % (self.base, method)
        data = json.dumps(params).encode('utf-8') if params is not None else None
        req = urllib.request.Request(url, data, self._headers())
        try:
            # действия (raw: статус, комментарий) не повторяем — иначе можно отправить дважды;
            # чтение (raw=False, включая POST requests/get и requests/get_comments) повторяем и при 503
            text = self._open(req, retry=not raw, read=True, retry_busy=not raw).decode('utf-8-sig')
            return _check_action(method, text) if raw else json.loads(text)
        except HTTPError as e:
            if e.code in (401, 403):
                raise C2Error('Доступ запрещён (%s). Проверьте токен и адрес мероприятия.' % e.code)
            raise C2Error('Ошибка API %s: HTTP %s%s' % (method, e.code, _error_text(e)))
        except ValueError:
            raise C2Error('API %s вернул не JSON. Возможно, токен неверный.' % method)

    def _open(self, req, retry=True, read=False, retry_busy=None):
        """Открыть запрос с повторами при обрывах связи и обходом прокси (см. _ROUTE).
        read=True — сразу прочитать ответ целиком (обрыв посреди ответа тоже повторяется).
        Сайт ограничивает одновременные запросы и временами отвечает 503, хотя работает:
        чтение (GET или явно помеченный retry_busy=True) повторяется после паузы, запись — никогда."""
        can_busy = retry and (req.get_method() == 'GET' if retry_busy is None else bool(retry_busy))
        busy = 0
        while True:
            if retry:
                _wait_site()
            try:
                return self._open_once(req, retry, read)
            except HTTPError as e:
                if not (can_busy and e.code in BUSY_CODES and busy < BUSY_RETRIES):
                    raise
                busy += 1
                e.close()
                _site_busy(_busy_pause(e, busy))

    def _open_once(self, req, retry, read):
        attempts = 3 if retry else 1
        routes = _routes() if retry else _routes()[:1]
        tried = []
        last = None
        for attempt in range(attempts):
            for route in routes:
                try:
                    r = _OPENERS[route].open(req, timeout=self.timeout)
                    if read:
                        with r:
                            gz = 'gzip' in (r.headers.get('Content-Encoding') or '')
                            r = r.read()
                        if gz:
                            r = gzip.decompress(r)
                    if _ROUTE['mode'] == 'auto':
                        _ROUTE['working'] = route
                    return r
                except HTTPError:
                    raise
                except _NETWORK_ERRORS as e:
                    last = e
                    if route not in tried:
                        tried.append(route)
            if attempt < attempts - 1:
                time.sleep(1.5 * (attempt + 1))
        how = ' и '.join(ROUTE_LABELS[t] for t in tried)
        hint = (' Похоже, мешает VPN/прокси (%s): попробуйте выключить его или выбрать «напрямую» '
                'в ⚙ Настройки → Подключение к сайту.' % system_proxy()) if system_proxy() else ''
        raise C2Error('Нет связи с %s (%s, попыток: %d): %s.%s' % (self.base, how, attempts, _reason(last), hint))

    # --- наборы данных ---
    def settings(self):
        return self.call('events/get_settings')

    def topics(self):
        return self.call('topics/get_list')

    def requests(self):
        return self.call('topics/get_all_requests')

    def values(self):
        return self.call('requests/get_all_values')

    def request_details(self, request_id):
        return self.call('requests/get', {'request_id': request_id})

    def plan(self):
        """Расписание из «Планирования расписания» (то же, что грузит страница сайта)."""
        res = self.call('events/get_plan')
        raw = res.get('plan') if isinstance(res, dict) else None
        if not raw:
            return []
        return json.loads(raw) if isinstance(raw, str) else raw

    def planner_requests(self):
        """Заявки с длительностью и участники — то, что грузит конструктор расписания на сайте."""
        return self.call('topics/get_req_for_planner')

    def save_plan(self, tree):
        """Записать расписание целиком (как кнопка «Сохранить» в «Планировании расписания»).
        Не повторяется при обрыве: результат проверяем, перечитав расписание."""
        return self.call('events/save_plan', {'plan': json.dumps(tree, ensure_ascii=False)}, raw=True)

    def comments(self, request_id):
        res = self.call('requests/get_comments', {'request_id': int(request_id)})
        if isinstance(res, dict) and 'comments' not in res and res.get('message'):
            raise C2Error(res['message'])
        return res.get('comments', []) if isinstance(res, dict) else []

    def add_comment(self, request_id, text, email=True, sms=False):
        """Комментарий к заявке от имени владельца токена (как broadcaster.py)."""
        # сайт отвечает не JSON, как и в broadcaster.py (json_response=False)
        return self.call('requests/add_comment', {'request_id': int(request_id), 'comment': text,
                                                 'email': bool(email), 'sms': bool(sms), 'wid': self.wid}, raw=True)

    def set_voting_number(self, request_id, number):
        """Номер карточки (voting_number) — как numberer.py из Cosplay2-Automation и карточка заявки на сайте."""
        return self.call('requests/save_data', {'request_id': int(request_id), 'field': 'voting_number',
                                                'data': str(number), 'wid': self.wid}, raw=True)

    def save_request_value(self, request_id, field, value):
        """Поле карточки (voting_title, announcement_title, diplom_title, …) — тот же запрос, что при ручной правке
        в панели координатора на сайте."""
        return self.call('requests/save_data', {'request_id': int(request_id), 'field': field,
                                                'data': str(value), 'wid': self.wid}, raw=True)

    CARD_GENERATORS = {'number': 'generate_voting_num', 'title': 'generate_card_title',
                       'announcement': 'generate_card_announcement', 'diplom': 'generate_card_diplom'}

    def generate_card_field(self, request_id, kind):
        """Кнопка «Auto» в панели координатора: сайт сам строит значение по правилу номинации и сохраняет его.
        Возвращает новое значение. Это запись — не повторяем."""
        url = '%s/api/requests/%s' % (self.base, self.CARD_GENERATORS[kind])
        req = urllib.request.Request(url, json.dumps({'request_id': int(request_id)}).encode('utf-8'), self._headers())
        try:
            text = self._open(req, retry=False, read=True).decode('utf-8-sig')
        except HTTPError as e:
            raise C2Error('Ошибка API %s: HTTP %s%s' % (self.CARD_GENERATORS[kind], e.code, _error_text(e)))
        try:
            res = json.loads(text)
        except ValueError:
            raise C2Error('сайт ответил не JSON: %s' % text[:200])
        if not isinstance(res, dict):
            raise C2Error('неожиданный ответ сайта: %s' % text[:200])
        value = res.get('voting_number') if kind == 'number' else res.get('text')
        return '' if value is None else str(value)

    def set_status(self, request_id, status):
        """Тот же запрос, что делает кабинет организатора при смене статуса."""
        return self.call('requests/set_status', {'request_id': int(request_id), 'status': status, 'wid': self.wid}, raw=True)

    # --- файлы ---
    def upload_url(self, event_id, request_id, filename, is_image, size=''):
        """size='medium' — уменьшенная копия картинки (500 px), которую сайт делает сам."""
        path = '/uploads/%d/%d/%s' % (int(event_id), int(request_id), urllib.parse.quote(filename))
        if is_image:
            path += ('_' + size if size else '') + '.jpg'  # так устроено хранилище cosplay2
        return self.base + path

    def request_page(self, request_id):
        return 'https://%s.cosplay2.ru/orgs/requests/request/%s' % (self.event, request_id)

    def open_download(self, url):
        headers = {'User-Agent': USER_AGENT}
        if url.startswith(self.base):
            headers.update({'X-API-Key': self.api_key, 'X-API-Secret': self.api_secret})
        req = urllib.request.Request(url, headers=headers)
        if not url.startswith(self.base):
            try:
                return self._open(req)
            except C2Error as e:
                raise URLError(str(e))
        # файлы сайта — общая очередь на всю программу (карточки, скачивание медиа): не больше
        # SITE_FILES_AT_ONCE сразу. Место в очереди освобождается, когда файл дочитан и закрыт.
        SITE_FILES.acquire()
        try:
            r = self._open_site_file(req, url)
        except BaseException:
            SITE_FILES.release()
            raise
        return _Held(r)

    def _open_site_file(self, req, url):
        # перегруженный сайт вместо файла отдаёт страницу «Технические работы» с кодом 200 —
        # это не файл участника: повторяем после паузы, иначе сохранили бы её как фото или фонограмму
        stub = url.startswith(self.base + '/uploads/') and not url.lower().endswith(('.htm', '.html'))
        for n in range(1, BUSY_RETRIES + 2):
            try:
                r = self._open(req)
            except C2Error as e:
                raise URLError(str(e))
            if not (stub and (r.headers.get('Content-Type') or '').startswith('text/html')):
                return r
            r.close()
            if n > BUSY_RETRIES:
                raise URLError('сайт перегружен и вместо файла отдаёт страницу «Технические работы» — попробуйте позже')
            _site_busy(0.7 * n)
