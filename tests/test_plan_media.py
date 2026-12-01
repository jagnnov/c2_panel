"""Сквозная нумерация и имена медиафайлов."""

import unittest

import media
import plan as planm


def rows(n, withdrawn=()):
    return [{'kind': 'item', 'request_id': i, 'withdrawn': i in withdrawn} for i in range(1, n + 1)]


def seqs(rs):
    return [r['seq'] for r in rs]


class Numbering(unittest.TestCase):
    def test_withdrawn_keeps_place(self):
        self.assertEqual(seqs(planm.renumber(rows(4, {2}))), ['001', '002', '003', '004'])

    def test_fixed_numbers_survive_moves(self):
        fixed = {1: 1, 2: 2, 3: 3}
        rs = [{'kind': 'item', 'request_id': i, 'withdrawn': False} for i in (3, 1, 4, 2)]  # переставили, 4 — новая
        self.assertEqual(seqs(planm.renumber(rs, fixed=fixed)), ['003', '001', '004', '002'])

    def test_fixed_withdrawn_without_number(self):
        rs = rows(3, {3})
        self.assertEqual(seqs(planm.renumber(rs, fixed={1: 1, 2: 2})), ['001', '002', ''])

    def test_fix_refix_unfix(self):
        p = {'start': 1, 'pad': 3, 'overrides': {}, 'rows': planm.renumber(rows(4, {2}))}
        planm.edit(p, 'refix')
        self.assertEqual(seqs(p['rows']), ['001', '', '002', '003'])
        planm.edit(p, 'unfix')
        self.assertEqual(seqs(p['rows']), ['001', '002', '003', '004'])

    def test_migrate_compacted_to_fixed(self):
        p = {'overrides': {'compacted': [2], 'withdrawn': [2], 'swaps': [[1, 3]]},
             'rows': [{'kind': 'item', 'request_id': 1, 'seq': '001'}, {'kind': 'item', 'request_id': 2, 'seq': '', 'withdrawn': True},
                      {'kind': 'item', 'request_id': 3, 'seq': '002'}]}
        self.assertTrue(planm.migrate(p))
        self.assertEqual(planm.fixed(p), {1: 1, 3: 2})
        self.assertNotIn('swaps', p['overrides'])
        self.assertTrue(p.get('note'))


def item(kind, ext, field, title='Номер'):
    return {'key': field + ext, 'kind': kind, 'ext': ext, 'field': field, 'fields': {},
            'vars': {'title': title, 'code': 'CS', 'num': '1', 'seq': '001', 'nom': 'Косплей'}}


class FileNames(unittest.TestCase):
    def test_windows_forbidden_and_reserved(self):
        self.assertEqual(media.to_filename('A: b|c/d\\e*f?g"h<i>j. '), "A; b;c;d;efg'hij")
        for name in ('CON', 'con.txt', 'COM1.mp3', 'LPT9'):
            self.assertTrue(media.to_filename(name).startswith('_'), name)

    def test_length_in_bytes(self):
        name = media.to_filename('Я' * 300)
        self.assertLessEqual(len(name.encode('utf-8')), media.NAME_BYTES)

    def test_same_base_different_ext_and_marker(self):
        its = media.plan_paths([item('file', '.mp3', 'Фонограмма'), item('file', '.mp4', 'Видео'),
                                item('image', '.jpg', 'Фото'), item('image', '.jpg', 'Фото')],
                               '{nom}', '{seq} {code} {num}. {title}')
        self.assertEqual([i['rel'] for i in its], ['Косплей/001 CS 1. Номер.mp3', 'Косплей/001 CS 1. Номер.mp4',
                                                   'Косплей/001 CS 1. Номер.jpg', 'Косплей/001 CS 1. Номер [Фото].jpg'])

    def test_full_path_fits_windows(self):
        its = media.plan_paths([item('file', '.mp3', 'Фонограмма', 'Х' * 300)], '{nom}', '{title}', root_len=150)
        self.assertLessEqual(150 + 1 + len(its[0]['rel']), media.MAX_PATH)
        self.assertIn('длина', its[0]['adjusted'])


if __name__ == '__main__':
    unittest.main()
