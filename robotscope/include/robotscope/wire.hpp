#pragma once
#include <atomic>

#include "common.hpp"
#include "queue.hpp"

namespace scope {
class Socket {
 public:
  explicit Socket(int fd = -1) : fd_(fd) {}
  ~Socket();
  Socket(const Socket&) = delete;
  Socket& operator=(const Socket&) = delete;
  Socket(Socket&& s) noexcept : fd_(s.fd_) { s.fd_ = -1; }
  int get() const { return fd_; }

 private:
  int fd_;
};
enum class Kind : uint16_t { Hello = 1, Sample, Ping, Pong, Bye, Trace };
struct Frame {
  Kind kind;
  uint64_t seq;
  std::string body;
  bool urgent = false;
  int64_t queued = 0;
};
constexpr size_t max_body = 512 * 1024;
Socket dial(const std::string& ipv4, int port);
Socket listen_local(int port, const std::string& bind_ip = "127.0.0.1");
void send_frames(int fd, const Frame* frames, size_t count, int timeout_ms);
void send_frame(int fd, const Frame& frame, int timeout_ms = 1500);
Frame recv_frame(int fd, int timeout_ms);
struct LinkStats {
  std::atomic<int64_t> rtt_ms{-1}, heartbeats{0}, reconnects{0}, recovery_ms{-1}, send_errors{0};
  std::atomic<bool> connected{false}, control_pressure{false};
  std::atomic<int> level{0};
  std::atomic<uint64_t> samples_sent{0}, expired{0}, trace_frames{0}, trace_batches{0},
      trace_discarded{0}, trace_retries{0}, trace_errors{0};
  std::atomic<bool> trace_bound{false};
};
void forward_trace(std::string, const Config&, Json, const std::atomic<bool>&, LinkStats&);
void transmit(const Config&, const Json& identity, BoundedQueue<Frame>& outbox,
              const std::atomic<bool>& running, LinkStats& stats);
}  // namespace scope
