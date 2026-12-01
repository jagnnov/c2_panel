"""Поддельный cosplay2 для проверки C2Panel без доступа к настоящему сайту.

python dev/mock_server.py  → http://127.0.0.1:9000 ; запуск панели: C2_BASE_URL=http://127.0.0.1:9000 python app.py
Ключ: ak_test / as_test
"""

import json
import os
import random
import re
import struct
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

random.seed(1)
TOPICS = [
    {'id': 1, 'card_code': 'CS', 'title': 'Косплей-шоу', 'default_duration': 3, 'order': 1},
    {'id': 2, 'card_code': 'D', 'title': 'Танцы', 'default_duration': 4, 'order': 2},
    {'id': 3, 'card_code': 'ART', 'title': 'Арт', 'default_duration': 0, 'order': 3},
    {'id': 4, 'card_code': 'V', 'title': 'Волонтёры', 'default_duration': 0, 'order': 4},
    {'id': 5, 'card_code': 'DF', 'title': 'Одиночное дефиле', 'default_duration': 2, 'order': 5},
    {'id': 6, 'card_code': 'K', 'title': 'Караоке', 'default_duration': 4, 'order': 6},
]
COMMENTS = {}
SAVED = {}
NAMES = [('Иванова', 'Анна', 'Kitsune'), ('Петров', 'Олег', 'Ronin'), ('Сидорова', 'Мария', 'Mari'),
         ('Ким', 'Алексей', 'Lexx'), ('Орлова', 'Дарья', 'Dasha'), ('Смирнов', 'Иван', 'Vanya')]
STATUSES = ['approved', 'approved', 'approved', 'pending', 'disapproved']
REQUESTS, VALUES = [], []
rid, sid = 1000, 5000
for t in TOPICS:
    for k in (range(1, 5) if t['id'] < 5 else (1, 2)):
        rid += 1
        st = 'approved' if t['id'] >= 5 else STATUSES[(rid + k) % len(STATUSES)]
        title = '%s: номер %d' % (t['title'], k) if t['id'] != 4 else ''
        REQUESTS.append({'id': rid, 'topic_id': t['id'], 'number': k, 'voting_number': k if st == 'approved' else None,
                         'voting_title': title, 'status': st, 'user_id': rid, 'user_title': NAMES[k][2],
                         'update_time': '2026-06-%02d 12:00:00' % (k + t['id'])})
        people = [('Самый ответственный участник', NAMES[k])] + ([('Помощник', NAMES[(k + 2) % 6])] if t['id'] in (1, 2) else [])
        for sec, (ln, fn, nick) in people:
            sid += 1
            for ft, fv in [('Фамилия', ln), ('Имя', fn), ('Ник', nick), ('Город', 'Москва'), ('Мобильный телефон', '+7900%07d' % sid)]:
                VALUES.append({'request_id': rid, 'request_section_id': sid, 'section_title': sec, 'title': ft, 'value': fv, 'type': 'text'})
        sid += 1
        if t['id'] in (1, 2, 5, 6):
            VALUES.append({'request_id': rid, 'request_section_id': sid, 'section_title': 'Материалы', 'title': 'Продолжительность (мин)',
                           'value': '2:30', 'type': 'text'})
        if t['id'] in (1, 2, 5):
            VALUES.append({'request_id': rid, 'request_section_id': sid, 'section_title': 'Материалы', 'title': 'Фонограмма',
                           'value': json.dumps({'filename': 'f%d_track' % rid, 'fileext': '.wav'}), 'type': 'file'})
            VALUES.append({'request_id': rid, 'request_section_id': sid, 'section_title': 'Материалы', 'title': 'Фото костюма',
                           'value': json.dumps({'filename': 'f%d_photo' % rid}), 'type': 'image'})
            if k == 2:
                VALUES.append({'request_id': rid, 'request_section_id': sid, 'section_title': 'Материалы', 'title': 'Видео на экран',
                               'value': json.dumps({'link': 'https://example.com/video/%d' % rid}), 'type': 'file'})
        if t['id'] == 3:
            VALUES.append({'request_id': rid, 'request_section_id': sid, 'section_title': 'Работа', 'title': 'Изображение работы',
                           'value': json.dumps({'filename': 'art%d' % rid}), 'type': 'image'})


def _wav(sec, rate=8000):
    data = b'\x80' * (rate * sec)
    return (b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, 1, rate, rate, 1, 8)
            + b'data' + struct.pack('<I', len(data)) + data)


