"""Копии фото и файлов заявок: поиск в папке медиа и ограничение объёма."""

import json
import os
import tempfile
import time
import unittest
from unittest import mock

import app
import media


class FileCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        app._MANIFEST.update(path=None, mtime=None, by_url={})

    def tearDown(self):
        self.tmp.cleanup()

    def test_media_copy_found_by_url(self):
        os.makedirs(os.path.join(self.dir, 'Дефиле'))
        open(os.path.join(self.dir, 'Дефиле', '159 Ornstein.jpg'), 'wb').write(b'jpg')
        man = {'k1': {'rel': 'Дефиле/159 Ornstein.jpg', 'url': 'https://x/uploads/1/2/3.jpg'},
               'k2': {'rel': 'нет/такого.jpg', 'url': 'https://x/uploads/1/2/4.jpg'}}
        json.dump(man, open(os.path.join(self.dir, media.MANIFEST), 'w', encoding='utf-8'))
        with mock.patch.object(app, '_media_target', return_value=self.dir):
            self.assertTrue(app._media_copy('https://x/uploads/1/2/3.jpg').endswith('159 Ornstein.jpg'))
            self.assertIsNone(app._media_copy('https://x/uploads/1/2/4.jpg'))  # файл удалили с диска
            self.assertIsNone(app._media_copy('https://x/uploads/1/2/5.jpg'))

    def test_no_media_folder(self):
        with mock.patch.object(app, '_media_target', return_value=os.path.join(self.dir, 'нет')):
            self.assertIsNone(app._media_copy('https://x/uploads/1/2/3.jpg'))

    def test_prune_removes_oldest(self):
        mb = 1024 * 1024
        now = time.time()
        for i in range(5):
            p = os.path.join(self.dir, '%d.jpg' % i)
            with open(p, 'wb') as f:
                f.truncate(mb)
            os.utime(p, (now - 100 + i, now - 100 + i))
        with mock.patch.object(app, 'FILE_CACHE_MB', 4):
            app._cache_prune(self.dir)
        self.assertEqual(sorted(os.listdir(self.dir)), ['2.jpg', '3.jpg', '4.jpg'])


if __name__ == '__main__':
    unittest.main()
