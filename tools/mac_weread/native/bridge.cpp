#include <cstring>
#include <new>
#include <vector>

#include "WeReadProtocol.h"
#include "WeReadStore.h"
#include "WeReadXhtmlCodec.h"
namespace WeReadStore {
bool atomicReplace(const std::string& from, const std::string& to) {
  return std::rename(from.c_str(), to.c_str()) == 0;
}
bool IndexWriter::begin(const std::string& p, uint32_t magic, uint16_t size) {
  finalPath_ = p;
  tempPath_ = p + ".part";
  magic_ = magic;
  recordSize_ = size;
  count_ = 0;
  active_ = file_.open(tempPath_, "wb");
  return active_;
}
bool IndexWriter::append(const void* r) {
  if (!active_ || file_.write((const uint8_t*)r, recordSize_) != recordSize_) return false;
  ++count_;
  return true;
}
bool IndexWriter::finish() {
  file_.close();
  active_ = false;
  return atomicReplace(tempPath_, finalPath_);
}
void IndexWriter::abort() {
  file_.close();
  std::remove(tempPath_.c_str());
  active_ = false;
}
}  // namespace WeReadStore
static bool collect(void* p, const uint8_t* d, size_t n) {
  auto& v = *(std::vector<uint8_t>*)p;
  v.insert(v.end(), d, d + n);
  return true;
}
extern "C" {
bool wr_encode(const char* s, WeReadProtocol::Md5Function md5, char* out, size_t n) {
  return WeReadProtocol::encodeId(s, md5, out, n);
}
bool wr_sign(const char* s, char* out, size_t n) { return WeReadProtocol::signQuery(s, out, n); }
size_t wr_swaps(size_t n, const uint8_t* tail, size_t count, uint32_t* out) {
  return WeReadProtocol::swapPositions(n, tail, count, out);
}
long wr_decode(const uint8_t* data, size_t n, uint8_t* out, size_t cap) {
  if (n > 64 * 1024 * 1024) return -1;
  try {
    std::vector<uint8_t> v;
    v.reserve(n);
    WeReadProtocol::Base64UrlDecoder d(collect, &v);
    if (!d.feed(data, n) || !d.finish() || v.size() > cap) return -1;
    memcpy(out, v.data(), v.size());
    return v.size();
  } catch (const std::bad_alloc&) {
    return -1;
  }
}
bool wr_has_xhtml(const uint8_t* data, size_t n) {
  WeReadProtocol::XhtmlTagProbe p;
  p.reset();
  return p.feed(data, n) && p.complete();
}
bool wr_sanitize(const char* input, const char* output, const char* images, const char* notes, unsigned index,
                 const char* title, bool plain) {
  try {
    uint8_t buffer[4096];
    char tag[8192];
    return WeReadXhtmlCodec::sanitizeChapter(input, output, images, notes, index, title, plain, buffer, sizeof(buffer),
                                             tag, sizeof(tag));
  } catch (const std::bad_alloc&) {
    return false;
  }
}
}
