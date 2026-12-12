import hashlib
import tempfile
import unittest
import argparse
import json
import threading
import requests
from unittest.mock import Mock, patch
from pathlib import Path
from download import Codec, DownloadError, Downloader, atomic, digest, json_bytes, find_chapters, validate_epub

class OfflineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.codec = Codec()

    def test_protocol_known_id(self):
        self.assertEqual(self.codec.encode('3300029509'), 'a6f324b0813ab7206g019cd6')
        body = self.codec.body('3300029509', '1', 'test')
        self.assertTrue(body['s'])

    def test_checksum_rejects_corruption(self):
        with self.assertRaises(DownloadError):
            self.codec.decode([b'0'*32+b'corrupt'])

    def test_native_sanitizer_preserves_notes_and_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            atomic(d/'raw', '<html><body><p>宋词&amp;正文</p><img src="https://res.weread.qq.com/wrepub/a.png" alt="图"/><script>bad()</script></body></html>'.encode())
            self.codec.sanitize(d, 1, '标题', False)
            text = (d/'chapter.xhtml').read_text()
            self.assertIn('宋词', text)
            self.assertNotIn('bad()', text)

    def test_uid_resume_reuses_raw_across_order_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(cache=Path(tmp), book_id='1')
            d = Downloader(args, self.codec, {'wr_vid':'offline'})
            item = {'chapterUid': '10', 'title': '词', 'chapterIdx': 8, '_position': 0}
            directory = d.cache/'10'
            atomic(directory/'raw', '<p>正文</p>'.encode())
            fingerprint = digest(json_bytes({'chapterUid':'10', 'title':'词'}))
            d.manifest = {'chapters': {'10':dict(metadata=fingerprint, raw_sha256=digest((directory/'raw').read_bytes()), plain=False)}}
            d.request = Mock(side_effect=AssertionError('network must not run'))
            self.assertEqual(d.chapter(item), ('10', True))
            self.assertIn('正文', (directory/'chapter.xhtml').read_text())
            d.cache_lock.close()

    def test_auth_denial_stops_without_logging_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(cache=Path(tmp), book_id='1')
            d = Downloader(args, self.codec, {'wr_vid':'offline'})
            response = Mock(status_code=403, content=b'secret', headers={})
            response.iter_content.return_value = [b'secret']
            d.local.session = Mock()
            d.local.session.request.return_value = response
            with self.assertRaises(DownloadError) as caught:
                d.request('/web/book/info')
            self.assertTrue(d.stop.is_set())
            self.assertNotIn('secret', str(caught.exception))
            d.cache_lock.close()

    def test_metadata_duplicate_rejected(self):
        with self.assertRaises(DownloadError):
            find_chapters([{'chapterUid':1,'title':'a'},{'chapterUid':1,'title':'b'}])

class CacheAndPackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.args = argparse.Namespace(cache=self.root, book_id='1', output=self.root/'book.epub', workers=2)
        self.codec = Codec()
        self.d = Downloader(self.args, self.codec, {'wr_vid':'offline'})
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.d.cache_lock.close)

    def cached(self, uid='10', raw=b'<p>body</p>', position=0):
        item = dict(chapterUid=uid, title='title', chapterIdx=position, _position=position)
        atomic(self.d.cache/uid/'raw', raw)
        self.d.manifest.setdefault('chapters', {})[uid] = dict(
            metadata=digest(json_bytes(dict(chapterUid=uid,title='title'))), raw_sha256=digest(raw), plain=False)
        return item

    def test_legacy_fingerprint_migrates_without_content_requests(self):
        item = self.cached()
        old = {k:v for k,v in item.items() if k != '_position'}
        self.d.manifest['chapters']['10']['metadata'] = digest(json_bytes(old))
        atomic(self.d.cache/'metadata.json', json_bytes(dict(toc=[old])))
        self.d.migrate_legacy_cache()
        item.update(chapterIdx=99, _position=4)
        self.d.request = Mock(side_effect=AssertionError('unexpected content request'))
        self.assertEqual(self.d.chapter(item), ('10', True))

    def test_corrupt_raw_refetches_and_replaces_hash(self):
        item = self.cached()
        atomic(self.d.cache/'10'/'raw', b'damaged')
        self.d.local.psvts = 'valid'
        self.d.request = Mock(return_value=Mock(content=b'shard'))
        with patch.object(self.codec, 'decode', return_value=b'<p>repaired</p>'):
            self.assertEqual(self.d.chapter(item), ('10', False))
        self.assertEqual(self.d.request.call_count, 3)
        self.assertEqual((self.d.cache/'10'/'raw').read_bytes(), b'<p>repaired</p>')

    def test_paid_denial_never_cached(self):
        item = dict(chapterUid='10', title='paid', paid=1, _position=0)
        self.d.manifest = {'chapters': {}}
        self.d.local.psvts = 'valid'
        self.d.request = Mock(return_value=Mock(content=b'shard'))
        with patch.object(self.codec, 'decode', return_value='请购买后阅读'.encode()):
            with self.assertRaisesRegex(DownloadError, 'preview rejected'):
                self.d.chapter(item)
        self.assertFalse((self.d.cache/'10'/'raw').exists())
        self.assertFalse(self.d.manifest['chapters'])
        self.assertTrue(self.d.stop.is_set())

    def test_native_notes_images_and_final_zip_references(self):
        item = self.cached(raw=b'<html><body><p>body<img class="qqreader-footnote" alt="annotation"/></p><img src="https://res.weread.qq.com/wrepub/a.png"/></body></html>')
        self.d.request = Mock(side_effect=AssertionError('cached chapters need no network'))
        self.d.chapter(item)
        self.d.image = Mock(return_value=b'\x89PNG\r\n\x1a\nfixture')
        self.d.package([item], 'title', 'author')
        validate_epub(self.args.output)
        import zipfile
        with zipfile.ZipFile(self.args.output) as z:
            self.assertIn('OEBPS/notes000000.xhtml', z.namelist())
            self.assertIn('annotation', z.read('OEBPS/notes000000.xhtml').decode())
            self.assertTrue(any(n.startswith('OEBPS/images/') for n in z.namelist()))

    def test_broken_fragment_preserves_existing_epub(self):
        item = self.cached()
        self.d.chapter(item)
        atomic(self.d.cache/'10'/'chapter.xhtml', b'<html><a href="#missing">broken</a></html>')
        atomic(self.args.output, b'previous valid output')
        with self.assertRaisesRegex(DownloadError, 'fragment'):
            self.d.package([item], 'title', 'author')
        self.assertEqual(self.args.output.read_bytes(), b'previous valid output')

    def test_full_run_packaging_failure_preserves_old_epub(self):
        item = self.cached(raw=b'<p>body<img src="https://res.weread.qq.com/wrepub/a.png"/></p>')
        self.d.manifest['version'] = 1
        info, toc = Mock(), Mock()
        info.json.return_value = {'title':'book'}
        toc.json.return_value = [{k:v for k,v in item.items() if k != '_position'}]
        self.d.request = Mock(side_effect=[info,toc])
        self.d.image = Mock(side_effect=DownloadError('Image download failed'))
        atomic(self.args.output, b'old EPUB retained')
        with self.assertRaisesRegex(DownloadError, 'Image download failed'):
            self.d.run()
        self.assertEqual(self.args.output.read_bytes(), b'old EPUB retained')
        self.assertEqual(self.d.request.call_count, 2)

    def test_same_account_book_lock_rejects_second_writer(self):
        with self.assertRaisesRegex(DownloadError, 'Another downloader'):
            Downloader(self.args, self.codec, {'wr_vid':'offline'})

    def test_auth_failure_stops_bounded_scheduler_and_records_resume(self):
        toc = [dict(chapterUid=str(n), title='chapter', chapterIdx=n) for n in range(20)]
        responses = [Mock(), Mock()]
        responses[0].json.return_value = {'title':'book'}
        responses[1].json.return_value = toc
        self.d.request = Mock(side_effect=responses)
        barrier = threading.Barrier(2)
        started = []
        def chapter(item):
            started.append(item['chapterUid'])
            barrier.wait(timeout=2)
            self.d.stop.set()
            raise DownloadError('Authentication denied')
        self.d.chapter = chapter
        with self.assertRaisesRegex(DownloadError, 'Authentication'):
            self.d.run()
        self.assertEqual(len(started), 2)
        self.assertEqual(json.loads((self.d.cache/'last-run.json').read_text())['status'], 'interrupted')
        self.assertFalse(self.args.output.exists())

    def response(self, value, cookies=None):
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(value).encode()
        response._content_consumed = True
        response.cookies = cookies or requests.cookies.RequestsCookieJar()
        return response

    def test_service_error_sanitizes_message_and_does_not_renew_busy(self):
        self.d.local.session = Mock()
        self.d.local.session.request.return_value = self.response(
            {'errcode': -10102, 'errmsg': 'busy offline https://secret.invalid/token'})
        with self.assertRaisesRegex(DownloadError, 'HTTP 200, code -10102') as error:
            self.d.request('/web/book/info')
        self.assertNotIn('offline', str(error.exception))
        self.assertNotIn('secret.invalid', str(error.exception))
        self.assertEqual(self.d.local.session.request.call_count, 1)

    def test_rotated_cookie_reaches_new_worker(self):
        jar = requests.cookies.RequestsCookieJar()
        jar.set('wr_skey', 'rotated', domain='weread.qq.com', path='/')
        self.d.local.session = Mock()
        self.d.local.session.request.return_value = self.response({'ok': True}, jar)
        self.d.request('/web/book/info')
        del self.d.local.session
        self.assertEqual(self.d.cookies['wr_skey'], 'rotated')
        session = self.d.session()
        with patch.object(session, 'request', return_value=self.response({'ok': True})):
            self.d.request('/web/book/info')
        self.assertEqual(session.cookies.get('wr_skey'), 'rotated')

    def test_dotted_rotation_sends_only_one_cookie_value(self):
        self.d.cookie_jar.set('wr_skey', 'old', domain='weread.qq.com', path='/')
        jar = requests.cookies.RequestsCookieJar()
        jar.set('wr_skey', 'rotated', domain='.weread.qq.com', path='/web')
        session = self.d.session()
        headers = []
        def send(request, **kwargs):
            headers.append(request.headers.get('Cookie', ''))
            return self.response({'ok': True}, jar if len(headers) == 1 else None)
        with patch.object(session, 'send', side_effect=send):
            self.d.request('/web/book/info')
            self.d.request('/web/book/info')
        self.assertEqual(headers[1].count('wr_skey='), 1)
        self.assertIn('wr_skey=rotated', headers[1])
        self.assertNotIn('wr_skey=old', headers[1])

    def test_stale_inflight_cookie_cannot_overwrite_renewal(self):
        self.d.cookies.update(wr_skey='old', wr_rt='refresh')
        self.d.cookie_jar.set('wr_skey', 'old', domain='weread.qq.com', path='/')
        started, release = threading.Event(), threading.Event()
        stale_jar, renewed_jar = requests.cookies.RequestsCookieJar(), requests.cookies.RequestsCookieJar()
        stale_jar.set('wr_skey', 'stale', domain='.weread.qq.com', path='/')
        renewed_jar.set('wr_skey', 'renewed', domain='.weread.qq.com', path='/')
        errors = []
        def stale_worker():
            self.d.local.session = Mock()
            def delayed(*args, **kwargs):
                started.set()
                if not release.wait(5):
                    raise AssertionError('renewal did not complete')
                return self.response({'ok': True}, stale_jar)
            self.d.local.session.request.side_effect = delayed
            try:
                self.d.request('/web/book/info')
            except Exception as error:
                errors.append(error)
        thread = threading.Thread(target=stale_worker)
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            self.d.local.session = Mock()
            self.d.local.session.request.side_effect = [self.response({'errcode': -2012}),
                self.response({'succeed': True}, renewed_jar), self.response({'ok': True})]
            self.d.request('/web/book/info')
        finally:
            release.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(self.d.cookies['wr_skey'], 'renewed')
        self.assertEqual(self.d.cookie_jar.get('wr_skey'), 'renewed')

    def test_changed_account_rejected_before_chapter_cache_write(self):
        item = dict(chapterUid=10, title='Chapter', chapterIdx=1)
        self.d.manifest = {'chapters': {}}
        self.d.local.psvts = 'authorized'
        jar = requests.cookies.RequestsCookieJar()
        jar.set('wr_vid', 'different-account', domain='.weread.qq.com', path='/')
        jar.set('wr_skey', 'different-key', domain='.weread.qq.com', path='/')
        self.d.local.session = Mock()
        self.d.local.session.request.return_value = self.response({'bookId': '1'}, jar)
        with self.assertRaisesRegex(DownloadError, 'Account changed'):
            self.d.chapter(item)
        self.assertTrue(self.d.stop.is_set())
        self.assertEqual(self.d.cookies['wr_vid'], 'offline')
        self.assertFalse((self.d.cache/'10'/'raw').exists())
        self.assertEqual(self.d.manifest['chapters'], {})

    def test_expired_session_renews_once_then_retries_original(self):
        self.d.cookies.update(wr_skey='old', wr_rt='refresh')
        self.d.local.session = Mock()
        jar = requests.cookies.RequestsCookieJar()
        jar.set('wr_skey', 'renewed', domain='weread.qq.com', path='/')
        self.d.local.session.request.side_effect = [self.response({'errcode': -2012}),
            self.response({'succeed': True}, jar), self.response({'ok': True})]
        self.assertEqual(self.d.request('/web/book/info').json(), {'ok': True})
        self.assertEqual(self.d.local.session.request.call_count, 3)
        self.assertEqual(self.d.cookies['wr_skey'], 'renewed')

    def test_429_waits_then_success(self):
        response = Mock(status_code=429, headers={'Retry-After':'7'})
        response.iter_content.return_value = [b'limit']
        success = Mock(status_code=200, headers={})
        success.iter_content.return_value = [b'ok']
        self.d.local.session = Mock()
        self.d.local.session.request.side_effect = [response, success]
        with patch.object(self.d.stop, 'wait', return_value=False) as wait:
            self.d.request('/web/book/info')
            wait.assert_called_once_with(7)

if __name__ == '__main__':
    unittest.main()
