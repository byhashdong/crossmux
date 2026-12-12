"""Compile production decode and relevant step cases against deterministic I/O.

Unrelated step cases are omitted explicitly; the production deadline guard,
LoadChapter and AdvanceChapter cases are retained verbatim. No network is used.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_reading_ui_regressions import method

API = Path(__file__).resolve().parents[2] / "lib/WeReadWebApi/src"


def run(program, sources=()):
    with tempfile.TemporaryDirectory(prefix="weread-transitions-") as directory:
        cpp = Path(directory) / "check.cpp"
        binary = Path(directory) / "check"
        cpp.write_text(program)
        subprocess.run([
            "c++", "-std=c++20", "-Wall", "-Wextra", "-Werror", "-fno-exceptions", "-DSIMULATOR",
            "-I" + str(API),
            "-I" + str(API.parents[2] / "freeink-sdk/libs/network/JsonSax/include"),
            str(cpp), *map(str, sources), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)


class SimulatorTransitionsTest(unittest.TestCase):
    def test_retried_success_pause_cancel_and_cached_prefix(self):
        source = (API / "WeReadClient.cpp").read_text()
        step = method(source, "Operation::Event Operation::step(")
        prefix = step[:step.index("  switch (phase_)")]
        load = step[step.index("    case Phase::LoadChapter:"):step.index("    case Phase::SyncClock:")]
        advance = step[step.index("    case Phase::AdvanceChapter:"):step.index("    case Phase::PrepareImages:")]
        program = r'''
#include <cassert>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <string>
#include "WeReadSimulatorPacing.h"
#define LOG_INF(...) ((void)0)
#define LOG_DBG(...) ((void)0)
inline unsigned long ticks = 5000;
unsigned long millis() { return ticks; }
void delay(unsigned long n) { ticks += n; }
constexpr unsigned long kNetworkRetryBaseMs = 100, kClockSyncTimeoutMs = 1000;
constexpr unsigned kMaxRequestAttempts = 3;
struct HalFile { bool isOpen() { return true; } void close() {} };
struct { bool exists(const char*) { return false; } void remove(const char*) {} } Storage;
namespace WeReadHttpClient { using AbortCallback = bool (*)(void*); bool networkReady() { return true; } }
struct Chapter { int paid = 0, chapterUid = 1; std::string title; };
namespace WeReadStore {
using WorkCallback = void (*)(void*);
bool readTocRecord(HalFile&, unsigned, Chapter&) { return true; }
std::string chapterPath(const std::string&, unsigned) { return "chapter"; }
std::string imageIndexPath(const std::string&, unsigned) { return "index"; }
std::string notesPath(const std::string&, unsigned) { return "notes"; }
}
namespace TimeUtils { bool isClockValid() { return true; } }
struct { bool requestSync() { return true; } } halClock;
bool makeReaderReferer(const char*, int, std::string&) { return true; }
bool reuseChapterFile(bool, bool cached) { return cached; }
bool combineAndDecode(const std::string*, size_t, const std::string&, std::string&, uint8_t*, size_t) { return true; }
bool readPrefix(const std::string&, uint8_t*, size_t) { return false; }
bool containsAllowedXhtmlTag(const std::string&, uint8_t*, size_t, bool&) { return true; }
bool shouldRetryPaidPreview(bool, bool, bool) { return false; }
namespace WeReadXhtmlCodec {
bool sanitizeOk = true;
bool sanitizeChapter(const std::string&, const std::string&, const std::string&, const std::string&, unsigned,
 const std::string&, bool, uint8_t*, size_t, char*, size_t, bool (*)(void*), void*) { return sanitizeOk; }
}
struct Operation {
 enum class Event { None, Failed, Cancelled, ChapterComplete };
 enum class Error { Integrity, SdCard, Cancelled, Protocol, Network, Clock, Unavailable };
 enum class Phase { FetchReader, FetchPrimary, AdvanceChapter, LoadChapter, PrepareImages, SyncClock, VerifyProgress, Cancelled, Failed };
 enum class ProgressStage { Preparing };
 Phase phase_ = Phase::FetchReader;
 ProgressStage progressStage_ = ProgressStage::Preparing;
 bool cancelRequested_ = false;
 WeReadHttpClient::AbortCallback shouldCancel_ = nullptr;
 void* cancelContext_ = nullptr;
 uint8_t requestAttempt_ = 0, chapterResponseAttempts_ = 0;
 unsigned long nextActionAt_ = 0, chapterDecodeMs_ = 0, chapterSanitizeMs_ = 0;
 unsigned chapterIndex_ = 0, lastChapterIndex_ = 5, firstChapterIndex_ = 0, progressCompleted_ = 0, progressTotal_ = 0;
 unsigned cachedUntil = 0;
 std::string bookDir_ = "book", outputPath_ = "out", referer_;
 struct { const char* bookId = "id"; } book_;
 Chapter chapter_;
 uint8_t ioBuffer_[64] = {};
 char url_[64] = {}, psvts_[8] = {};
 HalFile indexFile_;
 struct { void reset() {} } bookSession_;
 bool active() { return phase_ != Phase::Cancelled && phase_ != Phase::Failed; }
 bool chapterCached(unsigned index) { return index < cachedUntil; }
 void guardBookSession(const char*) {}
 void logMemory(const char*) {}
 Event fail(Error) { phase_ = Phase::Failed; return Event::Failed; }
 Event cancelNow() { phase_ = Phase::Cancelled; return Event::Cancelled; }
 Event finishWholeBook(const std::string&) { return Event::None; }
 static Event chapterResponseRetryEvent(uint8_t attempts) { return attempts < kMaxRequestAttempts ? Event::None : Event::Failed; }
 static Phase chapterResponseRetryPhase() { return Phase::FetchReader; }
 static bool checkCancellation(void*);
 Event retryChapterResponse();
 Event decodeChapter(bool, WeReadStore::WorkCallback, void*);
 Event step(WeReadStore::WorkCallback = nullptr, void* = nullptr, WeReadHttpClient::AbortCallback = nullptr, void* = nullptr);
};
'''
        for signature in ("bool Operation::checkCancellation", "Operation::Event Operation::retryChapterResponse", "Operation::Event Operation::decodeChapter"):
            program += method(source, signature) + "\n"
        program += prefix + "  (void)callback; (void)callbackContext;\n  switch (phase_) {\n" + load + advance + "    default: return Event::None;\n  }\n}\n"
        program += r'''
bool cancel(void* count) { ++*static_cast<int*>(count); return true; }
int main() {
 setenv("CROSSMUX_WEREAD_CHAPTER_INTERVAL_SECONDS", "120", 1);
 Operation op;
 assert(op.retryChapterResponse() == Operation::Event::None);
 assert(op.chapterResponseAttempts_ == 1);
 ticks = op.nextActionAt_;
 assert(op.decodeChapter(true, nullptr, nullptr) == Operation::Event::None);
 assert(op.chapterResponseAttempts_ == 0);
 const auto persistedAt = ticks;
 assert(op.nextActionAt_ == persistedAt + 120000);
 assert(op.step() == Operation::Event::ChapterComplete);
 assert(ticks == persistedAt);
 assert(op.step() == Operation::Event::None);
 assert(op.phase_ == Operation::Phase::LoadChapter && ticks == persistedAt);
 int calls = 0;
 assert(op.step(nullptr, nullptr, cancel, &calls) == Operation::Event::Cancelled);
 assert(calls == 1 && ticks == persistedAt);
 assert(op.shouldCancel_ == nullptr && op.cancelContext_ == nullptr);
 // A cached prefix advances without spending any of the new chapter deadline.
 Operation cached;
 cached.phase_ = Operation::Phase::LoadChapter;
 cached.cachedUntil = 3;
 cached.nextActionAt_ = ticks + 120000;
 for (unsigned i = 0; i < 3; ++i) {
   assert(cached.step() == Operation::Event::None);
   assert(cached.phase_ == Operation::Phase::AdvanceChapter);
   assert(cached.step() == Operation::Event::ChapterComplete);
 }
 assert(cached.chapterIndex_ == 3 && ticks == persistedAt);
 assert(cached.step() == Operation::Event::None);
 assert(cached.phase_ == Operation::Phase::LoadChapter);
 ticks += 120000;
 assert(cached.step() == Operation::Event::None);
 assert(cached.phase_ == Operation::Phase::FetchReader);
 assert(cached.nextActionAt_ == 0);
 // Failed persistence must not schedule pacing or clear retry state.
 Operation failed;
 failed.chapterResponseAttempts_ = 1;
 WeReadXhtmlCodec::sanitizeOk = false;
 assert(failed.decodeChapter(true, nullptr, nullptr) == Operation::Event::Failed);
 assert(failed.chapterResponseAttempts_ == 1 && failed.nextActionAt_ == 0);
}
'''
        run(program)

    def test_error_json_shard_stops_before_e3_and_image_429_never_retries(self):
        source = (API / "WeReadClient.cpp").read_text()
        step = method(source, "Operation::Event Operation::step(")
        epub = step[step.index("    case Phase::FetchEpub1:"):step.index("    case Phase::DecodeText:")]
        program = r'''
#include <cassert>
#include <cstring>
#include <string>
#include <vector>
#include "WeReadProtocol.h"
#define LOG_INF(...) ((void)0)
unsigned long millis() { return 5000; }
enum class Error { Ok, Clock, SdCard, Integrity, Protocol, Cancelled };
std::string payload = R"({"errCode":-10102})";
std::vector<std::string> endpoints;
int httpRequests = 0;
struct HalFile { bool isOpen() { return false; } };
struct { bool exists(const char*) { return true; } void remove(const char*) {} } Storage;
struct FileSink {
 enum class Failure { None, Cancelled, SdCard, TooLarge };
 const std::string* path = nullptr;
 uint64_t size = 0, maxSize = 0;
 bool* cancelRequested = nullptr;
 Failure failure = Failure::None;
 uint8_t prefix[8] = {};
 size_t prefixSize = 0;
 HalFile file;
};
bool resetFile(void*) { return true; }
bool writeFile(void*, const uint8_t*, size_t) { return true; }
bool finishFile(void*) { return true; }
struct ResponseSink { template<class... Args> ResponseSink(Args...) {} };
namespace WeReadStore {
enum class ImageWorkState { Pending, Complete, Skipped };
struct ImageRecord { char href[32] = "image.jpg", url[64] = "https://image.example/i.jpg"; };
bool atomicReplace(const std::string&, const std::string&) { return true; }
}
namespace WeReadHttpClient {
enum class Result { Ok, Failed, Cancelled };
struct Header { const char* key; const char* value; };
struct RequestOptions {
 Header* headers = nullptr;
 size_t headerCount = 0, readBufferSize = 0;
 unsigned long timeoutMs = 0, deadlineMs = 0;
 uint8_t* readBuffer = nullptr;
 bool (*shouldAbort)(void*) = nullptr;
 void* abortContext = nullptr;
};
template<class Session, class OnData, class OnHeader>
Result request(Session&, const char*, const RequestOptions&, OnData, OnHeader, int& status) {
 ++httpRequests; status = 429; return Result::Ok;
}
bool extractHttpsHost(const char*, char*, size_t) { return true; }
}
constexpr int kMaxImageBytes = 10000, kRequestTimeoutMs = 500, kImageRequestBudgetMs = 1000;
constexpr const char* kUserAgent = "test";
constexpr const char* kDefaultReferer = "test";
bool validImageFile(const std::string&, WeReadProtocol::ImageType) { return false; }
WeReadProtocol::ImageType imageTypeFromHref(const char*) { return WeReadProtocol::ImageType::Jpeg; }
bool isWereadUrl(const char*) { return false; }
bool equalsIgnoreCase(const char* a, const char* b) { return strcmp(a, b) == 0; }
bool imageAttemptPending(uint8_t attempts) { return attempts <= 1; }
bool imageRedirectAllowed(uint8_t redirects) { return redirects < 3; }
bool resolveRedirectUrl(const char*, const char*, char*, size_t) { return false; }
const char* coverSourceName(WeReadProtocol::ImageType) { return "cover.jpg"; }
bool makeContentBody(const char*, int, const char*, char*, size_t, size_t&) { return true; }
bool acceptChapterStatus(int) { return true; }
bool smallFileIsEmptyObject(const std::string&) { return payload == "{}"; }
bool probePrimaryResponse(const std::string&, WeReadProtocol::PrimaryResponseProbe& probe, uint8_t*, size_t,
 uint64_t& bytes) { bytes = payload.size(); return probe.reset() && probe.feed(reinterpret_cast<const uint8_t*>(payload.data()), payload.size()); }
template<class... Args>
Error requestOnce(const char*, const char* endpoint, Args&&...) {
 endpoints.push_back(endpoint); return Error::Ok;
}
struct Operation {
 enum class Event { None, Failed, Cancelled };
 enum class Phase { FetchEpub1, FetchEpub3, DecodeEpub, Failed };
 Phase phase_ = Phase::FetchEpub1;
 Error error_ = Error::Ok;
 std::string bookDir_ = "book", referer_;
 struct { const char* bookId = "id"; } book_;
 struct { int chapterUid = 1; } chapter_;
 struct { bool cookieHeader(char*, size_t) { return true; } } session_;
 struct { void reset() {} } bookSession_;
 char psvts_[8] = {}, cookie_[32] = {}, url_[128] = {}, imageHost_[128] = {};
 uint8_t ioBuffer_[256] = {};
 int responseStatus_ = 200;
 uint8_t requestAttempt_ = 0;
 unsigned long chapterTransferMs_ = 0;
 uint64_t shardBytes_ = 0, imageBytes_ = 0;
 unsigned workCached_ = 0, progressCompleted_ = 0, imageFilesCreated_ = 0, workSkipped_ = 0,
 imageRedirects_ = 0, workCompleted_ = 0;
 bool cancelRequested_ = false;
 static bool checkCancellation(void*) { return false; }
 Event fail(Error error) { error_ = error; phase_ = Phase::Failed; return Event::Failed; }
 Event handleRequestError(Error error, Phase) { return fail(error); }
 void requestSucceeded() {}
 void guardBookSession(const char*) {}
 Event reauthenticateChapter() { return Event::None; }
 Event retryChapterResponse() { assert(false); return Event::None; }
 bool validateShard(const std::string&) { return true; }
 Error fetchShardOnce(const char*, const std::string&);
 Error requestImage(WeReadStore::ImageRecord&, WeReadStore::ImageWorkState&, uint8_t&, uint8_t&, bool,
 WeReadProtocol::ImageType* = nullptr);
 Event step();
};
'''
        program += method(source, "Error Operation::fetchShardOnce") + "\n"
        program += method(source, "Error Operation::requestImage") + "\n"
        program += "Operation::Event Operation::step() { switch (phase_) {\n" + epub + "default: return Event::None;\n} }\n"
        program += r'''
int main() {
 Operation shard;
 assert(shard.step() == Operation::Event::Failed);
 assert(shard.error_ == Error::Integrity);
 assert(endpoints.size() == 1 && endpoints[0] == "/web/book/chapter/e_1");
 assert(shard.step() == Operation::Event::None);
 assert(endpoints.size() == 1); // e_3 was never fetched.
 // Content still advances to the next shard.
 payload = "content";
 Operation content;
 assert(content.step() == Operation::Event::None);
 assert(content.phase_ == Operation::Phase::FetchEpub3);
 assert(endpoints.size() == 2);
 Operation image;
 WeReadStore::ImageRecord record;
 auto state = WeReadStore::ImageWorkState::Pending;
 uint8_t attempts = 0, redirects = 0;
 const auto error = image.requestImage(record, state, attempts, redirects, true);
 assert(error == Error::Protocol);
 assert(httpRequests == 1 && attempts == 0 && redirects == 0);
 assert(state == WeReadStore::ImageWorkState::Pending && image.workSkipped_ == 0);
 assert(image.handleRequestError(error, image.phase_) == Operation::Event::Failed);
 assert(image.step() == Operation::Event::None && httpRequests == 1);
}
'''
        run(program, sources=(API / "WeReadProtocol.cpp", API.parents[2] / "freeink-sdk/libs/network/JsonSax/src/StreamingJsonParser.cpp"))


if __name__ == "__main__":
    unittest.main()
