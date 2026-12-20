#pragma once
// Stage names are string literals. Producers try once and never wait for a
// consumer.
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/un.h>
#include <unistd.h>

#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <nlohmann/json.hpp>
#include <thread>

namespace rs_trace {
using Ns = int64_t;
inline Ns now() {
  return std::chrono::duration_cast<std::chrono::nanoseconds>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}
struct Field {
  const char* key = nullptr;
  double value = 0;
};
struct Event {
  const char* pipeline;
  const char* stage;
  uint64_t seq;
  Ns start, end;
  uint64_t parent = 0, id = 0, tid = 0;
  std::array<Field, 20> fields{};
  const char* status = "ok";
  void add(const char* key, double value) noexcept {
    for (auto& f : fields)
      if (!f.key && std::isfinite(value)) {
        f = {key, value};
        return;
      }
  }
};
template <size_t N>
class Buffer {
  static_assert(N > 0);
  struct Slot {
    Event event{};
    std::atomic<bool> ready{false};
  };
  std::array<Slot, N> items{};
  // Claim capacity before taking a ticket so overflow cannot leave a hole.
  // Producers never wait for a preempted callback to finish copying its event.
  std::atomic<size_t> occupied{0}, reserved{0};
  size_t head = 0;  // Single consumer only.

 public:
  std::atomic<uint64_t> dropped{0};
  bool push(const Event& e) noexcept {
    if (occupied.fetch_add(1, std::memory_order_acquire) >= N) {
      occupied.fetch_sub(1, std::memory_order_relaxed);
      ++dropped;
      return false;
    }
    // Capacity and ticket order can differ. Chain the acquires so this slot's
    // previous drain happens before reuse even if another writer got its credit.
    auto& slot = items[reserved.fetch_add(1, std::memory_order_acq_rel) % N];
    slot.event = e;
    slot.ready.store(true, std::memory_order_release);
    return true;
  }
  size_t drain(Event* out, size_t n, size_t& left) {
    const auto pending = reserved.load(std::memory_order_relaxed) - head;
    size_t count = 0;
    while (count < n && count < pending) {
      auto& slot = items[(head + count) % N];
      // Preserve FIFO when callbacks finish out of order. Try again next poll.
      if (!slot.ready.load(std::memory_order_acquire)) break;
      out[count++] = slot.event;
      slot.ready.store(false, std::memory_order_relaxed);
    }
    head += count;
    if (count) occupied.fetch_sub(count, std::memory_order_release);
    left = pending - count;
    return count;
  }
};
class Publisher {
  using Json = nlohmann::json;
  Buffer<2048> buffer;
  std::atomic<bool> stopping{false};
  std::atomic<uint64_t> serial{1};
  std::thread worker;
  sockaddr_un addr{};
  socklen_t len = 0;
  std::string process;
  void send_loop() {
    // Linux niceness is per thread. Do not change the calling controller.
    const int priority = nice(3);
    (void)priority;
    int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    Event events[48];
    while (true) {
      if (!stopping) std::this_thread::sleep_for(std::chrono::milliseconds(50));
      size_t left = 0, n = buffer.drain(events, 48, left);
      if (!n) {
        if (stopping) break;
        continue;
      }
      try {
        Json spans = Json::array();
        for (size_t i = 0; i < n; i++) {
          const auto& e = events[i];
          Json attrs = Json::object();
          for (auto& f : e.fields)
            if (f.key) attrs[f.key] = f.value;
          auto prefix = process + "-";
          spans.push_back({{"trace_id", prefix + std::to_string(e.seq)},
                           {"span_id", prefix + std::to_string(e.id)},
                           {"parent_span_id",
                            e.parent ? Json(prefix + std::to_string(e.parent))
                                     : Json(nullptr)},
                           {"sequence", e.seq},
                           {"thread_id", e.tid},
                           {"pipeline", e.pipeline},
                           {"stage", e.stage},
                           {"clock_domain", "monotonic"},
                           {"start_ns", e.start},
                           {"end_ns", e.end},
                           {"duration_ns", e.end - e.start},
                           {"status", e.status},
                           {"attributes", std::move(attrs)}});
        }
        Json batch = {{"schema_version", 1},
                      {"process_instance_id", process},
                      {"dropped", buffer.dropped.load()},
                      {"depth", left},
                      {"capacity", 2048},
                      {"spans", std::move(spans)}};
        auto bytes = batch.dump();
        if (bytes.size() > 49152 ||
            sendto(fd, bytes.data(), bytes.size(), MSG_DONTWAIT,
                   reinterpret_cast<sockaddr*>(&addr), len) < 0)
          buffer.dropped += n;
      } catch (const std::exception&) {
        buffer.dropped += n;
      }
    }
    if (fd >= 0) close(fd);
  }

 public:
  Publisher() noexcept {
    auto name = std::getenv("ROBOTSCOPE_TRACE");
    if (!name || !*name || strlen(name) >= sizeof(addr.sun_path)) return;
    uint64_t nonce[2]{};
    if (getrandom(nonce, sizeof(nonce), GRND_NONBLOCK) != sizeof(nonce)) return;
    try {
      process = std::to_string(nonce[0]) + "-" + std::to_string(nonce[1]);
      addr.sun_family = AF_UNIX;
      memcpy(addr.sun_path + 1, name, strlen(name));
      len = offsetof(sockaddr_un, sun_path) + 1 + strlen(name);
      worker = std::thread(&Publisher::send_loop, this);
    } catch (const std::exception&) {
      len = 0;
    }
  }
  ~Publisher() {
    stopping = true;
    if (worker.joinable()) worker.join();
  }
  bool enabled() const noexcept { return len != 0; }
  uint64_t next() noexcept {
    return serial.fetch_add(1, std::memory_order_relaxed);
  }
  void record(Event e) noexcept {
    if (!enabled()) return;
    static thread_local uint64_t tid = syscall(SYS_gettid);
    e.tid = tid;
    if (!e.id) e.id = next();
    buffer.push(e);
  }
};
struct Span {
  Publisher& out;
  Event event;
  Span(Publisher& p, const char* pipe, const char* stage, uint64_t seq,
       uint64_t parent = 0) noexcept
      : out(p),
        event{pipe, stage, seq, p.enabled() ? now() : 0, 0, parent, p.next()} {}
  Span(const Span&) = delete;
  ~Span() {
    if (out.enabled()) {
      event.end = now();
      out.record(event);
    }
  }
};
}  // namespace rs_trace
