# Mac WeRead downloader

A standalone CLI using the existing authorized web protocol. Login once in the
Mac simulator, stop the simulator, then pass its `session.bin`. Credentials are
read locally and never logged or sent to image hosts. This tool cannot grant
access to unavailable chapters.

```sh
python3 -m venv tools/mac_weread/.venv
tools/mac_weread/.venv/bin/pip install -r tools/mac_weread/requirements.txt
tools/mac_weread/.venv/bin/python tools/mac_weread/download.py \
  --session /path/to/simulator/fs_/.crosspoint/weread/session.bin \
  --book-id 3300029509 --output /path/to/songci.epub
```

Requires Python 3.10+, Xcode command line tools and the checked-out SDK sources.
The first run compiles the production `WeReadProtocol.cpp` and
`WeReadXhtmlCodec.cpp` into a local desktop dynamic library. Firmware is unchanged.
The simulator login uses its documented fixed device key; physical-device session
files use a different key and are deliberately unsupported.

Default concurrency is two chapters, configurable with `--workers 1` through `4`.
Each worker owns a persistent requests session. All workers share a request-start
budget of 1 request/second, including retries and renewal. Configure it with
`--requests-per-second` (>0, at most 2); increasing workers overlaps local work
and network latency without multiplying that budget. Requests have connect/read timeouts,
response size limits and bounded retry/backoff; authentication/access rejection
stops further scheduling. HTTP 429 and the observed HTTP 200 `-10102` / `Hit api rate limit.` response
share a cooldown across workers: 60, 120, then 240 seconds before retries,
respecting a longer Retry-After up to 240 seconds. Four failed attempts stop the
run. Other `-10102` messages remain ordinary service errors. Cancellation wakes
workers waiting for pacing or cooldown; already in-flight requests may finish. Interrupted runs retain completed raw chapters; rerun
the same command to resume. In-flight requests may take their timeout to exit.

Cache defaults to `~/Library/Caches/CrossMux/weread/<account hash>/<book ID>`.
`--cache` selects another root. Account/book cache locks reject simultaneous writers.
Files are mode 0600 and newly created directories 0700. Atomic manifests record
chapter UID, metadata fingerprint and SHA-256 of decoded originals. UID cache
survives ordering changes; legacy fingerprints migrate against saved metadata before
refreshing the table, with raw SHA-256 still required for reuse; changed chapter metadata or damaged raw bytes refetch
that chapter. Sanitized XHTML, notes and image lists regenerate from the retained
raw chapters on each run. Native desktop image index files contain **only** 576-byte
records, without firmware index headers, and must not be copied into firmware cache.
Large chapter buffers are desktop-only and bounded at 32 MiB; their heap allocation
allows parallel download without loading the entire book. The native decoder reserves
its bounded output vector once before collecting bytes and reports allocation failure
without letting a C++ exception cross the Python bridge. Paid XHTML responses use the
production XHTML tag probe; paid denial/preview text is rejected before caching.

Session-cookie rotations are shared between workers in memory, with one canonical
cookie per name; older in-flight responses cannot undo a newer rotation. A changed
account ID stops the run before accepting that response. Only the explicit `-2012`
expiry response attempts ordinary session renewal. Other service errors retain their
sanitized code/message and stop; the exact `-10102` rate-limit response above uses the shared cooldown and never
triggers session renewal. Rotated credentials are not
written back to the simulator session file. If the original session no longer works
after restarting, sign in again in the simulator and rerun with the same cache.

EPUB packaging preserves the production sanitizer's footnotes and images, checks
ZIP integrity, parses every XML document, and checks internal file and fragment references before
atomically replacing the output. Unknown image hosts fail packaging while retaining
all original chapter data. Image requests have no account cookies. `last-run.json`
in the cache records chapter/reuse counts, workers, elapsed time and output path on
success, plus actual request, retry, rate-limit, network-failure, HTTP-failure and
service-failure counters. Failed runs also record metrics, including failures during
metadata loading or packaging. Image-host HTTP 429 stops packaging immediately
while preserving chapter and image caches. Existing EPUB output
is replaced only after complete validation.

```sh
tools/mac_weread/.venv/bin/python -m unittest discover -s tools/mac_weread -v
```

Verify a downloaded book by rerunning the command (all unchanged chapters should
report as reused), opening the EPUB in the simulator, and checking body text,
contents, notes and illustrations before copying it to a device's books directory.
