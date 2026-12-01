"""Связь с сайтом: повтор чтения, когда сайт отвечает «занят» (503)."""

import gzip
import io
import unittest
import urllib.request
from unittest import mock
from urllib.error import HTTPError

import c2api


def busy(code=503):
    return HTTPError('https://x/uploads/1.jpg', code, 'busy', {}, io.BytesIO(b''))


class BusyRetryTest(unittest.TestCase):
    def setUp(self):
        self.c = c2api.C2Client('test', 'k', 's')
        sleep = mock.patch('c2api.time.sleep')
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        c2api._BUSY['until'] = 0

    def run_with(self, answers, req):
        calls = []

        def once(r, retry, read):
            calls.append(1)
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        with mock.patch.object(self.c, '_open_once', side_effect=once):
            return self.c._open(req), len(calls)

    def test_get_retried_after_503(self):
        res, n = self.run_with([busy(), busy(502), 'ok'], urllib.request.Request('https://x/a.jpg'))
        self.assertEqual((res, n), ('ok', 3))

    def test_gives_up_after_limit(self):
        with self.assertRaises(HTTPError):
            self.run_with([busy()] * (c2api.BUSY_RETRIES + 1), urllib.request.Request('https://x/a.jpg'))

    def test_write_never_retried(self):
        with self.assertRaises(HTTPError):
            self.run_with([busy(), 'ok'], urllib.request.Request('https://x/api', data=b'{}'))

    def test_read_post_retried_after_503(self):
        answers = [busy(), b'{"comments": [{"content": "hi"}]}']
        calls = []

        def once(r, retry, read):
            calls.append((r.get_method(), retry))
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        with mock.patch.object(self.c, '_open_once', side_effect=once):
            res = self.c.comments(42)
        self.assertEqual(res, [{'content': 'hi'}])
        self.assertEqual(calls, [('POST', True), ('POST', True)])

    def test_write_call_never_retried(self):
        calls = []

        def once(r, retry, read):
            calls.append((r.get_method(), retry))
            raise busy()
        with mock.patch.object(self.c, '_open_once', side_effect=once):
            with self.assertRaises(c2api.C2Error):
                self.c.add_comment(42, 'hello')
        self.assertEqual(calls, [('POST', False)])

    def test_404_not_retried(self):
        with self.assertRaises(HTTPError):
            self.run_with([busy(404), 'ok'], urllib.request.Request('https://x/a.jpg'))

    def test_preview_url(self):
        self.assertTrue(self.c.upload_url(1, 2, '99', True, 'medium').endswith('/uploads/1/2/99_medium.jpg'))
        self.assertTrue(self.c.upload_url(1, 2, '99', True).endswith('/uploads/1/2/99.jpg'))


class Resp:
    def __init__(self, ctype):
        self.headers = {'Content-Type': ctype}
        self.closed = False

    def close(self):
        self.closed = True


class StubPageTest(unittest.TestCase):
    """Перегруженный сайт отдаёт вместо файла страницу «Технические работы» с кодом 200."""

    def setUp(self):
        self.c = c2api.C2Client('test', 'k', 's')
        sleep = mock.patch('c2api.time.sleep')
        sleep.start()
        self.addCleanup(sleep.stop)
        c2api._BUSY['until'] = 0
        self.addCleanup(lambda: c2api._BUSY.update(until=0))
        self.url = self.c.base + '/uploads/1/2/3.jpg'

    def test_stub_page_retried(self):
        stub, img = Resp('text/html; charset=utf-8'), Resp('image/jpeg')
        with mock.patch.object(self.c, '_open', side_effect=[stub, img]):
            r = self.c.open_download(self.url)
        self.assertIs(r._r, img)
        self.assertTrue(stub.closed)
        r.close()

    def test_site_files_queue(self):
        """Файлы сайта занимают общую очередь до закрытия; ошибка место не съедает."""
        with mock.patch.object(self.c, '_open', side_effect=lambda r: Resp('image/jpeg')):
            held = [self.c.open_download(self.url) for _ in range(c2api.SITE_FILES_AT_ONCE)]
            self.assertFalse(c2api.SITE_FILES.acquire(blocking=False))  # очередь занята
            held[0].close()
            held[0].close()  # повторное закрытие не освобождает место дважды
            self.assertTrue(c2api.SITE_FILES.acquire(blocking=False))
            c2api.SITE_FILES.release()
            for h in held[1:]:
                h.close()
        with mock.patch.object(self.c, '_open', side_effect=c2api.URLError('нет связи')):
            with self.assertRaises(c2api.URLError):
                self.c.open_download(self.url)
        for _ in range(c2api.SITE_FILES_AT_ONCE):
            self.assertTrue(c2api.SITE_FILES.acquire(blocking=False))
        for _ in range(c2api.SITE_FILES_AT_ONCE):
            c2api.SITE_FILES.release()

    def test_gzip_api(self):
        body = gzip.compress('{"a": "б"}'.encode('utf-8'))

        class R(io.BytesIO):
            headers = {'Content-Encoding': 'gzip'}
        with mock.patch.dict(c2api._OPENERS, {'direct': mock.Mock(open=lambda req, timeout: R(body))}), \
                mock.patch('c2api._routes', return_value=['direct']):
            self.assertEqual(self.c.call('x/get'), {'a': 'б'})

    def test_stub_page_gives_clear_error(self):
        with mock.patch.object(self.c, '_open', side_effect=lambda r: Resp('text/html')):
            with self.assertRaises(c2api.URLError) as cm:
                self.c.open_download(self.url)
        self.assertIn('Технические работы', str(cm.exception))

    def test_html_outside_uploads_passes(self):
        page = Resp('text/html')
        with mock.patch.object(self.c, '_open', return_value=page):
            self.assertIs(self.c.open_download('https://disk.example/x'), page)


if __name__ == '__main__':
    unittest.main()
