"""Exercise bounded image-host admission and interrupted-cache resume in production code.

The gate/skip methods are extracted from WeReadClient.cpp and compiled against
in-memory store/DNS stubs, so the tests pin the state machine that keeps the UI
responsive without linking the whole firmware. The transfer deadline test
compiles the production WeReadHttpClient against the SecureClient fixture.
"""

from pathlib import Path
import unittest

from test_reading_ui_regressions import method
from test_weread_connection import ARDUINO, SECURE, run

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "lib/WeReadWebApi/src"

LOG_HEADER = "#pragma once\n#define LOG_DBG(...) ((void)0)\n#define LOG_INF(...) ((void)0)\n#define LOG_ERR(...) ((void)0)\n"
WIFI_HEADER = (
    "#pragma once\nusing wifi_mode_t=int; constexpr int WIFI_MODE_STA=1, WL_CONNECTED=3;\n"
    "inline struct { int getMode() { return 1; } int status() { return 3; } } WiFi;\n"
)


def extraction_preamble():
    return r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <set>
#include <string>
#include <vector>

inline unsigned long ticks = 5000;
inline unsigned long millis() { return ticks; }
struct HalFile {
  bool open = true;
  bool isOpen() const { return open; }
};
#define LOG_INF(...) ((void)0)
'''


class WeReadCacheProgressTest(unittest.TestCase):
    def test_unresolved_image_host_is_skipped_after_a_bounded_wait(self):
        source = (API / "WeReadClient.cpp").read_text()
        program = extraction_preamble() + r'''
constexpr unsigned long kImageHostResolveBudgetMs = 3000;
namespace WeReadStore {
enum class ImageWorkState : uint8_t { Pending, Complete, Skipped };
struct ImageRecord { char href[16] = {}; char url[512] = {}; };
struct ImageWorkRecord { ImageRecord image; ImageWorkState state = ImageWorkState::Pending; };
inline std::vector<ImageWorkRecord> records;
bool updateOk = true;
bool readImageWorkRecord(HalFile&, uint32_t index, ImageWorkRecord& out) {
  if (index >= records.size()) return false;
  out = records[index];
  return true;
}
bool updateImageWorkRecord(HalFile&, uint32_t, uint32_t index, const ImageWorkRecord& in) {
  if (!updateOk) return false;
  records[index] = in;
  return true;
}
}
bool validImageWorkRecord(const WeReadStore::ImageWorkRecord&) { return true; }
namespace WeReadHttpClient {
bool extractHttpsHost(const char* url, char* host, size_t size) {
  const std::string value(url ? url : "");
  const auto scheme = value.find("://");
  if (scheme == std::string::npos) return false;
  const auto begin = scheme + 3;
  const auto end = value.find('/', begin);
  if (end == std::string::npos || end == begin || end - begin >= size) return false;
  std::memcpy(host, value.substr(begin, end - begin).c_str(), end - begin);
  host[end - begin] = '\0';
  return true;
}
}
namespace WeReadDnsGate {
enum class State : uint8_t { Idle, Pending, Ready, Unreachable };
inline State beginResult = State::Pending, pollResult = State::Pending;
inline int begins = 0, polls = 0;
State begin(const char*) { ++begins; return beginResult; }
State poll() { ++polls; return pollResult; }
}
struct Operation {
  enum class Event : uint8_t { None, Failed };
  enum class Error : uint8_t { SdCard };
  enum class HostGate : uint8_t { Idle, Resolving, Ready, Failed };
  HalFile indexFile_;
  uint32_t workCount_ = 0, workCursor_ = 0, workSkipped_ = 0, progressCompleted_ = 0;
  char imageHost_[128] = {};
  HostGate imageHostGate_ = HostGate::Idle;
  unsigned long imageHostGateStartedAt_ = 0;
  Event fail(Error) { return Event::Failed; }
  Event stepImageHostGate();
  bool skipImageWork(const char* host);
};
''' + method(source, "Operation::Event Operation::stepImageHostGate") + "\n" + method(
            source, "bool Operation::skipImageWork"
        ) + r'''
void resetRecords() {
  WeReadStore::records.assign(3, {});
  std::strcpy(WeReadStore::records[0].image.url, "https://img1.example/a.jpg");
  std::strcpy(WeReadStore::records[1].image.url, "https://img2.example/b.jpg");
  std::strcpy(WeReadStore::records[2].image.url, "https://img1.example/c.jpg");
  WeReadDnsGate::begins = WeReadDnsGate::polls = 0;
}

