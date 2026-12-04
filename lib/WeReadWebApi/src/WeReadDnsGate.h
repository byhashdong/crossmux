#pragma once

#include <cstdint>

// Bounded, non-blocking DNS admission for image hosts.
//
// The SDK's blocking hostByName() has no timeout knob on this target: a cold
// CDN name can freeze the caller for minutes (measured: one image request held
// the main loop for 150 s). Image fetching therefore asks lwIP for a
// non-blocking lookup first and only proceeds while the name is resolved.
// The gate keeps one request in flight; a newer begin() supersedes the previous
// callback so an abandoned request can never touch freed memory.
namespace WeReadDnsGate {

enum class State : uint8_t {
  Idle,
  Pending,
  Ready,
  Unreachable,
};

// Starts a lookup. Ready means the name is (now) in lwIP's cache, so the later
// connect() does not perform a blocking lookup. Pending must be polled.
State begin(const char* host);
State poll();

}  // namespace WeReadDnsGate
