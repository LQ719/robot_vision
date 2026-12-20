// A separate low-priority RSCP connection. Only same-uid datagrams reach it.
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <cstring>
#include <iostream>
#include <thread>

#include "robotscope/compression.hpp"
#include "robotscope/wire.hpp"

namespace scope {
void forward_trace(std::string name, const Config& cfg, Json identity,
                   const std::atomic<bool>& running, LinkStats& stats) {
  Socket input(socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0));
  sockaddr_un addr{};
  addr.sun_family = AF_UNIX;
  int yes = 1;
  if (name.empty() || name.size() >= sizeof(addr.sun_path)) return;
  memcpy(addr.sun_path + 1, name.data(), name.size());
  if (setsockopt(input.get(), SOL_SOCKET, SO_PASSCRED, &yes, sizeof(yes)) ||
      bind(input.get(), reinterpret_cast<sockaddr*>(&addr),
           offsetof(sockaddr_un, sun_path) + 1 + name.size())) {
    std::cerr << "Trace unavailable: " << strerror(errno) << '\n';
    return;
  }
  // Kernel enqueue time bounds stale AF_UNIX backlog after an outage. The
  // timestamp is never used for business durations (CLOCK_MONOTONIC spans).
  bool timestamps = !setsockopt(input.get(), SOL_SOCKET, SO_TIMESTAMPNS, &yes, sizeof(yes));
  stats.trace_bound = true;
  identity["codec"] = cfg.compression ? codec : "";
  identity["channel"] = "trace";
  auto hello = identity.dump();
  uint64_t seq = 0;
  std::vector<Frame> batch;
  batch.reserve(cfg.batch_frames + 1);
  std::optional<Frame> carry;
  int delay = 100;
  auto receive = [&]() -> std::optional<Frame> {
    char data[49152];
    alignas(cmsghdr) char cred[CMSG_SPACE(sizeof(ucred)) + CMSG_SPACE(sizeof(timespec))]{};
    iovec vec{data, sizeof(data)};
    msghdr m{};
    m.msg_iov = &vec;
    m.msg_iovlen = 1;
    m.msg_control = cred;
    m.msg_controllen = sizeof(cred);
    auto n = recvmsg(input.get(), &m, MSG_DONTWAIT);
    if (n < 0) return {};
    bool authorized = false;
    int64_t age = 0;
    for (auto* h = CMSG_FIRSTHDR(&m); h; h = CMSG_NXTHDR(&m, h)) {
      if (h->cmsg_level != SOL_SOCKET) continue;
      if (h->cmsg_type == SCM_CREDENTIALS)
        authorized = reinterpret_cast<const ucred*>(CMSG_DATA(h))->uid == getuid();
      if (timestamps && h->cmsg_type == SCM_TIMESTAMPNS) {
        auto* t = reinterpret_cast<const timespec*>(CMSG_DATA(h));
        age = std::max<int64_t>(0, wall_ms() - (t->tv_sec * 1000LL + t->tv_nsec / 1000000));
      }
    }
    if (!n || !authorized || (m.msg_flags & (MSG_TRUNC | MSG_CTRUNC)) || age > cfg.max_age_ms ||
        data[0] == 0) {
      ++stats.trace_discarded;
      return {};
    }
    std::string body(data, n);
    // Only inspect control batches for resource protection. Do not reconstruct
    // spans or compute distributions on the robot.
    if (cfg.adaptive && body.find("\"control\"") != std::string::npos) {
      auto packet = Json::parse(body, nullptr, false);
      if (packet.contains("spans"))
        for (const auto& span : packet["spans"]) {
          if (!span.contains("attributes") || !span.contains("pipeline") ||
              span["pipeline"] != "control")
            continue;
          const auto& a = span["attributes"];
          auto exceeds = [&](const char* key, int limit) {
            return limit && a.contains(key) && a[key].is_number() && a[key].get<double>() >= limit;
          };
          if (exceeds("period_ms", cfg.control_warn_ms) || exceeds("deadline_miss", 1) ||
              (a.contains("deadline_miss") && a["deadline_miss"] == true))
            stats.control_pressure = true;
        }
    }
    return Frame{Kind::Trace, ++seq, std::move(body), false, mono_ms() - age};
  };
  pollfd fds[] = {{input.get(), POLLIN, 0}, {stop_fd(), POLLIN, 0}};
  while (running) {
    bool encoded = false;
    try {
      auto peer = dial(cfg.host, cfg.port);
      send_frame(peer.get(), {Kind::Hello, 0, hello});
      int64_t ping = 0;
      bool compressed = false;
      auto pong = [&](uint64_t expected) {
        auto reply = recv_frame(peer.get(), 1000);
        if (reply.kind != Kind::Pong || reply.seq != expected)
          throw std::runtime_error("trace heartbeat");
        compressed = cfg.compression && *codec && reply.body == codec;
        ping = mono_ms();
      };
      send_frame(peer.get(), {Kind::Ping, 0, {}});
      pong(0);
      while (running || !batch.empty() || carry) {
        if (mono_ms() - ping >= 1000) {
          send_frame(peer.get(), {Kind::Ping, 0, {}});
          pong(0);
          delay = 100;
        }
        if (batch.empty()) {
          if (!carry && poll(fds, 2, std::max<int64_t>(0, ping + 1000 - mono_ms())) <= 0) continue;
          if (!carry) carry = receive();
          if (!carry) continue;
          batch.push_back(std::move(*carry));
          carry.reset();
          size_t bytes = 20 + batch.front().body.size();
          auto until = batch.front().queued + cfg.batch_ms;
          while (running && batch.size() < size_t(cfg.batch_frames) &&
                 bytes < size_t(cfg.batch_bytes)) {
            // batch_ms limits waiting for new packets, not draining queued
            // ones. After a slow ACK or a throttle pause, waiting one RTT per
            // queued datagram would keep the socket permanently backlogged.
            const auto ms = until - mono_ms();
            if (ms > 0 && poll(fds, 2, ms) <= 0) break;
            auto next = receive();
            if (!next) break;
            bytes += next->body.size() + 20;
            if (bytes > size_t(cfg.batch_bytes)) {
              carry = std::move(next);
              break;
            }
            batch.push_back(std::move(*next));
          }
        }
        if (mono_ms() - batch.front().queued > cfg.max_age_ms) {
          stats.trace_discarded += batch.size();
          batch.clear();
          continue;
        }
        if (compressed) {
          encoded = true;
          for (auto& frame : batch)
            if (frame.body.size() >= size_t(cfg.compress_min)) compress_body(frame.body);
        }
        // One ordered TCP write including an acknowledgement barrier. Existing
        // v1 receivers parse the same individual frames. Keep IDs on retry.
        auto last = batch.back().seq;
        batch.push_back({Kind::Ping, last, {}});
        send_frames(peer.get(), batch.data(), batch.size(), 500);
        pong(last);
        const auto first_queued = batch.front().queued;
        stats.trace_frames += batch.size() - 1;
        ++stats.trace_batches;
        batch.clear();
        encoded = false;
        const int level = stats.level.load();
        const int pace = std::min(250, cfg.retry_ms * (1 + level));
        if (delay > 100)
          wait_stop(pace);
        else if (level >= 2 && !carry)
          // Batching and the ACK already consume part of the throttle interval.
          wait_stop(pace - (mono_ms() - first_queued));
        delay = 100;
      }
      send_frame(peer.get(), {Kind::Bye, 0, {}}, 300);
    } catch (const std::exception&) {
      ++stats.trace_errors;
      if (!batch.empty()) {
        if (batch.back().kind == Kind::Ping) batch.pop_back();
        ++stats.trace_retries;
        if (encoded)
          for (auto& frame : batch) expand_body(frame.body, 49152);
      }
      if (running) wait_stop(delay);
      delay = std::min(3000, delay * 2);
    }
  }
  stats.trace_bound = false;
}
}  // namespace scope
