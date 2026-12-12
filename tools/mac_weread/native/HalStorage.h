#pragma once
#include <cstdint>
#include <cstdio>
#include <string>
#include <utility>
class HalFile {
  FILE* f = nullptr;

 public:
  HalFile() = default;
  ~HalFile() { close(); }
  HalFile(const HalFile&) = delete;
  HalFile(HalFile&& o) : f(std::exchange(o.f, nullptr)) {}
  HalFile& operator=(HalFile&& o) {
    close();
    f = std::exchange(o.f, nullptr);
    return *this;
  }
  explicit operator bool() const { return f; }
  bool open(const std::string& p, const char* m) {
    close();
    f = fopen(p.c_str(), m);
    return f;
  }
  void close() {
    if (f) fclose(f);
    f = nullptr;
  }
  void flush() {
    if (f) fflush(f);
  }
  int read(void* p, size_t n) { return f ? fread(p, 1, n, f) : -1; }
  size_t write(const uint8_t* p, size_t n) { return f ? fwrite(p, 1, n, f) : 0; }
  size_t write(uint8_t c) { return write(&c, 1); }
  bool seek64(uint64_t n) { return f && fseeko(f, n, SEEK_SET) == 0; }
  bool seek(uint64_t n) { return seek64(n); }
  uint64_t position() const { return f ? ftello(f) : 0; }
  uint64_t fileSize64() {
    if (!f) return 0;
    auto p = ftello(f);
    fseeko(f, 0, SEEK_END);
    auto n = ftello(f);
    fseeko(f, p, SEEK_SET);
    return n;
  }
  bool available() { return f && position() < fileSize64(); }
};
struct DesktopStorage {
  bool openFileForRead(const char*, const std::string& p, HalFile& f) { return f.open(p, "rb"); }
  bool openFileForWrite(const char*, const std::string& p, HalFile& f) { return f.open(p, "wb"); }
  bool exists(const char* p) {
    auto f = fopen(p, "rb");
    if (f) fclose(f);
    return f;
  }
  bool remove(const char* p) { return std::remove(p) == 0; }
};
inline DesktopStorage Storage;
