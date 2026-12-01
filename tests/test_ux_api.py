"""Тесты API этапа UX/UI: безопасная отдача аудио треков и массовая смена статуса."""

import os
import tempfile
import unittest
from unittest import mock

from fastapi import HTTPException

import app
from routes import media_tracks as mt_r
from routes import requests as req_r


class TracksFileSecurityTest(unittest.TestCase):
    def test_valid_file_and_traversal_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, 'Дефиле')
            os.makedirs(sub)
            f = os.path.join(sub, '001.mp3')
            with open(f, 'wb') as fp:
                fp.write(b'ID3')
            with mock.patch.object(app, '_media_target', return_value=d):
                resp = mt_r.tracks_file('Дефиле/001.mp3')
                self.assertEqual(os.path.realpath(resp.path), os.path.realpath(f))
                for bad in ('../secret.txt', '/etc/passwd', '', 'Дефиле/../../x'):
                    with self.assertRaises(HTTPException) as cm:
                        mt_r.tracks_file(bad)
                    self.assertIn(cm.exception.status_code, (400, 403, 404))


class BulkStatusTest(unittest.TestCase):
    def test_bulk_status_worker_skips_same_and_changes_others(self):
        reqs = {1: {'id': 1, 'status': 'approved', 'card_code': 'CS', 'voting_number': 1, 'number': 1},
                2: {'id': 2, 'status': 'pending', 'card_code': 'CS', 'voting_number': 2, 'number': 2}}
        fake_store = mock.Mock()
        fake_store.request.side_effect = lambda rid: reqs.get(rid)
        req_r.BULK_STATUS['cancel'] = False
        req_r.BULK_STATUS['state'] = {'total': 2, 'done': 0, 'changed': 0, 'skipped': 0, 'errors': [],
                                      'current': '', 'status': 'approved', 'status_label': 'Принята',
                                      'finished': False, 'cancelled': False}
        with mock.patch.object(app, 'store', return_value=fake_store), \
                mock.patch.object(req_r, 'request_status') as mock_set:
            req_r._bulk_status_worker([1, 2], 'approved')
        st = req_r.BULK_STATUS['state']
        self.assertTrue(st['finished'])
        self.assertEqual((st['done'], st['changed'], st['skipped'], st['errors']), (2, 1, 1, []))
        self.assertEqual(mock_set.call_count, 1)
        self.assertEqual(mock_set.call_args[0][0], 2)


if __name__ == '__main__':
    unittest.main()
