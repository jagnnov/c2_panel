"""Отметки на входе: человек один, даже если он в нескольких заявках и где-то помощник."""

import os
import tempfile
import unittest
from unittest import mock

import app
import db as dbm
from tests.test_cards import SyncClient, req, topic


def val(rid, sec_id, sec_title, title, value):
    return {'request_id': rid, 'request_section_id': sec_id, 'section_title': sec_title, 'title': title,
            'value': value, 'type': 'text'}


class CheckinPeopleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'ev', 'c2.db')
        client = SyncClient([topic(1, 'SOLO'), topic(2, 'GRP')],
                            [req(10, 1, 1), req(11, 2, 1), req(12, 2, 2, status='disapproved')])
        client.values = lambda: [
            val(10, 1, 'Участник', 'ФИО', 'Иванова Мария Петровна'), val(10, 1, 'Участник', 'Ник', 'Маша'),
            val(10, 2, 'Технические помощники', 'ФИО', 'Петров Олег'),
            val(10, 2, 'Технические помощники', 'Задачи помощника', 'вынести декорации'),
            val(11, 3, 'Участники', 'ФИО', 'иванова мария'), val(11, 3, 'Участники', 'Город', 'Казань'),
            val(11, 4, 'Технические помощники', 'ФИО', 'Иванова Мария'),
            val(12, 5, 'Участник', 'ФИО', 'Сидоров Кирилл'),  # отклонённая заявка — не показываем
        ]
        dbm.sync(client, self.path)
        self.store = dbm.Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_one_person_all_roles(self):
        people = {p['name']: p for p in dbm.checkin_people(self.store)}
        self.assertEqual(sorted(people), ['Иванова Мария Петровна', 'Петров Олег'])
        maria = people['Иванова Мария Петровна']
        self.assertEqual([(r['id'], r['role']) for r in maria['reqs']], [(10, 'участник'), (11, 'участник'), (11, 'помощник')])
        self.assertEqual((maria['nick'], maria['city']), ('Маша', 'Казань'))  # собрано из разных заявок
        self.assertEqual(people['Петров Олег']['reqs'][0]['task'], 'вынести декорации')

    def test_attendance_by_request(self):
        people = dbm.checkin_people(self.store)
        marks = {'fio|иванова|мария': {'at': '2026-11-20 10:00:00'}}
        a = dbm.attendance(people, marks)
        # в заявке 11 Мария и участник, и помощник — считаем один раз, участником
        self.assertEqual((a[11]['part'], a[11]['part_came'], a[11]['help']), (1, 1, 0))
        # в заявке 10 участник пришёл, помощник — нет: отдельная пометка
        self.assertEqual((a[10]['part_came'], a[10]['part'], a[10]['missing_help']), (1, 1, ['Петров Олег']))
        self.assertEqual(dbm.attendance(people, {})[10]['missing'], ['Иванова Мария Петровна'])

    def test_form_title_and_duplicates(self):
        titles = dbm.form_titles(self.store)
        self.assertEqual(titles[10], 'Маша')  # названия нет — ник участника
        dup = dbm.possible_duplicates(self.store)
        self.assertEqual(dup, [])  # «Иванова Мария Петровна» и «иванова мария» — один ключ, не двойник
        self.assertEqual(dbm.form_title({1: {'title': 'Команда', 'fields': {'Название команды': ' Лодка ', 'Ник': 'x'}}}), 'Лодка')

    def test_request_card_has_person_key(self):
        d, _ = dbm.request_detail(self.store, 10)
        keys = [s['person']['key'] for s in d['sections'] if s['person']]
        self.assertIn('fio|иванова|мария', keys)


class CheckinMarkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.tmp.name, 'ev'))
        self.p = [mock.patch.object(app, 'DATA_DIR', self.tmp.name),
                  mock.patch.object(app, 'load_config', return_value={'event': 'ev'})]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def test_mark_keeps_first_time_and_unmarks(self):
        first = app.checkin_mark(app.CheckinIn(key='fio|иванова|мария', name='Иванова Мария'))['marks']
        again = app.checkin_mark(app.CheckinIn(key='fio|иванова|мария', name='Иванова Мария'))
        self.assertTrue(again['already'])
        self.assertEqual(again['marks'], first)
        self.assertEqual(app.checkin_mark(app.CheckinIn(key='fio|иванова|мария', on=False))['marks'], {})
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, 'ev', 'отметки.csv')))
        self.assertEqual(app.checkin_marks(), {'marks': {}})

    def test_backup_once_per_interval(self):
        app.checkin_mark(app.CheckinIn(key='a', name='А'))
        app.checkin_mark(app.CheckinIn(key='b', name='Б'))
        files = os.listdir(os.path.join(self.tmp.name, 'ev', 'backups'))
        self.assertEqual(len(files), 1)  # вторая отметка через секунду — новой копии нет


class DuplicatesTest(unittest.TestCase):
    def test_reversed_name_and_shared_phone(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'ev', 'c2.db')
            client = SyncClient([topic(1, 'SOLO')], [req(10, 1, 1), req(11, 1, 2), req(12, 1, 3)])
            client.values = lambda: [
                val(10, 1, 'Участник', 'Фамилия', 'Иванова'), val(10, 1, 'Участник', 'Имя', 'Мария'),
                val(11, 2, 'Участник', 'Фамилия', 'Мария'), val(11, 2, 'Участник', 'Имя', 'Иванова'),
                val(12, 3, 'Участник', 'ФИО', 'Петров Олег'), val(12, 3, 'Участник', 'Телефон', '+7 900 111-22-33'),
                val(10, 1, 'Участник', 'Телефон', '89001112233'),
            ]
            dbm.sync(client, path)
            s = dbm.Store(path)
            try:
                notes = sorted(x['note'] for x in dbm.possible_duplicates(s))
            finally:
                s.close()
        self.assertEqual(notes, ['имя и фамилия в другом порядке', 'один телефон'])


class ConfigPrivacyTest(unittest.TestCase):
    def test_config_only_for_owner(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, 'DATA_DIR', d), \
                mock.patch.object(app, 'CONFIG_PATH', os.path.join(d, 'config.json')):
            app.save_config({'event': 'ev', 'token': 'секрет'})
            self.assertEqual(os.stat(app.CONFIG_PATH).st_mode & 0o077, 0)
            self.assertEqual(app.load_config()['event'], 'ev')


if __name__ == '__main__':
    unittest.main()
