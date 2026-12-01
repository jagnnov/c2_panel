"""Выбор папки внутри программы: список папок и создание новой."""

import os
import tempfile
import unittest

from fastapi import HTTPException

import app


class DirsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        os.makedirs(os.path.join(self.root, 'Б'))
        os.makedirs(os.path.join(self.root, 'а'))
        os.makedirs(os.path.join(self.root, '.скрытая'))
        open(os.path.join(self.root, 'файл.mp3'), 'w').close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_only_visible_dirs_sorted(self):
        r = app.list_dirs(app.PathIn(path=self.root))
        self.assertEqual(r['path'], self.root)
        self.assertEqual(r['dirs'], ['а', 'Б'])
        self.assertEqual(r['parent'], os.path.dirname(self.root))

    def test_missing_path_shows_nearest_existing(self):
        r = app.list_dirs(app.PathIn(path=os.path.join(self.root, 'нет', 'и этой')))
        self.assertEqual(r['path'], self.root)

    def test_mkdir(self):
        r = app.make_dir(app.MkdirIn(path=self.root, name='Медиа FAN'))
        self.assertTrue(os.path.isdir(r['path']))
        for bad in ('a:b', 'CON', 'nul.txt', 'точка.', '..', ''):
            with self.assertRaises(HTTPException, msg=bad):
                app.make_dir(app.MkdirIn(path=self.root, name=bad))


if __name__ == '__main__':
    unittest.main()
