"""Номера и названия карточек: кнопки «Auto» сайта (requests/generate_*), откат через requests/save_data."""

import os
import tempfile
import unittest
from unittest import mock

import app
import db as dbm


def topic(tid, code, name_rule='{Ник}', ann_rule='', dip_rule='{Ник}'):
    return {'id': tid, 'card_code': code, 'title': 'Номинация ' + code, 'default_duration': 3, 'order': tid,
            'card_name_rule': name_rule, 'card_announcement_rule': ann_rule, 'card_diplom_rule': dip_rule}


def req(rid, tid, number, voting_number=None, voting_title=None, status='approved'):
    return {'id': rid, 'topic_id': tid, 'number': number, 'voting_number': voting_number, 'voting_title': voting_title,
            'status': status, 'user_id': 1, 'user_title': 'user%d' % rid, 'update_time': '2026-11-01 10:00:00'}


class SyncClient:
    def __init__(self, topics, reqs):
        self._topics, self._reqs = topics, reqs

    def settings(self):
        return {'event': {'id': 1, 'title': 'Тест'}}

    def topics(self):
        return self._topics

    def requests(self):
        return self._reqs

    def values(self):
        return []


class SiteClient:
    """Сайт: generate_* строит значение и сохраняет его, save_data меняет поле."""

    def __init__(self, data, lose=False):
        self.data = data  # {request_id: {field: value}}
        self.lose = lose  # сайт отвечает, но не сохраняет
        self.calls = []

    def request_details(self, rid):
        self.calls.append(('get', rid))
        return {'request': dict(self.data[rid])}

    def requests(self):
        self.calls.append(('list',))
        return [dict(id=rid, voting_number=d.get('voting_number'), voting_title=d.get('voting_title'))
                for rid, d in self.data.items()]

    def generate_card_field(self, rid, kind):
        self.calls.append(('gen', rid, kind))
        field = dbm.CARD_FIELDS[kind][0]
        value = '7' if kind == 'number' else 'Текст %s %d' % (kind, rid)
        if not self.lose:
            self.data[rid][field] = value
        return value

    def save_request_value(self, rid, field, value):
        self.calls.append(('save', rid, field, value))
        self.data[rid][field] = value or None


class CardPlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'ev', 'c2.db')
        topics = [topic(1, 'SOLO'), topic(2, 'NORULE', name_rule='', dip_rule='')]
        reqs = [req(10, 1, 2), req(11, 1, 1, voting_number=3, voting_title='Готово'),
                req(12, 2, 1), req(13, 1, 3, status='disapproved')]
        dbm.sync(SyncClient(topics, reqs), self.path)
        self.store = dbm.Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_only_blank_fields_with_rules(self):
        rows = {r['id']: r for r in dbm.card_plan(self.store, ['number', 'title', 'announcement', 'diplom'])}
        self.assertEqual(set(rows), {10, 11, 12})  # 13 отклонена
        self.assertEqual((rows[11]['todo'], rows[11]['unknown']), ([], ['diplom']))  # номер и название уже есть
        self.assertEqual(rows[10]['todo'], ['number', 'title'])
        self.assertEqual(rows[10]['unknown'], ['diplom'])  # правила для строки ведущих нет — пропуск
        self.assertEqual(rows[12]['todo'], ['number'])  # в номинации без правил — только номер

    def test_filled_request_kept_when_unknown_field_selected(self):
        rows = {r['id']: r for r in dbm.card_plan(self.store, ['number', 'title'])}
        self.assertNotIn(11, rows)
        rows = {r['id']: r for r in dbm.card_plan(self.store, ['diplom'])}
        self.assertEqual(rows[11]['unknown'], ['diplom'])


class CardJobTest(unittest.TestCase):
    def setUp(self):
        app.CARDJOB['cancel'] = False
        self.st = {'current': ''}
        self.patch = mock.patch.object(app, '_set_local_card')
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def test_fill_skips_filled_fields(self):
        site = SiteClient({1: {'voting_number': None, 'voting_title': 'Своё', 'diplom_title': ''}})
        with mock.patch('time.sleep'):
            got = app._cards_fill(site, {'id': 1}, ['number', 'title', 'diplom'], True, self.st)
        self.assertEqual(dict(got), {'voting_number': '7', 'diplom_title': 'Текст diplom 1'})
        self.assertNotIn(('gen', 1, 'title'), site.calls)  # заданное вручную не трогаем

    def test_list_fields_need_no_per_request_read(self):
        site = SiteClient({1: {'voting_number': None, 'voting_title': None}, 2: {'voting_number': '5', 'voting_title': None}})
        fresh = app._fresh_requests(site)
        app._cards_fill(site, {'id': 2}, ['number', 'title'], False, self.st, fresh)
        self.assertEqual(site.calls, [('list',), ('gen', 2, 'title')])  # номер уже есть, читать заявку не нужно
        app._cards_fill(site, {'id': 1}, ['diplom'], False, self.st, fresh)
        self.assertIn(('get', 1), site.calls)  # строки диплома нет в общем списке — читаем заявку

    def test_first_request_checked_on_site(self):
        site = SiteClient({1: {'voting_title': None}}, lose=True)
        with mock.patch('time.sleep'), self.assertRaises(app.C2Error):
            app._cards_fill(site, {'id': 1}, ['title'], True, self.st)

    def test_undo_clears_only_unchanged(self):
        site = SiteClient({1: {'voting_number': '7', 'voting_title': 'Исправлено вручную'}})
        with mock.patch('time.sleep'):
            cleared, kept = app._cards_clear(site, {'id': 1, 'fields': {'voting_number': '7', 'voting_title': 'Текст'}})
        self.assertEqual(cleared, ['voting_number'])
        self.assertEqual(kept, ['voting_title'])
        self.assertEqual(site.data[1]['voting_title'], 'Исправлено вручную')
        self.assertIsNone(site.data[1]['voting_number'])


if __name__ == '__main__':
    unittest.main()