class H(BaseHTTPRequestHandler):
    def _auth(self):
        return self.headers.get('X-API-Key') == 'ak_test' and self.headers.get('X-API-Secret') == 'as_test'

    def _json(self, obj):
        b = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _text(self, text):
        b = text.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=UTF-8')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n) or b'{}') if n else {}
        p = self.path.split('?')[0]
        if not self._auth():
            self.send_response(403)
            self.end_headers()
            return
        if p == '/api/requests/get_comments':
            time.sleep(float(os.environ.get('MOCK_COMMENTS_DELAY', 0)))  # имитация медленного сайта/VPN
            return self._json({'comments': COMMENTS.get(body['request_id'], [
                {'user_id': 1, 'user_title': 'Участник', 'content': 'Здравствуйте! Трек загрузили.', 'creationtime': '2026-06-01 10:00:00'}])})
        if p == '/api/events/save_plan':  # как на сайте: хранит строку целиком
            SAVED['plan'] = body['plan']
            print('SAVE_PLAN', len(body['plan']), flush=True)
            return self._text('')
        if p == '/api/requests/set_status':
            for r in REQUESTS:
                if r['id'] == body['request_id']:
                    r['status'] = body['status']
            return self._text('OK')
        if p == '/api/requests/save_data':
            for r in REQUESTS:
                if r['id'] == body['request_id'] and body['field'] in ('status', 'voting_number'):
                    r[body['field']] = body['data']
            return self._json({'success': True})
        if p == '/api/requests/get':
            r = next((r for r in REQUESTS if r['id'] == body['request_id']), None)
            vals = [v for v in VALUES if v['request_id'] == body['request_id']]
            secs, fields, reqsecs, reqvals = {}, {}, [], []
            for v in vals:
                sid = secs.setdefault(v['section_title'], 100 + len(secs))
                fid = fields.setdefault((sid, v['title']), {'id': 500 + len(fields), 'section_id': sid, 'title': v['title'],
                                                            'type': v['type'] if v['type'] != 'text' else 'text', 'order': len(fields),
                                                            'hint': '', 'data': None})['id']
                if not any(x['id'] == v['request_section_id'] for x in reqsecs):
                    reqsecs.append({'id': v['request_section_id'], 'request_id': v['request_id'], 'topic_section_id': sid, 'order': 0})
                reqvals.append({'id': 9000 + VALUES.index(v), 'request_id': v['request_id'], 'request_section_id': v['request_section_id'],
                                'topic_field_id': fid, 'value': v['value']})
            sections = [{'id': i, 'title': t, 'order': i} for t, i in secs.items()]
            return self._json({'message': 'ok', 'editEnabled': True, 'request': r, 'sections': sections,
                               'fields': list(fields.values()), 'reqsections': reqsecs, 'reqvalues': reqvals})
        if p == '/api/requests/add_comment':
            COMMENTS.setdefault(body['request_id'], []).append(
                {'user_id': 2, 'user_title': 'Организатор (API)', 'content': body['comment'], 'creationtime': '2026-10-26 12:00:00'})
            print('COMMENT', body['request_id'], body['email'], body['sms'], body['comment'][:40], flush=True)
            return self._text('')  # настоящий сайт отвечает не JSON
        self.do_GET()

    def do_GET(self):
        p = self.path.split('?')[0]
        if p.startswith('/uploads/'):
            body = ('fake file %s\n' % p).encode() * 2000
            m = re.search(r'f(\d+)_track', p)
            if m:  # фонограмма — настоящий WAV, длительность зависит от заявки (2:30 или 3:20)
                body = _wav(150 if int(m.group(1)) % 3 else 200)
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if not self._auth():
            self.send_response(403)
            self.end_headers()
            return
        if p == '/api/topics/get_req_for_planner':
            reqs = [dict({k: r[k] for k in ('id', 'topic_id', 'number', 'status', 'user_id', 'user_title', 'voting_number', 'voting_title')},
                         duration=(2.5 if r['id'] % 2 else None)) for r in REQUESTS]
            members = [{'request_id': v['request_id'], 'fio': v['value'], 'title': '', 'city': 'Москва', 'user_id': 1}
                       for v in VALUES if v['title'] == 'Фамилия']
            return self._json({'requests': reqs, 'members': members})
        if p == '/api/events/get_plan' and SAVED.get('plan'):
            return self._json({'message': 'ok', 'plan': SAVED['plan']})
        if p == '/api/events/get_plan':
            t0 = 1787399400000  # 11:50
            nodes, t = [], t0
            for tp in TOPICS:
                kids = []
                for r in REQUESTS:
                    if r['topic_id'] == tp['id'] and r['status'] == 'approved' and tp['default_duration']:
                        kids.append({'uid': 'u%d' % r['id'], 'type': 'request', 'request_id': r['id'], 'card_code': tp['card_code'],
                                     'title': '%s %s, %s' % (tp['card_code'], r['voting_number'], r['voting_title']),
                                     'time_start': t, 'time_end': t + 120000})
                        t += 120000
                if kids:
                    nodes.append({'uid': 't%d' % tp['id'], 'type': 'topic', 'topic_id': tp['id'], 'title': tp['title'], 'nodes': kids, 'time_start': kids[0]['time_start']})
            nodes.insert(0, {'uid': 'open', 'type': 'event', 'title': 'Открытие', 'time_start': t0 - 1200000})
            tree = [{'uid': 'd1', 'type': 'day', 'title': 'День 1', 'date_start': 1787367600000,
                     'nodes': [{'uid': 'pl', 'type': 'place', 'title': 'Место', 'nodes': nodes}]}]
            return self._json({'message': 'ok', 'plan': json.dumps(tree, ensure_ascii=False)})
        data = {
            '/api/events/get_settings': {'event': {'id': 777, 'subdomain': 'ff26summer', 'title': 'FF 2026 Summer (тест)'}},
            '/api/topics/get_list': TOPICS,
            '/api/topics/get_all_requests': REQUESTS,
            '/api/requests/get_all_values': VALUES,
        }.get(p)
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        self._json(data)

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    print('mock cosplay2 on http://127.0.0.1:9000')
    ThreadingHTTPServer(('127.0.0.1', 9000), H).serve_forever()
