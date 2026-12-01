"""Тесты 4-го этапа: склейки/тёзки, заметки и печать, профили мероприятий, оффлайн-режим, аудит треков и экспорт расписания."""

import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from fastapi import HTTPException

import app
import db as dbm
import media
import printing
import schedule as sch
import tracks as tracksm
from routes import checkin as checkin_r
from routes import requests as req_r
from routes import schedule as sched_r
from routes import system as sys_r


def _make_db(path):
    """Минимальная база c2.db с 2 заявками для проверки двойников, тёзок, заметок и печати."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript('''
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE list (id INTEGER PRIMARY KEY, card_code TEXT, title TEXT, default_duration TEXT, "order" INTEGER);
        CREATE TABLE requests (id INTEGER PRIMARY KEY, topic_id INTEGER, status TEXT, number INTEGER,
            voting_number INTEGER, voting_title TEXT, user_title TEXT, update_time TEXT, user_id INTEGER);
        CREATE TABLE [values] (request_id INTEGER, request_section_id INTEGER, section_title TEXT,
            title TEXT, type TEXT, value TEXT);
        CREATE TABLE _search (request_id INTEGER PRIMARY KEY, text TEXT);
    ''')
    db.executemany('INSERT INTO settings VALUES (?, ?)', [('id', '1'), ('title', 'Тест-фест')])
    db.execute('INSERT INTO list VALUES (1, "SOL", "Соло", "3", 1)')
    db.executemany('INSERT INTO requests VALUES (?, 1, "approved", ?, ?, ?, ?, "2026-11-30 10:00:00", ?)', [
        (101, 1, 1, 'Номер 1', 'user1', 10),
        (102, 2, 2, 'Номер 2', 'user2', 20),
        (103, 3, 3, 'Номер 3', 'user3', 30),
        (104, 4, 4, 'Номер 4', 'user4', 40),
    ])
    # 101 и 102 — один человек с переставленным именем/фамилией и одним телефоном (merge)
    # 103 и 104 — тёзки «Сидоров Пётр» с разными телефонами (split)
    vals = [
        (101, 1, 'Участник', 'Фамилия', 'text', 'Иванова'),
        (101, 1, 'Участник', 'Имя', 'text', 'Анна'),
        (101, 1, 'Участник', 'Телефон', 'text', '+7 999 111-22-33'),
        (102, 2, 'Участник', 'Фамилия', 'text', 'Анна'),
        (102, 2, 'Участник', 'Имя', 'text', 'Иванова'),
        (102, 2, 'Участник', 'Телефон', 'text', '8 (999) 111-22-33'),
        (103, 3, 'Участник', 'Фамилия', 'text', 'Сидоров'),
        (103, 3, 'Участник', 'Имя', 'text', 'Пётр'),
        (103, 3, 'Участник', 'Телефон', 'text', '+7 900 111-00-01'),
        (104, 4, 'Участник', 'Фамилия', 'text', 'Сидоров'),
        (104, 4, 'Участник', 'Имя', 'text', 'Пётр'),
        (104, 4, 'Участник', 'Телефон', 'text', '+7 900 222-00-02'),
    ]
    db.executemany('INSERT INTO [values] VALUES (?, ?, ?, ?, ?, ?)', vals)
    db.commit()
    db.close()


class Stage4Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = self.tmp.name
        self.cfg_path = os.path.join(self.data_dir, 'config.json')
        self.db_a = os.path.join(self.data_dir, 'fest-a', 'c2.db')
        _make_db(self.db_a)
        self.p1 = mock.patch.object(app, 'DATA_DIR', self.data_dir)
        self.p2 = mock.patch.object(app, 'CONFIG_PATH', self.cfg_path)
        self.p1.start()
        self.p2.start()
        with app._CFG_LOCK:
            app._CFG_CACHE.clear()
        dbm.invalidate_caches()
        app.save_config({'event': 'fest-a', 'api_key': 'ak_test_1234567890_key', 'api_secret': 'as_secret_a'})

    def tearDown(self):
        self.p1.stop()
        self.p2.stop()
        with app._CFG_LOCK:
            app._CFG_CACHE.clear()
        dbm.invalidate_caches()
        self.tmp.cleanup()

    def test_aliases_merge_split_ignore_and_checkin_migration(self):
        # Сначала без правил: 2 возможные проблемы (merge для Иванова/Анна и split для Сидоров Пётр)
        s = app.store()
        try:
            dups = dbm.possible_duplicates(s)
        finally:
            s.close()
        merge_item = next(d for d in dups if d['dup_kind'] == 'merge')
        split_item = next(d for d in dups if d['dup_kind'] == 'split')
        self.assertEqual(len(merge_item['keys']), 2)
        self.assertEqual(len(split_item['groups']), 2)

        # Отмечаем на входе второй ключ Ивановой, затем склеиваем → отметка должна мигрировать на первый ключ
        target_key, second_key = merge_item['keys'][0], merge_item['keys'][1]
        checkin_r.checkin_mark(checkin_r.CheckinIn(key=second_key, on=True, name='Анна Иванова'))
        self.assertIn(second_key, checkin_r._checkin_read())

        req_r.aliases_merge(req_r.AliasMergeIn(keys=merge_item['keys']))
        marks = checkin_r._checkin_read()
        self.assertNotIn(second_key, marks)
        self.assertIn(target_key, marks)

        # После склейки у Ивановой 2 выхода на сцену и в possible_duplicates пары merge больше нет
        s = app.store()
        try:
            sc = dbm.stage_counts(s)
            cp = dbm.checkin_people(s)
            dups2 = dbm.possible_duplicates(s)
        finally:
            s.close()
        self.assertEqual(len([p for p in cp if 'иванова' in p['name'].lower()]), 1)
        self.assertEqual(len(sc[tuple(target_key.split('|'))]), 2)
        self.assertFalse(any(d['dup_kind'] == 'merge' for d in dups2))

        # Разводим тёзок Сидоров Пётр
        req_r.aliases_split(req_r.AliasSplitIn(key=split_item['key'], groups=split_item['groups']))
        s = app.store()
        try:
            cp2 = dbm.checkin_people(s)
            sc2 = dbm.stage_counts(s)
            dups3 = dbm.possible_duplicates(s)
        finally:
            s.close()
        sidorovs = [p for p in cp2 if 'сидоров' in p['name'].lower()]
        self.assertEqual(len(sidorovs), 2)
        for p in sidorovs:
            self.assertEqual(len(sc2[tuple(p['key'].split('|'))]), 1)
        self.assertEqual(dups3, [])

        # Отмена split возвращает обратно в список двойников
        req_r.aliases_reset(req_r.AliasResetIn(kind='split', target=split_item['key']))
        s = app.store()
        try:
            dups4 = dbm.possible_duplicates(s)
        finally:
            s.close()
        self.assertTrue(any(d['dup_kind'] == 'split' for d in dups4))

        # Скрытие split-предупреждения
        req_r.aliases_ignore(req_r.AliasIgnoreIn(split_key=split_item['key']))
        s = app.store()
        try:
            self.assertEqual(dbm.possible_duplicates(s), [])
        finally:
            s.close()

    def test_request_notes_and_printing_column(self):
        res = req_r.request_note(101, req_r.NoteIn(text='  нужен микрофон и стул  '))
        self.assertEqual(res['note'], 'нужен микрофон и стул')

        found = req_r.requests_search(app.Filter())
        row101 = next(r for r in found['rows'] if r['id'] == 101)
        self.assertEqual(row101['note'], 'нужен микрофон и стул')

        detail = req_r.request_view(101)
        self.assertEqual(detail['note'], 'нужен микрофон и стул')

        plan = {'rows': [
            {'kind': 'header', 'title': 'Соло', 'time': '', 'topic_id': 1},
            {'kind': 'item', 'seq': '001', 'time': '12:00', 'code': 'SOL', 'num': '1',
             'title': 'Номер 1', 'nom': 'Соло', 'topic_id': 1, 'request_id': 101},
        ]}
        tpl = printing.normalize_template({
            'name': 'С заметками',
            'columns': [{'src': 'seq'}, {'src': 'title'}, {'src': 'note'}],
        })
        s = app.store()
        try:
            doc = printing.build(s, plan, tpl)
        finally:
            s.close()
        item_row = next(r for r in doc['rows'] if r['type'] == 'item')
        self.assertEqual(item_row['cells'], ['001', 'Номер 1', 'нужен микрофон и стул'])

        # Очистка заметки
        req_r.request_note(101, req_r.NoteIn(text='   '))
        self.assertEqual(app._notes_read(), {})

    def test_multi_event_profiles_switch_and_delete(self):
        # Добавляем второе мероприятие fest-b — fest-a должно сохраниться в профилях
        db_b = os.path.join(self.data_dir, 'fest-b', 'c2.db')
        _make_db(db_b)
        cfg_resp = app.set_config(app.ConfigIn(event='fest-b', api_key='ak_b_key_1234567890', api_secret='as_secret_b'))
        self.assertEqual(cfg_resp['event'], 'fest-b')
        names = {p['event'] for p in cfg_resp['profiles']}
        self.assertEqual(names, {'fest-a', 'fest-b'})
        # Секреты никогда не отдаются наружу
        self.assertNotIn('as_secret_a', json.dumps(cfg_resp))
        self.assertNotIn('as_secret_b', json.dumps(cfg_resp))

        # Переключаемся на fest-a — токен fest-a цел, база fest-b не тронута
        sw = app.switch_profile(app.ProfileIn(event='fest-a'))
        self.assertEqual(sw['event'], 'fest-a')
        self.assertEqual(app.load_config()['api_secret'], 'as_secret_a')
        self.assertTrue(os.path.isfile(db_b))

        # Удаляем неактивное fest-b — удаляется его база, fest-a остаётся активным
        app.delete_profile(app.ProfileDeleteIn(event='fest-b'))
        self.assertFalse(os.path.isfile(db_b))
        self.assertTrue(os.path.isfile(self.db_a))
        self.assertEqual(app.load_config()['event'], 'fest-a')

    def test_offline_mode_blocks_auto_sync_comments_and_uncached_files(self):
        app.set_prefs(app.PrefsIn(auto_sync_min=15, offline=True))
        self.assertIsNone(app._next_auto())

        with mock.patch.object(app, 'client') as m_client:
            res = req_r.request_comments(101)
            self.assertTrue(res.get('offline'))
            self.assertEqual(res['comments'], [])
            m_client.assert_not_called()

        # Вставим файл-запись в заявку 101
        db = sqlite3.connect(self.db_a)
        fjson = json.dumps({'filename': 'photo1', 'fileext': '.jpg', 'origname': 'pic.jpg', 'filesize': 100})
        db.execute('INSERT INTO [values] VALUES (101, 1, "Участник", "Фото", "file", ?)', (fjson,))
        db.commit()
        db.close()

        fake_client = mock.MagicMock()
        fake_client.upload_url.return_value = 'https://fest-a.cosplay2.ru/uploads/1/101/photo1.jpg'
        with mock.patch.object(app, 'client', return_value=fake_client):
            # Некэшированный файл в оффлайне → 503 без сетевого запроса
            with self.assertRaises(HTTPException) as cm:
                req_r.request_file(101, 0)
            self.assertEqual(cm.exception.status_code, 503)
            fake_client.open_download.assert_not_called()

            # Кэшированный файл в оффлайне → отдаётся с диска
            cache_dir = os.path.join(self.data_dir, 'fest-a', req_r.FILE_CACHE, '101')
            os.makedirs(cache_dir, exist_ok=True)
            cached = os.path.join(cache_dir, media.cache_filename(json.loads(fjson)))
            with open(cached, 'wb') as f:
                f.write(b'jpeg-bytes')
            resp = req_r.request_file(101, 0)
            self.assertEqual(resp.path, cached)
            fake_client.open_download.assert_not_called()

    def test_tracks_tech_audit_and_fmt_tech(self):
        self.assertEqual(tracksm.fmt_tech({'bitrate': 320, 'sample_rate': 44100, 'channels': 2}), '320 кбит/с · 44.1 кГц · стерео')
        self.assertEqual(tracksm.fmt_tech({'channels': 1, 'has_audio': False, 'vcodec': 'h264'}, 'video'), 'моно · h264 · без звука')

        # Добавим аудио и видео в базу + фейковый manifest и файл на диске
        db = sqlite3.connect(self.db_a)
        mp3_j = json.dumps({'filename': 't1', 'fileext': '.mp3', 'origname': 'track.mp3'})
        mp4_j = json.dumps({'filename': 'v1', 'fileext': '.mp4', 'origname': 'bg.mp4'})
        db.execute('INSERT INTO [values] VALUES (101, 1, "Номер", "Фонограмма", "file", ?)', (mp3_j,))
        db.execute('INSERT INTO [values] VALUES (102, 2, "Номер", "Видео", "file", ?)', (mp4_j,))
        db.commit()
        db.close()

        target = os.path.join(self.tmp.name, 'media_out')
        os.makedirs(target, exist_ok=True)
        for rel in ('track.mp3', 'bg.mp4'):
            with open(os.path.join(target, rel), 'wb') as f:
                f.write(b'0' * 16)
        fake_c = mock.MagicMock()
        fake_c.upload_url.side_effect = lambda ev, rid, fn, *_: f'https://ev_a.cosplay2.ru/{rid}/{fn}'
        s = app.store()
        try:
            items = media.collect_files(s, fake_c, None, ('approved',))
            man = {}
            for it in items:
                rel = 'track.mp3' if it['request_id'] == 101 else 'bg.mp4'
                man[it['key']] = {'rel': rel, 'update_time': it['update_time'], 'url': it['url']}
            with open(os.path.join(target, media.MANIFEST), 'w', encoding='utf-8') as f:
                json.dump(man, f)

            def fake_probe(p):
                if p.endswith('.mp3'):
                    return {'dur': 120.0, 'bitrate': 96, 'sample_rate': 22050, 'channels': 1,
                            'has_audio': True, 'vcodec': '', 'acodec': 'mp3'}
                return {'dur': 100.0, 'bitrate': None, 'sample_rate': None, 'channels': None,
                        'has_audio': False, 'vcodec': 'h264', 'acodec': ''}

            with mock.patch.object(tracksm, 'probe', side_effect=fake_probe):
                rep = tracksm.report(s, fake_c, target, statuses=('approved',))
        finally:
            s.close()

        r101 = next(r for r in rep['rows'] if r['id'] == 101)
        codes101 = {p['code'] for p in r101['problems']}
        self.assertTrue({'bitrate', 'mono', 'samplerate'}.issubset(codes101))
        self.assertIn('96 кбит/с', r101['tracks'][0]['tech'])

        r102 = next(r for r in rep['rows'] if r['id'] == 102)
        self.assertIn('no_audio', {p['code'] for p in r102['problems']})

        tbl = tracksm.table(rep)
        self.assertTrue(any('Параметры' in row and '96 кбит/с' in row['Параметры'] for row in tbl))

    def test_schedule_stage_export_json_and_csv(self):
        tree = [{
            'uid': 'd1', 'type': 'day', 'title': 'День 1', 'date_start': 0,
            'nodes': [{
                'uid': 'p1', 'type': 'place', 'title': 'Сцена', 'time_start': 720 * 60000, 'time_end': 730 * 60000,
                'nodes': [{
                    'uid': 't1', 'type': 'topic', 'title': 'Соло', 'topic_id': 1,
                    'time_start': 720 * 60000, 'time_end': 723 * 60000,
                    'nodes': [{
                        'uid': 'r1', 'type': 'request', 'title': 'SOL 1. Номер 1', 'request_id': 101,
                        'topic_id': 1, 'status': 'approved', 'time_start': 720 * 60000, 'time_end': 723 * 60000, 'request_length': 3.0,
                    }],
                }],
            }],
        }]
        folder = os.path.dirname(self.db_a)
        sch.save_draft(folder, sch.new_draft(tree))

        resp_json = sched_r.schedule_export('json')
        data = json.loads(resp_json.body.decode('utf-8'))
        self.assertEqual(data['event'], 'fest-a')
        req_item = next(x for x in data['items'] if x['type'] == 'request')
        self.assertEqual(req_item['request_id'], 101)
        self.assertEqual(req_item['seq'], '001')
        self.assertEqual(req_item['nom'], 'Соло')
        self.assertEqual(req_item['duration_sec'], 180)
        self.assertEqual(req_item['start'], '12:00')

        resp_csv = sched_r.schedule_export('csv')
        csv_text = resp_csv.body.decode('utf-8-sig')
        self.assertIn('Сквозной №', csv_text)
        self.assertIn('SOL 1. Номер 1', csv_text)
        self.assertIn('180', csv_text)

    def test_direct_main_execution_no_circular_import(self):
        import subprocess
        import sys
        code = (
            "import runpy, sys; from unittest import mock; "
            "sys.argv = ['app.py', '--no-browser']; "
            "m = mock.patch('uvicorn.run').start(); "
            "ns = runpy.run_path('app.py', run_name='__main__'); "
            "import app; "
            "assert m.called; "
            "assert sys.modules['app'].SYNC is ns['SYNC']"
        )
        r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)

    def test_sync_blocked_in_offline_mode_unless_forced(self):
        app.set_prefs(app.PrefsIn(auto_sync_min=15, offline=True))
        app.SYNC['running'] = False
        with mock.patch.object(app.threading, 'Thread') as m_thr:
            with self.assertRaises(HTTPException) as cm:
                app.start_sync()
            self.assertEqual(cm.exception.status_code, 503)
            m_thr.assert_not_called()

            res = app.start_sync(app.SyncIn(force=True))
            self.assertTrue(res['running'])
            m_thr.assert_called_once()
        app.SYNC['running'] = False

    def test_presentation_status_uses_no_proxy_and_builds_open_url(self):
        import io
        import urllib.parse

        fake_resp = io.BytesIO(b'{"ok": true, "app": "c2-presentation"}')
        fake_opener = mock.MagicMock()
        fake_opener.open.return_value.__enter__.return_value = fake_resp
        with mock.patch.object(sys_r.urllib.request, 'ProxyHandler') as m_ph, \
             mock.patch.object(sys_r.urllib.request, 'build_opener', return_value=fake_opener):
            st = sys_r.presentation_status(source_dir='/tmp/my-media')
        m_ph.assert_called_once_with({})
        self.assertTrue(st['running'])
        parsed = urllib.parse.urlparse(st['open_url'])
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(qs['c2_path'][0], os.path.abspath(os.path.join(self.data_dir, 'fest-a')))
        self.assertEqual(qs['source_dir'][0], os.path.abspath('/tmp/my-media'))

        # При ошибке соединения running=False (без исключения)
        fake_opener.open.side_effect = OSError('connection refused')
        with mock.patch.object(sys_r.urllib.request, 'build_opener', return_value=fake_opener):
            st2 = sys_r.presentation_status()
        self.assertFalse(st2['running'])


if __name__ == '__main__':
    unittest.main()