int main() {
  // Resolved host: one non-blocking begin, then the request may proceed.
  resetRecords();
  Operation ready;

  ready.workCount_ = WeReadStore::records.size();
  std::strcpy(ready.imageHost_, "img1.example");
  WeReadDnsGate::beginResult = WeReadDnsGate::State::Ready;
  ticks = 5000;
  assert(ready.stepImageHostGate() == Operation::Event::None);
  assert(ready.imageHostGate_ == Operation::HostGate::Ready && WeReadDnsGate::begins == 1);
  assert(ready.imageHost_[0] && ready.workSkipped_ == 0 && ready.progressCompleted_ == 0);

  // Pending lookup: the step returns immediately, then gives up after 3 s and
  // marks only that host's pending images skipped (the job continues).
  resetRecords();
  Operation pending;

  pending.workCount_ = WeReadStore::records.size();
  std::strcpy(pending.imageHost_, "img1.example");
  WeReadDnsGate::beginResult = WeReadDnsGate::State::Pending;
  WeReadDnsGate::pollResult = WeReadDnsGate::State::Pending;
  ticks = 5000;
  assert(pending.stepImageHostGate() == Operation::Event::None);
  assert(pending.imageHostGate_ == Operation::HostGate::Resolving && ticks == 5000);
  ticks += 2999;
  assert(pending.stepImageHostGate() == Operation::Event::None);
  assert(pending.imageHostGate_ == Operation::HostGate::Resolving);
  assert(pending.workSkipped_ == 0 && pending.progressCompleted_ == 0);
  ticks += 2;
  assert(pending.stepImageHostGate() == Operation::Event::None);
  assert(pending.imageHost_[0] == '\0' && pending.imageHostGate_ == Operation::HostGate::Idle);
  assert(pending.workSkipped_ == 2 && pending.progressCompleted_ == 2);
  assert(pending.workCursor_ == 0);
  assert(WeReadStore::records[0].state == WeReadStore::ImageWorkState::Skipped);
  assert(WeReadStore::records[2].state == WeReadStore::ImageWorkState::Skipped);
  assert(WeReadStore::records[1].state == WeReadStore::ImageWorkState::Pending);

  // Unreachable name: skipped on the first step, no wait at all.
  resetRecords();
  Operation unreachable;

  unreachable.workCount_ = WeReadStore::records.size();
  std::strcpy(unreachable.imageHost_, "img1.example");
  WeReadDnsGate::beginResult = WeReadDnsGate::State::Unreachable;
  ticks = 5000;
  assert(unreachable.stepImageHostGate() == Operation::Event::None);
  assert(unreachable.imageHost_[0] == '\0' && unreachable.workSkipped_ == 2 && ticks == 5000);

  // A storage failure while recording the skip surfaces instead of silently
  // dropping images the packaged book would still expect.
  resetRecords();
  Operation failed;

  failed.workCount_ = WeReadStore::records.size();
  std::strcpy(failed.imageHost_, "img1.example");
  WeReadDnsGate::beginResult = WeReadDnsGate::State::Ready;
  WeReadStore::updateOk = false;
  WeReadDnsGate::beginResult = WeReadDnsGate::State::Unreachable;
  assert(failed.stepImageHostGate() == Operation::Event::Failed);
}
'''
        run(program)

    def test_truncated_chapter_and_notes_are_not_reused(self):
        source = (API / "WeReadClient.cpp").read_text()
        program = r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <map>
#include <string>
std::map<std::string, std::string> files;
struct HalFile {
  std::string data;
  size_t offset = 0;
  uint64_t fileSize64() const { return data.size(); }
  bool seek64(uint64_t at) { offset = at; return at <= data.size(); }
  int read(void* out, size_t size) {
    if (offset + size > data.size()) return -1;
    memcpy(out, data.data() + offset, size);
    return static_cast<int>(size);
  }
};
struct {
  bool openFileForRead(const char*, const std::string& path, HalFile& file) {
    if (!files.count(path)) return false;
    file.data = files[path];
    return true;
  }
} Storage;
''' + method(source, "bool completeChapterXhtml") + r'''
int main() {
  assert(!completeChapterXhtml("missing", false));
  files["empty"] = "";
  assert(!completeChapterXhtml("empty", false));
  assert(completeChapterXhtml("empty", true));
  files["chapter"] = "<html><body>entry</body></html>";
  assert(completeChapterXhtml("chapter", false));
  files["chapter"].pop_back();
  assert(!completeChapterXhtml("chapter", false));
  assert(!completeChapterXhtml("chapter", true));
  files["partial"] = "<html><body>";
  assert(!completeChapterXhtml("partial", false));
}
'''
        run(program)

    def test_resume_starts_at_the_first_missing_chapter(self):
        source = (API / "WeReadClient.cpp").read_text()
        program = extraction_preamble() + r'''
namespace WeReadStore {
inline std::set<std::string> files;
bool fileExists(const std::string& path) { return files.count(path) != 0; }
std::string chapterPath(const std::string& dir, uint32_t index) {
  return dir + "/chapter" + std::to_string(index) + ".bin";
}
std::string notesPath(const std::string& dir, uint32_t index) {
  return dir + "/notes" + std::to_string(index) + ".bin";
}
std::string imageIndexPath(const std::string& dir, uint32_t index) {
  return dir + "/images" + std::to_string(index) + ".bin";
}
bool openImageIndex(const std::string& path, HalFile&, uint32_t& count) {
  count = 0;
  return fileExists(path);
}
}
struct StorageType {
  bool exists(const char* path) const { return WeReadStore::fileExists(path); }
} Storage;
bool completeChapterXhtml(const std::string& path, bool) {
  return WeReadStore::fileExists(path);
}
struct Operation {
  std::string bookDir_ = "/book";
  bool chapterCached(uint32_t index) const;
  uint32_t firstPendingChapter(uint32_t first, uint32_t last) const;
};
''' + method(source, "bool Operation::chapterCached") + "\n" + method(
            source, "uint32_t Operation::firstPendingChapter"
        ) + r'''
void cacheChapter(uint32_t index) {
  WeReadStore::files.insert(WeReadStore::chapterPath("/book", index));
  WeReadStore::files.insert(WeReadStore::notesPath("/book", index));
  WeReadStore::files.insert(WeReadStore::imageIndexPath("/book", index));
}
void clearCache() { WeReadStore::files.clear(); }

int main() {
  Operation op;
  // Interrupted after chapter 2: resume at 3, not 0.
  clearCache();
  for (uint32_t index = 0; index < 3; ++index) cacheChapter(index);
  assert(op.firstPendingChapter(0, 5) == 3);
  assert(op.chapterCached(0) && op.chapterCached(2) && !op.chapterCached(3));

  // A hole in the middle is the resume point; later cached chapters still reuse.
  clearCache();
  for (uint32_t index : {0u, 1u, 3u, 4u}) cacheChapter(index);
  assert(op.firstPendingChapter(0, 5) == 2);
  assert(op.chapterCached(3));

  // Nothing cached: start at 0.
  clearCache();
  assert(op.firstPendingChapter(0, 5) == 0);

  // Every chapter cached: the chapter pass is done and images begin.
  clearCache();
  for (uint32_t index = 0; index <= 5; ++index) cacheChapter(index);
  assert(op.firstPendingChapter(0, 5) == 6);

  // A chapter without notes or an image index is not reusable.
  clearCache();
  cacheChapter(0);
  WeReadStore::files.erase(WeReadStore::notesPath("/book", 1));
  WeReadStore::files.insert(WeReadStore::chapterPath("/book", 1));
  WeReadStore::files.insert(WeReadStore::imageIndexPath("/book", 1));
  assert(op.firstPendingChapter(0, 5) == 1);
  assert(op.firstPendingChapter(1, 5) == 1);
}
'''
        run(program)

    def test_image_deadline_bounds_the_whole_transfer(self):
        program = r'''
#include <cassert>
#include <string>
#include "Arduino.h"
#include "WeReadHttpClient.h"
int main() {
  using namespace WeReadHttpClient;
  uint8_t buffer[256];
  RequestOptions options;
  options.readBuffer = buffer;
  options.readBufferSize = sizeof(buffer);
  options.timeoutMs = 60000;  // idle timeout alone would keep the task for a minute
  options.deadlineMs = millis() + 50;
  const auto sink = [](const uint8_t*, size_t) { return true; };
  int status = -1;

  // Content-Length promises 10 bytes, the peer stops after 2: the absolute
  // deadline must end the request instead of the 60 s idle timeout.
  fixture::response = "HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\n{}";
  fixture::position = 0;
  const unsigned long started = millis();
  const auto result = request("https://img.example/x.jpg", options, sink, {}, status);
  assert(result == Result::NetworkError);
  assert(millis() - started <= 50);

  // An already-spent budget fails before any transfer starts.
  RequestOptions expired = options;
  expired.deadlineMs = millis() - 1;
  fixture::response = "HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}";
  fixture::position = 0;
  assert(request("https://img.example/x.jpg", expired, sink, {}, status) == Result::NetworkError);

  // Without a deadline the idle timeout still allows a complete response.
  fixture::response = "HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}";
  fixture::position = 0;
  RequestOptions normal = options;
  normal.timeoutMs = 1000;
  normal.deadlineMs = 0;
  assert(request("https://img.example/x.jpg", normal, sink, {}, status) == Result::Ok);
  assert(status == 200);
}
'''
        run(
            program,
            headers={
                "Arduino.h": ARDUINO,
                "SecureClient.h": SECURE,
                "Logging.h": LOG_HEADER,
                "WiFi.h": WIFI_HEADER,
            },
            sources=[API / "WeReadHttpClient.cpp"],
            defines=["FREEINK_NET_WOLFSSL=1", 'CROSSPOINT_VERSION="test"'],
        )


if __name__ == "__main__":
    unittest.main()
