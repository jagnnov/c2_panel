"""Обновление базы: лёгкое автообновление не качает ответы анкет, если заявки не менялись."""

import os
import sqlite3
import tempfile
import unittest

import db as dbm


class FakeClient:
    def __init__(self):
        self.reqs = [{'id': 1, 'topic_id': 5, 'status': 'approved', 'update_time': '2026-10-01 10:00:00'},
                     {'id': 2, 'topic_id': 5, 'status': 'waiting', 'update_time': '2026-10-02 10:00:00'}]
        self.vals = [{'request_id': 1, 'title': 'Ник', 'value': 'А', 'type': 'text'},
                     {'request_id': 2, 'title': 'Ник', 'value': 'Б', 'type': 'text'}]
        self.values_calls = 0

    def settings(self):
        return {'event': {'id': 1, 'title': 'Тест'}}

    def topics(self):
        return [{'id': 5, 'title': 'Дефиле'}]

    def requests(self):
        return [dict(r) for r in self.reqs]

    def values(self):
        self.values_calls += 1
        return [dict(v) for v in self.vals]


class LightSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'ev', 'c2.db')
        self.c = FakeClient()

    def tearDown(self):
        self.tmp.cleanup()

    def nicks(self):
        db = sqlite3.connect(self.path)
        try:
            return [r[0] for r in db.execute('SELECT value FROM [values] ORDER BY request_id')]
        finally:
            db.close()

    def test_light_reuses_values_when_unchanged(self):
        dbm.sync(self.c, self.path)
        self.c.reqs[1]['status'] = 'approved'  # статус меняется в списке заявок, анкета — нет
        res = dbm.sync(self.c, self.path, light=True)
        self.assertTrue(res['values_reused'])
        self.assertEqual(self.c.values_calls, 1)
        self.assertEqual(self.nicks(), ['А', 'Б'])
        self.assertEqual(res['values'], 2)

    def test_light_downloads_when_request_changed(self):
        dbm.sync(self.c, self.path)
        self.c.reqs[0]['update_time'] = '2026-10-03 12:00:00'
        self.c.vals[0]['value'] = 'А2'
        res = dbm.sync(self.c, self.path, light=True)
        self.assertFalse(res['values_reused'])
        self.assertEqual(self.nicks(), ['А2', 'Б'])

    def test_light_downloads_when_request_added(self):
        dbm.sync(self.c, self.path)
        self.c.reqs.append({'id': 3, 'topic_id': 5, 'status': 'waiting', 'update_time': '2026-10-01 10:00:00'})
        self.assertFalse(dbm.sync(self.c, self.path, light=True)['values_reused'])

    def test_full_sync_always_downloads(self):
        dbm.sync(self.c, self.path)
        dbm.sync(self.c, self.path)
        self.assertEqual(self.c.values_calls, 2)


if __name__ == '__main__':
    unittest.main()
