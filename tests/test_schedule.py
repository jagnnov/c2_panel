"""Конструктор расписания: расчёт времени как на сайте и правила правки."""

import copy
import json
import os
import unittest

import schedule as sch

HERE = os.path.dirname(__file__)
MIN = 60000


def catalog():
    topics = [{'id': 1, 'card_code': 'CS', 'title': 'Косплей', 'default_duration': 3},
              {'id': 2, 'card_code': 'D', 'title': 'Танцы', 'default_duration': 4}]
    reqs = [{'id': 10 + i, 'topic_id': 1 + i % 2, 'number': i + 1, 'status': 'approved', 'voting_number': 5 - i,
             'voting_title': 'Номер %s' % 'ВБА'[i % 3], 'user_title': '', 'duration': None if i % 2 else 2} for i in range(5)]
    return sch.Catalog(topics, {'requests': reqs, 'members': []})


def small_tree():
    day = 1787356800000  # 22.08.2026 00:00 (время сайта: «UTC» = часы фестиваля)
    return [{'uid': 'd', 'type': 'day', 'title': 'День 1', 'date_start': day, 'nodes': [
        {'uid': 'p', 'type': 'place', 'title': 'Сцена', 'time_start': day + 12 * 60 * MIN, 'nodes': [
            {'uid': 'open', 'type': 'event', 'title': 'Открытие', 'request_length': 10},
            {'uid': 't1', 'type': 'topic', 'topic_id': 1, 'title': 'Косплей', 'nodes': [
                {'uid': 'r10', 'type': 'request', 'request_id': 10},
                {'uid': 'r12', 'type': 'request', 'request_id': 12}]},
            {'uid': 'br', 'type': 'break', 'title': 'Перерыв', 'request_length': 20},
            {'uid': 't2', 'type': 'topic', 'topic_id': 2, 'title': 'Танцы', 'nodes': [
                {'uid': 'r11', 'type': 'request', 'request_id': 11}]},
        ]}]}]


class TimesLikeSite(unittest.TestCase):
    def test_matches_site_times(self):
        """Обезличенное настоящее расписание: пересчёт даёт ровно то время, что сохранил сайт."""
        with open(os.path.join(HERE, 'fixtures', 'plan_times.json')) as f:
            site = json.load(f)
        mine = copy.deepcopy(site)
        for n, *_ in sch.walk(mine):
            if n['type'] not in ('day', 'place'):
                n.pop('time_start', None)
                n.pop('time_end', None)
        sch._calc(mine, None, None)  # noqa: SLF001
        diffs = [(a['uid'], k) for (a, *_), (b, *_) in zip(sch.walk(site), sch.walk(mine))
                 for k in ('time_start', 'time_end') if a.get(k) != b.get(k)]
        self.assertEqual(diffs, [])

    def test_request_length(self):
        t = sch.refresh(small_tree(), catalog())
        r10 = sch.find(t, 'r10')[0]
        r11 = sch.find(t, 'r11')[0]
        self.assertAlmostEqual(r10['request_length'], 2 + 7 / 60)  # длительность из заявки + 7 секунд
        self.assertEqual(r11['request_length'], 4)                  # иначе — длительность номинации


class Editing(unittest.TestCase):
    def setUp(self):
        self.cat = catalog()
        self.tree = sch.refresh(small_tree(), self.cat)

    def test_request_into_foreign_topic_rejected(self):
        with self.assertRaises(ValueError):
            sch.move(self.tree, 'r10', 't2', 0, self.cat)

    def test_request_into_place_gets_its_nomination(self):
        sch.move(self.tree, 'r10', 'p', 99, self.cat)
        last = sch.find(self.tree, 'p')[0]['nodes'][-1]
        self.assertEqual((last['type'], last['topic_id'], [n['uid'] for n in last['nodes']]), ('topic', 1, ['r10']))

    def test_neighbour_block_is_reused_and_empty_block_removed(self):
        sch.move(self.tree, 'r10', 'p', 99, self.cat)
        sch.move(self.tree, 'r12', 'p', 99, self.cat)
        place = sch.find(self.tree, 'p')[0]
        self.assertIsNone(sch.find(self.tree, 't1')[0])  # старый блок опустел и исчез
        self.assertEqual([n['uid'] for n in place['nodes'][-1]['nodes']], ['r10', 'r12'])

    def test_until_and_late(self):
        sch.edit(self.tree, 'br', until='12:40')
        sch.refresh(self.tree, self.cat)
        t2 = sch.find(self.tree, 't2')[0]
        self.assertEqual(sch.hhmm(t2['time_start']), '12:40')
        sch.edit(self.tree, 'br', until='12:05')
        sch.refresh(self.tree, self.cat)
        self.assertTrue(sch.find(self.tree, 'br')[0].get('c2_late'))
        self.assertTrue(any(w['kind'] == 'late' for w in sch.checks(self.tree, self.cat)))

    def test_round(self):
        sch.set_round(self.tree, 15)
        sch.refresh(self.tree, self.cat)
        t2 = sch.find(self.tree, 't2')[0]
        self.assertEqual(t2['time_start'] % (15 * MIN), 0)
        sch.set_round(self.tree, 0)
        sch.refresh(self.tree, self.cat)
        self.assertEqual(sch.find(self.tree, 'br')[0]['request_length'], 20)

    def test_sort_block(self):
        sch.sort_block(self.tree, 't1', 'number', self.cat)  # номера карточек: r10 → 5, r12 → 3
        self.assertEqual([n['uid'] for n in sch.find(self.tree, 't1')[0]['nodes']], ['r12', 'r10'])

    def test_skeleton_ignores_computed_fields(self):
        before = sch.digest(self.tree)
        sch.refresh(self.tree, self.cat)
        self.assertEqual(sch.digest(self.tree), before)

    def test_intersections(self):
        perf = {10: {('fio', 'иванова', 'анна'): 'Иванова Анна'}, 11: {('fio', 'иванова', 'анна'): 'Иванова Анна'}}
        inter = sch.intersections(self.tree, perf)
        self.assertIn('r10', inter)
        warn = [w for w in sch.checks(self.tree, self.cat, 30, perf) if w['kind'] == 'close']
        self.assertEqual(len(warn), 1)  # номера в одном блоке — между выходами меньше 30 минут


if __name__ == '__main__':
    unittest.main()
