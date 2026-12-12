#pragma once

#include <cstdint>

// Host-only policy; no Operation storage or heap allocation is needed.
namespace WeReadSimulatorPacing {
constexpr uint32_t intervalMs(const char* value) {
  if (!value || !*value) return 0;
  constexpr uint32_t maxSeconds = 86400;
  uint32_t seconds = 0;
  for (; *value; ++value) {
    if (*value < '0' || *value > '9') return 0;
    const uint32_t digit = static_cast<uint32_t>(*value - '0');
    if (seconds > (maxSeconds - digit) / 10) return 0;
    seconds = seconds * 10 + digit;
  }
  return seconds * 1000;
}

constexpr bool waiting(const uint32_t now, const uint32_t deadline) { return static_cast<int32_t>(now - deadline) < 0; }
}  // namespace WeReadSimulatorPacing
