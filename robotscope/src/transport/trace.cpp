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
                   const std::atomic<bool>& running) {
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
  identity["codec"] = codec;
  identity["channel"] = "trace";
  uint64_t seq = 0;
  while (running) {
    try {
      auto peer = dial(cfg.host, cfg.port);
      send_frame(peer.get(), {Kind::Hello, 0, identity.dump()});
      bool compressed = false;
      int64_t ping = 0;
      while (running) {
        auto now = mono_ms();
        if (now - ping >= 1000) {
          send_frame(peer.get(), {Kind::Ping, 0, {}});
          auto reply = recv_frame(peer.get(), 1000);
          compressed = *codec && reply.body == codec;
          if (reply.kind != Kind::Pong)
            throw std::runtime_error("trace heartbeat");
          ping = now;
        }
        pollfd p{input.get(), POLLIN, 0};
        if (poll(&p, 1, 100) <= 0) continue;
        // Maximum four 48 KiB datagrams per 20 ms. Backpressure stays in
        // the bounded kernel queue. Nonblocking producers count EAGAIN.
        for (int i = 0; i < 4; i++) {
          char data[49152];
          alignas(cmsghdr) char cred[CMSG_SPACE(sizeof(ucred))]{};
          iovec vec{data, sizeof(data)};
          msghdr m{};
          m.msg_iov = &vec;
          m.msg_iovlen = 1;
          m.msg_control = cred;
          m.msg_controllen = sizeof(cred);
          auto n = recvmsg(input.get(), &m, MSG_DONTWAIT);
          if (n < 0) break;
          auto* h = CMSG_FIRSTHDR(&m);
          if (!h || h->cmsg_level != SOL_SOCKET ||
              h->cmsg_type != SCM_CREDENTIALS ||
              (m.msg_flags & (MSG_TRUNC | MSG_CTRUNC)) ||
              reinterpret_cast<ucred*>(CMSG_DATA(h))->uid != getuid())
            continue;
          std::string body(data, n);
          if (compressed) compress_body(body);
          send_frame(peer.get(), {Kind::Trace, ++seq, std::move(body)}, 300);
        }
        std::this_thread::sleep_for(Millis(20));
      }
      send_frame(peer.get(), {Kind::Bye, 0, {}}, 300);
    } catch (const std::exception& e) {
      if (running) std::this_thread::sleep_for(Millis(500));
    }
  }
}
}  // namespace scope
