#!/usr/bin/env python3
"""Authorized desktop WeRead downloader; production protocol/codec, UID cache."""
import argparse
import base64
import concurrent.futures
import ctypes as C
import hashlib
import fcntl
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import threading
import time
from urllib.parse import quote, urlparse, unquote
import posixpath
import xml.etree.ElementTree as ET
import zipfile
from email.utils import parsedate_to_datetime
import requests

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
HOST = 'https://weread.qq.com'
VERSION = 1

class DownloadError(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(path.name + '.part')
    with open(tmp, 'wb') as f:
        os.chmod(tmp, 0o600)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True).encode()


class Codec:
    def __init__(self):
        native = HERE / 'native'
        lib = native / 'codec.dylib'
        sources = [native / 'bridge.cpp', ROOT / 'lib/WeReadWebApi/src/WeReadProtocol.cpp',
                   ROOT / 'lib/WeReadWebApi/src/WeReadXhtmlCodec.cpp',
                   ROOT / 'freeink-sdk/libs/network/JsonSax/src/StreamingJsonParser.cpp',
                   ROOT / 'lib/Epub/Epub/htmlEntities.cpp']
        dependencies = sources + list(native.glob('*.h')) + list((ROOT / 'lib/WeReadWebApi/src').glob('*.h'))
        if not lib.exists() or any(p.stat().st_mtime > lib.stat().st_mtime for p in dependencies):
            subprocess.run(['c++', '-std=c++17', '-dynamiclib', '-DCROSSPOINT_EMULATED=1',
                            '-I' + str(native), '-I' + str(ROOT / 'lib/WeReadWebApi/src'),
                            '-I' + str(ROOT / 'freeink-sdk/libs/network/JsonSax/include'),
                            '-I' + str(ROOT / 'lib/Epub'), *map(str, sources), '-o', str(lib)], check=True)
        self.lib = C.CDLL(str(lib))
        self.callback_type = C.CFUNCTYPE(C.c_bool, C.c_void_p, C.c_size_t, C.c_void_p)
        def md5(data, n, out):
            C.memmove(out, hashlib.md5(C.string_at(data, n)).hexdigest().encode() + b'\0', 33)
            return True
        self.md5 = self.callback_type(md5)
        self.lib.wr_encode.argtypes = [C.c_char_p, self.callback_type, C.c_void_p, C.c_size_t]
        self.lib.wr_encode.restype = C.c_bool
        self.lib.wr_sign.argtypes = [C.c_char_p, C.c_void_p, C.c_size_t]
        self.lib.wr_sign.restype = C.c_bool
        self.lib.wr_swaps.argtypes = [C.c_size_t, C.c_void_p, C.c_size_t, C.c_void_p]
        self.lib.wr_swaps.restype = C.c_size_t
        self.lib.wr_decode.argtypes = [C.c_void_p, C.c_size_t, C.c_void_p, C.c_size_t]
        self.lib.wr_decode.restype = C.c_long
        self.lib.wr_sanitize.argtypes = [C.c_char_p]*4 + [C.c_uint, C.c_char_p, C.c_bool]
        self.lib.wr_sanitize.restype = C.c_bool
        self.lib.wr_has_xhtml.argtypes = [C.c_void_p, C.c_size_t]
        self.lib.wr_has_xhtml.restype = C.c_bool

    def encode(self, value):
        out = C.create_string_buffer(256)
        if not self.lib.wr_encode(str(value).encode(), self.md5, out, len(out)):
            raise DownloadError('Invalid protocol identifier')
        return out.value.decode()

    def body(self, book, uid, ps):
        now = int(time.time())
        pc = self.encode(now)
        if pc == ps:
            now += 1
            pc = self.encode(now)
        r = random.randrange(10000)**2
        b, c = self.encode(book), self.encode(uid)
        query = f'b={b}&c={c}&ct={now}&pc={pc}&prevChapter=false&ps={quote(ps, safe="")}&r={r}&sc=1&st=0'
        out = C.create_string_buffer(64)
        if not self.lib.wr_sign(query.encode(), out, len(out)):
            raise DownloadError('Protocol signing failed')
        return dict(b=b, c=c, r=r, ct=now, ps=ps, pc=pc, sc=1, prevChapter='false', st=0, s=out.value.decode())

    def decode(self, shards):
        parts = []
        for data in shards:
            if len(data) <= 32 or hashlib.md5(data[32:]).hexdigest().encode() != data[:32].lower():
                raise DownloadError('Chapter shard checksum failed')
            parts.append(data[32:])
        encoded = bytearray(b''.join(parts)[1:])
        n = len(encoded)
        tail = bytes(encoded[-min(4, (n+9)//10):])
        positions = (C.c_uint32 * 10)()
        count = self.lib.wr_swaps(n, tail, len(tail), positions)
        if not count or count % 2:
            raise DownloadError('Chapter shuffle invalid')
        for pair in range(count, 1, -2):
            for delta in (1, 0):
                left, right = positions[pair-1]+delta, positions[pair-2]+delta
                if left < n and right < n:
                    encoded[left], encoded[right] = encoded[right], encoded[left]
        out = C.create_string_buffer(n)
        size = self.lib.wr_decode(bytes(encoded), n, out, n)
        if size <= 0:
            raise DownloadError('Chapter decoding failed')
        return out.raw[:size]

    def has_xhtml(self, data):
        return self.lib.wr_has_xhtml(data, len(data))

    def sanitize(self, directory, index, title, plain):
        paths = [directory / n for n in ('raw', 'chapter.xhtml', 'images.idx', 'notes.xhtml')]
        if not self.lib.wr_sanitize(*[os.fsencode(p) for p in paths], index, title.encode(), plain):
            raise DownloadError('Native XHTML sanitization failed')
        ET.parse(paths[1])


def load_session(path):
    data = base64.b64decode(Path(path).read_bytes(), validate=True)
    key = bytes((2, 0, 0, 0, 0, 1))
    decoded = bytes(v ^ key[i % 6] for i, v in enumerate(data))
    fields = decoded.decode().split('\n')
    if len(fields) != 5 or fields[0] != 'WRA1' or not fields[1] or not fields[2] or fields[4]:
        raise DownloadError('Invalid simulator login file; log in using the Mac simulator')
    if any(re.search(r'[\x00-\x20;]', v) for v in fields[1:4]):
        raise DownloadError('Invalid login cookie')
    return dict(zip(('wr_vid', 'wr_skey', 'wr_rt'), fields[1:4]))


def find_chapters(value):
    result = []
    def walk(v):
        if isinstance(v, dict):
            if 'chapterUid' in v and 'title' in v:
                result.append(v)
            else:
                for child in v.values():
                    walk(child)
        elif isinstance(v, list):
            for child in v:
                walk(child)
    walk(value)
    result.sort(key=lambda c: int(c.get('chapterIdx', 0)))
    if not result or len({str(c['chapterUid']) for c in result}) != len(result):
        raise DownloadError('Missing or duplicated chapter metadata')
    return result


class RequestGate:
    """One request-start budget and cooldown shared by every worker."""
    def __init__(self, stop, rate=1.0, clock=time.monotonic, wait=None):
        if not 0 < rate <= 2:
            raise ValueError('requests per second must be greater than zero and at most 2')
        self.stop, self.clock = stop, clock
        self.wait = wait or stop.wait
        self.interval = 1.0 / rate
        self.lock = threading.Lock()
        self.next_start = self.cooldown_until = 0.0

    def acquire(self):
        while not self.stop.is_set():
            with self.lock:
                now = self.clock()
                delay = max(self.next_start, self.cooldown_until) - now
                if delay <= 0:
                    self.next_start = now + self.interval
                    return now
            self.wait(delay)
        raise DownloadError('Download stopped; completed chapters remain cached')

    def cooldown(self, delay):
        with self.lock:
            self.cooldown_until = max(self.cooldown_until, self.clock() + delay)


class Downloader:
    def __init__(self, args, codec, cookies):
        self.args, self.codec, self.cookies = args, codec, dict(cookies)
        self.cookie_lock = threading.Lock()
        self.renew_lock = threading.Lock()
        self.cookie_generation = 0
        self.account_vid = cookies['wr_vid']
        self.cookie_jar = requests.cookies.RequestsCookieJar()
        for name, value in cookies.items():
            if value:
                self.cookie_jar.set(name, value, domain='weread.qq.com', path='/')
        self.local = threading.local()
        self.stop = threading.Event()
        self.gate = RequestGate(self.stop, getattr(args, 'requests_per_second', 1.0))
        self.metrics_lock = threading.Lock()
        self.metrics = dict(requests=0, network_failures=0, rate_limits=0, http_failures=0,
                            service_failures=0, retry_attempts=0)
        self.cache = args.cache / hashlib.sha256(cookies['wr_vid'].encode()).hexdigest()[:24] / args.book_id
        self.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.cache_lock = open(self.cache / '.lock', 'a')
        try:
            fcntl.flock(self.cache_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.cache_lock.close()
            raise DownloadError('Another downloader is using this account/book cache') from None
        self.manifest_path = self.cache / 'manifest.json'
        self.manifest = json.loads(self.manifest_path.read_text()) if self.manifest_path.exists() else {}
        self.lock = threading.Lock()
        self.migrate_legacy_cache()

    def migrate_legacy_cache(self):
        metadata = self.cache / 'metadata.json'
        if not metadata.exists():
            return
        try:
            chapters = find_chapters(json.loads(metadata.read_text())['toc'])
        except (ValueError, KeyError, DownloadError):
            return
        for index, item in enumerate(chapters):
            prior = self.manifest.get('chapters', {}).get(str(item['chapterUid']), {})
            legacy = {digest(json_bytes(item)), digest(json_bytes({**item, '_position': index}))}
            if prior.get('metadata') in legacy:
                prior['metadata'] = digest(json_bytes({k:v for k,v in item.items() if k not in ('chapterIdx', '_position')}))
        # Raw SHA-256 is still verified before any migrated entry is reused.

    def session(self):
        if not hasattr(self.local, 'session'):
            s = requests.Session()
            s.headers.update({'User-Agent': 'Mozilla/5.0', 'Origin': HOST, 'Referer': HOST+'/',
                              'Accept': 'application/json, text/plain, */*'})
            self.local.session = s
        return self.local.session

    def service_error(self, response, value):
        code = value.get('errcode') or value.get('errCode')
        numeric = str(code) if isinstance(code, int) else 'unknown'
        message = str(value.get('errmsg') or value.get('errMsg') or '')[:240]
        with self.cookie_lock:
            for cookie in self.cookie_jar:
                if cookie.value:
                    message = message.replace(cookie.value, '[redacted]')
        message = re.sub(r'https?://\S+|[A-Za-z0-9_=/+%-]{16,}', '[redacted]', message)
        message = re.sub(r'[\x00-\x1f\x7f]', ' ', message)
        return f'Service rejected request (HTTP {response.status_code}, code {numeric}): {message}'

    def metric(self, name):
        with self.metrics_lock:
            self.metrics[name] += 1

    def rate_limit(self, response, attempt):
        self.metric('rate_limits')
        if attempt == 3:
            self.stop.set()
            raise DownloadError('Service rate limit reached after 4 attempts; retry later with cached chapters')
        # A malformed or distant Retry-After cannot produce an unbounded wait.
        try:
            retry_after = float(response.headers.get('Retry-After', '0'))
        except (ValueError, TypeError):
            try:
                retry_after = parsedate_to_datetime(response.headers.get('Retry-After', '')).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                retry_after = 0
        self.gate.cooldown(min(240, max(60 * 2**attempt, retry_after)))

    def request(self, path, body=None, referer=None, allow_renew=True):
        for attempt in range(4):
            if self.stop.is_set():
                raise DownloadError('Download stopped; completed chapters remain cached')
            self.gate.acquire()
            if attempt:
                self.metric('retry_attempts')
            try:
                session = self.session()
                with self.cookie_lock:
                    session.cookies.clear()
                    session.cookies.update(self.cookie_jar)
                    sent_skey = self.cookies.get('wr_skey')
                    sent_generation = self.cookie_generation
                self.metric('requests')
                response = session.request('POST' if body is not None else 'GET', HOST+path,
                    json=body, headers={'Referer': referer or HOST+'/'}, timeout=(15, 45), allow_redirects=False, stream=True)
                with self.cookie_lock:
                    received = [cookie for cookie in
                        (response.cookies if isinstance(response.cookies, requests.cookies.RequestsCookieJar) else ())
                        if cookie.name.startswith('wr_') and cookie.domain.lstrip('.') == 'weread.qq.com']
                    if any(cookie.name == 'wr_vid' and cookie.value != self.account_vid for cookie in received):
                        response.close()
                        self.stop.set()
                        raise DownloadError('Account changed; start a new download with the intended account')
                    # An older in-flight response must never undo a newer session rotation.
                    if sent_generation == self.cookie_generation:
                        changed = False
                        for cookie in received:
                            old = self.cookie_jar.get(cookie.name, domain='weread.qq.com', path='/')
                            if old != cookie.value:
                                changed = True
                            # Canonical scope avoids duplicate old/new values in the Cookie header.
                            self.cookie_jar.set(cookie.name, cookie.value, domain='weread.qq.com', path='/')
                            if cookie.name in ('wr_vid', 'wr_skey', 'wr_rt'):
                                self.cookies[cookie.name] = cookie.value
                        if changed:
                            self.cookie_generation += 1
                content = bytearray()
                limit = 32*1024*1024 if '/chapter/' in path else 8*1024*1024
                for block in response.iter_content(65536):
                    content.extend(block)
                    if len(content) > limit:
                        response.close()
                        raise DownloadError('Service response exceeds desktop safety limit')
                response._content = bytes(content)
                response._content_consumed = True
                response.close()
            except requests.RequestException:
                self.metric('network_failures')
                if attempt == 3:
                    raise DownloadError('Network request failed after retries') from None
                self.stop.wait(2**attempt)
                continue
            if response.status_code >= 400:
                self.metric('http_failures')
            if response.status_code in (401, 403):
                self.stop.set()
                raise DownloadError('Authentication or access denied; resume after confirming account access')
            if response.status_code == 429:
                self.rate_limit(response, attempt)
                continue
            if response.status_code >= 500:
                if attempt == 3:
                    raise DownloadError('Service unavailable after retries')
                self.stop.wait(2**attempt)
                continue
            if response.status_code != 200:
                raise DownloadError(f'Unexpected service status {response.status_code}')
            if response.content.lstrip().startswith(b'{'):
                try:
                    value = response.json()
                except ValueError:
                    value = None
                if isinstance(value, dict) and (value.get('errcode') or value.get('errCode')):
                    code = value.get('errcode') or value.get('errCode')
                    message = str(value.get('errmsg') or value.get('errMsg') or '').strip()
                    if code == -10102 and message == 'Hit api rate limit.':
                        self.rate_limit(response, attempt)
                        continue
                    self.metric('service_failures')
                    if code == -2012 and allow_renew and self.cookies.get('wr_rt'):
                        with self.renew_lock:
                            if self.cookies.get('wr_skey') == sent_skey:
                                renewed = self.request('/web/login/renewal',
                                    {'rq': '%2Fweb%2Fbook%2Fread', 'ql': False}, allow_renew=False).json()
                                if not renewed.get('succeed'):
                                    self.stop.set()
                                    raise DownloadError('Session renewal failed; log in using the Mac simulator')
                        return self.request(path, body, referer, allow_renew=False)
                    self.stop.set()
                    raise DownloadError(self.service_error(response, value))
            return response
        raise DownloadError('Request retry exhausted')

    def chapter(self, item):
        uid = str(item['chapterUid'])
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', uid):
            raise DownloadError('Invalid chapter UID')
        directory = self.cache / uid
        directory.mkdir(exist_ok=True, mode=0o700)
        fingerprint = digest(json_bytes({k:v for k,v in item.items() if k not in ('chapterIdx', '_position')}))
        prior = self.manifest['chapters'].get(uid, {})
        raw = directory / 'raw'
        reused = prior.get('metadata') == fingerprint and raw.exists() and digest(raw.read_bytes()) == prior.get('raw_sha256')
        plain = prior.get('plain', False)
        if not reused:
            referer = HOST+'/web/reader/'+self.codec.encode(self.args.book_id)+'k'+self.codec.encode(uid)
            page = '' if getattr(self.local, 'psvts', None) else self.request(referer[len(HOST):], referer=referer).text
            match = re.search(r'["\']psvts["\']\s*:\s*["\']([^"\']+)', page)
            if getattr(self.local, 'psvts', None):
                match = re.match(r'(.+)', self.local.psvts)
            if not match or not re.fullmatch(r'[A-Za-z0-9_\-+=/.:%]{1,255}', match[1]):
                self.stop.set()
                raise DownloadError('Reader authorization unavailable; no content was substituted')
            self.local.psvts = match[1]
            def shard(name):
                return self.request('/web/book/chapter/'+name, self.codec.body(self.args.book_id, uid, match[1]), referer).content
            first = shard('e_0')
            plain = first.lstrip().startswith(b'{')
            if plain:
                try:
                    primary = json.loads(first)
                except ValueError:
                    raise DownloadError('Invalid primary chapter response') from None
                if not primary.get('bookId'):
                    raise DownloadError('Empty or denied chapter content')
                shards = [shard('t_0'), shard('t_1')]
            else:
                shards = [first, shard('e_1'), shard('e_3')]
            decoded = self.codec.decode(shards)
            decoded.decode('utf-8')
            if item.get('paid') and not plain and not self.codec.has_xhtml(decoded):
                self.stop.set()
                raise DownloadError('Paid chapter preview rejected; no denial text was cached')
            atomic(raw, decoded)
            with self.lock:
                self.manifest['chapters'][uid] = dict(metadata=fingerprint, raw_sha256=digest(decoded), plain=plain)
                atomic(self.manifest_path, json_bytes(self.manifest))
        self.codec.sanitize(directory, int(item['_position']), str(item['title']), plain)
        return uid, reused

    def run(self):
        started = time.monotonic()
        self.run_progress = dict(chapters=0, reused=0)
        try:
            self._run()
        except BaseException:
            self.stop.set()
            # Include metadata/packaging failures as well as chapter failures.
            path = self.cache / 'last-run.json'
            record = dict(self.run_progress)
            record.update(status='interrupted', seconds=time.monotonic()-started,
                          workers=self.args.workers, metrics=dict(self.metrics))
            atomic(path, json_bytes(record))
            raise

    def _run(self):
        info = self.request('/web/book/info?bookId='+quote(self.args.book_id)).json()
        toc = self.request('/web/book/chapterInfos', {'bookIds': [self.args.book_id]}).json()
        chapters = find_chapters(toc)
        for position, item in enumerate(chapters):
            item['_position'] = position
        self.manifest = {'version': VERSION, 'book_id': self.args.book_id, 'metadata_sha256': digest(json_bytes(toc)),
                         'chapters': self.manifest.get('chapters', {}) if self.manifest.get('version') == VERSION else {}}
        atomic(self.cache / 'metadata.json', json_bytes({'info': info, 'toc': toc}))
        atomic(self.manifest_path, json_bytes(self.manifest))
        print(f'Chapters: {len(chapters)}; workers: {self.args.workers}', flush=True)
        started = time.monotonic()
        count = reused = 0
        try:
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=self.args.workers)
            try:
                pending = iter(chapters)
                active = {pool.submit(self.chapter, c) for c in [next(pending, None) for _ in range(self.args.workers)] if c}
                while active:
                    done, active = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
                    for future in done:
                        try:
                            _, hit = future.result()
                        except BaseException:
                            self.stop.set()
                            raise
                        count += 1
                        reused += hit
                        self.run_progress.update(chapters=count, reused=reused)
                        if count % 10 == 0 or count == len(chapters):
                            print(f'Completed {count}/{len(chapters)}; reused {reused}', flush=True)
                        item = next(pending, None)
                        if item and not self.stop.is_set():
                            active.add(pool.submit(self.chapter, item))
            finally:
                if sys.exc_info()[0] is not None:
                    self.stop.set()
                pool.shutdown(wait=True, cancel_futures=True)
        except BaseException:
            self.stop.set()
            atomic(self.cache/'last-run.json', json_bytes(dict(status='interrupted', chapters=count, reused=reused, seconds=time.monotonic()-started, workers=self.args.workers, metrics=self.metrics)))
            raise
        title = info.get('title', self.args.book_id)
        author = info.get('author', '')
        self.package(chapters, title, author)
        elapsed = time.monotonic()-started
        atomic(self.cache/'last-run.json', json_bytes(dict(status='complete', chapters=count, reused=reused, seconds=elapsed, workers=self.args.workers, output=str(self.args.output), metrics=self.metrics)))
        print(f'Validated EPUB: {self.args.output}; cache reused {reused}/{count}; seconds {elapsed:.1f}', flush=True)

    def package(self, chapters, title, author):
        from html import escape
        output = self.args.output
        output.parent.mkdir(parents=True, exist_ok=True)
        tmp = output.with_name(output.name+'.part')
        entries, spine, nav = [], [], []
        with zipfile.ZipFile(tmp, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('mimetype', 'application/epub+zip', compress_type=zipfile.ZIP_STORED)
            z.writestr('META-INF/container.xml', '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
            for i, item in enumerate(chapters):
                directory = self.cache / str(item['chapterUid'])
                chapter_index = int(item['_position'])
                name = f'ch{chapter_index:06}.xhtml'
                z.write(directory/'chapter.xhtml', 'OEBPS/'+name)
                entries.append(f'<item id="c{i}" href="{name}" media-type="application/xhtml+xml"/>')
                spine.append(f'<itemref idref="c{i}"/>')
                nav.append(f'<li><a href="{name}">{escape(str(item["title"]))}</a></li>')
                notes = directory/'notes.xhtml'
                if notes.stat().st_size:
                    z.write(notes, 'OEBPS/'+f'notes{chapter_index:06}.xhtml')
                    entries.append(f'<item id="n{i}" href="notes{chapter_index:06}.xhtml" media-type="application/xhtml+xml"/>')
                records = (directory/'images.idx').read_bytes()
                if len(records) % 576:
                    raise DownloadError('Invalid native image index')
                for j in range(0, len(records), 576):
                    href = records[j:j+64].split(b'\0')[0].decode()
                    url = records[j+64:j+576].split(b'\0')[0].decode()
                    data = self.image(url)
                    z.writestr('OEBPS/'+href, data)
                    media = 'image/png' if href.endswith('.png') else 'image/jpeg'
                    entries.append(f'<item id="im{i}_{j}" href="{escape(href)}" media-type="{media}"/>')
            z.writestr('OEBPS/nav.xhtml', '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head><body><nav epub:type="toc"><ol>'+''.join(nav)+'</ol></nav></body></html>')
            z.writestr('OEBPS/content.opf', '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">weread:'+escape(self.args.book_id)+'</dc:identifier><dc:title>'+escape(str(title))+'</dc:title><dc:creator>'+escape(str(author))+'</dc:creator><dc:language>zh</dc:language><meta property="dcterms:modified">'+time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())+'</meta></metadata><manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'+''.join(entries)+'</manifest><spine>'+''.join(spine)+'</spine></package>')
        validate_epub(tmp)
        os.replace(tmp, output)

    def image(self, url):
        parsed = urlparse(url)
        if parsed.scheme != 'https' or not parsed.hostname or not (parsed.hostname == 'qpic.cn' or parsed.hostname.endswith('.qpic.cn') or parsed.hostname in ('res.weread.qq.com', 'wfqqreader-1252317822.image.myqcloud.com')):
            raise DownloadError('Unexpected image host; cached original chapter retained')
        path = self.cache / 'images' / digest(url.encode())
        checksum = path.with_suffix('.sha256')
        if path.exists() and checksum.exists():
            data = path.read_bytes()
            if digest(data) == checksum.read_text():
                return data
        # Separate session without account cookies; reject redirects to avoid credential/host confusion.
        try:
            self.gate.acquire()
            self.metric('requests')
            r = requests.get(url, timeout=(15,45), allow_redirects=False, stream=True)
            data = bytearray()
            for block in r.iter_content(65536):
                data.extend(block)
                if len(data) > 32*1024*1024:
                    r.close()
                    raise DownloadError('Image exceeds desktop safety limit')
            r._content = bytes(data)
            r._content_consumed = True
            r.close()
        except requests.RequestException:
            self.metric('network_failures')
            raise DownloadError('Image download failed; chapters remain cached') from None
        if r.status_code == 429:
            self.metric('http_failures')
            self.metric('rate_limits')
            self.stop.set()
            raise DownloadError('Image service rate limit reached; retry later with cached chapters')
        if r.status_code != 200 or not (r.content.startswith(b'\x89PNG\r\n\x1a\n') or r.content.startswith(b'\xff\xd8\xff')):
            raise DownloadError('Image response invalid; chapters remain cached')
        atomic(path, r.content)
        atomic(checksum, digest(r.content).encode())
        return r.content


def validate_epub(path):
    with zipfile.ZipFile(path) as z:
        if z.testzip() or z.namelist()[0] != 'mimetype' or z.read('mimetype') != b'application/epub+zip':
            raise DownloadError('EPUB ZIP validation failed')
        names = set(z.namelist())
        if len(names) != len(z.namelist()):
            raise DownloadError('EPUB duplicate ZIP entries')
        documents = {}
        for name in names:
            if name.startswith('/') or '..' in name.split('/'):
                raise DownloadError('EPUB unsafe resource path')
            if name.endswith(('.xhtml', '.opf', '.xml')):
                try:
                    documents[name] = ET.fromstring(z.read(name))
                except ET.ParseError:
                    raise DownloadError('EPUB XML validation failed: '+name) from None
        ids = {name: {e.get('id') for e in root.iter() if e.get('id')} for name, root in documents.items()}
        for name, root in documents.items():
            for element in root.iter():
                for attr in ('src', 'href'):
                    link = element.get(attr)
                    if not link or urlparse(link).scheme:
                        continue
                    parsed = urlparse(link)
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(parsed.path))) if parsed.path else name
                    if target not in names:
                        raise DownloadError('EPUB missing resource: '+target)
                    if parsed.fragment and unquote(parsed.fragment) not in ids.get(target, set()):
                        raise DownloadError('EPUB missing fragment: '+target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', type=Path, required=True, help='Mac simulator session.bin (never printed)')
    parser.add_argument('--book-id', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cache', type=Path, default=Path.home()/'Library/Caches/CrossMux/weread')
    parser.add_argument('--requests-per-second', type=float, default=1.0, help='Global request rate, >0 and <=2 (default: 1)')
    parser.add_argument('--workers', type=int, choices=range(1,5), default=2)
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', args.book_id):
        parser.error('invalid book ID')
    if not 0 < args.requests_per_second <= 2:
        parser.error('--requests-per-second must be greater than zero and at most 2')
    os.umask(0o077)
    try:
        Downloader(args, Codec(), load_session(args.session)).run()
    except KeyboardInterrupt:
        print('Interrupted; completed chapter cache is ready to resume.', file=sys.stderr)
        return 130
    except (DownloadError, OSError, ValueError, subprocess.CalledProcessError) as error:
        # Protocol/network exceptions never include response bodies, URLs with credentials, or cookies.
        print('Download failed: '+(str(error) if isinstance(error, DownloadError) else type(error).__name__), file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
