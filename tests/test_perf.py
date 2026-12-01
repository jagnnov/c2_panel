"""Оптимизации: индекс поиска _search, кэши checkin_people/minors/plan, переиспользование кэша в DownloadJob."""

import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import db as dbm
import media
import plan as planm
from tests.test_cards import SyncClient, req, topic
from tests.test_checkin import val


class SearchIndexAndCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'ev', 'c2.db')
        c = SyncClient([topic(1, 'CS')], [req(10, 1, 1, voting_title='Одиночное дефиле'), req(11, 1, 2, voting_title='Дуэт')])
        c.values = lambda: [
            val(10, 1, 'Участник', 'ФИО', 'Иванова Мария'),
            val(10, 1, 'Участник', 'Город', 'Нижний Новгород'),
            val(10, 1, 'Участник', 'Возраст', '14'),
            val(11, 2, 'Участник', 'ФИО', 'Петров Олег'),
            val(11, 2, 'Участник', 'Город', 'Казань'),
        ]
        dbm.sync(c, self.path)
        self.store = dbm.Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_search_index_cyrillic_and_fallback(self):
        self.assertTrue(self.store._has_search)
        got = [r['id'] for r in self.store.requests(q='НИЖНИЙ')]
        self.assertEqual(got, [10])
        got = [r['id'] for r in self.store.requests(q='казань')]
        self.assertEqual(got, [11])
        # проверка обратной совместимости со старой базой без _search
        db = sqlite3.connect(self.path)
        db.execute('DROP TABLE _search')
        db.commit()
        db.close()
        s2 = dbm.Store(self.path)
        try:
            self.assertFalse(s2._has_search)
            self.assertEqual([r['id'] for r in s2.requests(q='нижний')], [10])
        finally:
            s2.close()

    def test_checkin_people_cached_and_keyed(self):
        with mock.patch.object(dbm, '_checkin_people', wraps=dbm._checkin_people) as spy:
            p1 = dbm.checkin_people(self.store)
            p2 = dbm.checkin_people(self.store)
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(p1, p2)
            self.store.numbering = {10: {'seq': '001', 'time': '12:00'}}
            p3 = dbm.checkin_people(self.store)
            self.assertEqual(spy.call_count, 2)
            self.assertEqual(p3[0]['reqs'][0]['seq'], '001')

    def test_minors_cached_across_store_instances(self):
        m1 = self.store.minors()
        self.assertEqual(m1, {10: [14]})
        s2 = dbm.Store(self.path)
        try:
            with mock.patch.object(s2, 'db') as fake_db:
                m2 = s2.minors()
                fake_db.execute.assert_not_called()
            self.assertEqual(m2, {10: [14]})
        finally:
            s2.close()


class PlanCacheTest(unittest.TestCase):
    def test_load_cached_and_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [{'kind': 'item', 'time': '12:00', 'code': 'CS', 'num': '1', 'title': 'A', 'request_id': 1, 'seq': '001'}]
            planm.save(d, 'ev', rows, 'site', source='site')
            p1 = planm.load(d, 'ev')
            p1['rows'][0]['title'] = 'MUTATED'
            p2 = planm.load(d, 'ev')
            self.assertEqual(p2['rows'][0]['title'], 'A')
            rows[0]['title'] = 'B'
            planm.save(d, 'ev', rows, 'site', source='site')
            self.assertEqual(planm.load(d, 'ev')['rows'][0]['title'], 'B')


class MediaCacheReuseTest(unittest.TestCase):
    def test_download_reuses_file_cache(self):
        with tempfile.TemporaryDirectory() as d:
            cache_dir = os.path.join(d, 'cache')
            target = os.path.join(d, 'out')
            os.makedirs(os.path.join(cache_dir, '10'))
            j = {'filename': 'f10_track', 'fileext': '.wav', 'filesize': 123}
            cname = media.cache_filename(j)
            with open(os.path.join(cache_dir, '10', cname), 'wb') as f:
                f.write(b'cached-wav-bytes')
            client = mock.Mock()
            client.open_download.side_effect = AssertionError('не должен ходить на сайт, если файл есть в кэше')
            item = {'key': '10:1:Фонограмма:1', 'request_id': 10, 'update_time': '2026-06-01', 'kind': 'file',
                    'url': 'https://x/uploads/1/10/f10_track.wav', 'rel': '001 Track.wav', 'field': 'Фонограмма',
                    'cache_name': cname, 'page': 'https://x/10',
                    'vars': {'seq': '001', 'code': 'CS', 'num': '1', 'title': 'T', 'nom': 'N'}}
            job = media.DownloadJob(client, [item], target, cache_dir=cache_dir)
            job._run()
            snap = job.snapshot()
            self.assertEqual(snap['downloaded'], 1)
            self.assertEqual(snap['failed'], 0)
            with open(os.path.join(target, '001 Track.wav'), 'rb') as f:
                self.assertEqual(f.read(), b'cached-wav-bytes')


if __name__ == '__main__':
    unittest.main()
