#include "WeReadDnsGate.h"

#if defined(ESP_PLATFORM) && !defined(CROSSPOINT_EMULATED) && !defined(SIMULATOR)
#include <lwip/opt.h>
#if defined(LWIP_DNS) && LWIP_DNS
#define WEREAD_DNS_GATE_LWIP 1
#endif
#endif

#if defined(WEREAD_DNS_GATE_LWIP)
#include <lwip/dns.h>
#include <lwip/ip_addr.h>
#include <lwip/tcpip.h>

#include <atomic>
#include <cstdint>

namespace {
// One lookup may be outstanding. The epoch lets a callback from an abandoned
// lookup be ignored without ever pointing at memory that can be freed.
std::atomic<uint32_t> lookupEpoch{0};
std::atomic<uint8_t> lookupState{2};  // 0 pending, 1 resolved, 2 failed

void dnsFound(const char*, const ip_addr_t* address, void* argument) {
  const uint32_t epoch = static_cast<uint32_t>(reinterpret_cast<uintptr_t>(argument));
  if (epoch != lookupEpoch.load(std::memory_order_acquire)) return;
  lookupState.store(address ? 1 : 2, std::memory_order_release);
}
}  // namespace

namespace WeReadDnsGate {

State begin(const char* host) {
  if (!host || !host[0]) return State::Unreachable;
  ip_addr_t address;
  const uint32_t epoch = lookupEpoch.fetch_add(1, std::memory_order_acq_rel) + 1;
  lookupState.store(0, std::memory_order_release);
  // dns_gethostbyname() enqueues a query and must run with the TCPIP core lock
  // held; calling it bare from the UI task trips udp_new_ip_type's
  // "Required to lock TCPIP core functionality" assert (seen in a device panic).
  // The callback only touches atomics, so a synchronous cache-hit callback is safe.
  err_t result;
  LOCK_TCPIP_CORE();
  result = dns_gethostbyname(host, &address, dnsFound, reinterpret_cast<void*>(static_cast<uintptr_t>(epoch)));
  UNLOCK_TCPIP_CORE();
  if (result == ERR_OK) {
    lookupState.store(1, std::memory_order_release);
    return State::Ready;
  }
  if (result == ERR_INPROGRESS) return State::Pending;
  lookupState.store(2, std::memory_order_release);
  return State::Unreachable;
}

State poll() {
  switch (lookupState.load(std::memory_order_acquire)) {
    case 0:
      return State::Pending;
    case 1:
      return State::Ready;
    default:
      return State::Unreachable;
  }
}

}  // namespace WeReadDnsGate

#else

namespace WeReadDnsGate {

// Host builds and targets without lwIP DNS never gate: the caller keeps its
// previous behaviour and no blocking call is added.
State begin(const char*) { return State::Ready; }
State poll() { return State::Ready; }

}  // namespace WeReadDnsGate

#endif
