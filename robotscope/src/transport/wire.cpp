#include "robotscope/wire.hpp"

#include <arpa/inet.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

#include <array>
#include <cerrno>
#include <cstring>
#include <system_error>

namespace scope {
Socket::~Socket() {
  if (fd_ >= 0) ::close(fd_);
}
static void system_failure(const char* name) {
  throw std::system_error(errno, std::generic_category(), name);
}
static Socket make_socket() {
  int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
  if (fd < 0) system_failure("socket");
  return Socket(fd);
}
static sockaddr_in address(const std::string& ipv4, int port) {
  sockaddr_in addr{};
  addr.sin_family = AF_INET;
  addr.sin_port = htons(static_cast<uint16_t>(port));
  if (!inet_pton(AF_INET, ipv4.c_str(), &addr.sin_addr))
    throw std::invalid_argument("expected numeric IPv4 address");
  return addr;
}
static void wait_io(int fd, short flags, int64_t deadline) {
  pollfd p{fd, flags, 0};
  for (;;) {
    auto left = deadline - mono_ms();
    if (left <= 0) throw std::runtime_error("heartbeat or I/O timeout");
    int ready = poll(&p, 1, static_cast<int>(std::min<int64_t>(left, 150)));
    if (ready > 0) return;  // recv/send/SO_ERROR reports EOF and socket errors.
    if (ready < 0 && errno != EINTR) system_failure("poll");
    if (interrupted) throw std::runtime_error("stopping");
  }
}
Socket dial(const std::string& ipv4, int port) {
  auto s = make_socket();
  auto addr = address(ipv4, port);
  if (connect(s.get(), reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
    if (errno != EINPROGRESS) system_failure("connect");
    wait_io(s.get(), POLLOUT, mono_ms() + 1200);
    int error = 0;
    socklen_t size = sizeof(error);
    if (getsockopt(s.get(), SOL_SOCKET, SO_ERROR, &error, &size) < 0) system_failure("getsockopt");
    if (error) throw std::system_error(error, std::generic_category(), "connect");
  }
  return s;
}
Socket listen_local(int port, const std::string& bind_ip) {
  auto s = make_socket();
  int yes = 1;
  setsockopt(s.get(), SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
  auto addr = address(bind_ip, port);
  if (bind(s.get(), reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) system_failure("bind");
  if (listen(s.get(), 16) < 0) system_failure("listen");
  return s;
}
static void transfer(int fd, char* data, size_t size, bool sending, int64_t deadline) {
  while (size) {
    wait_io(fd, sending ? POLLOUT : POLLIN, deadline);
    auto n = sending ? send(fd, data, size, MSG_NOSIGNAL) : recv(fd, data, size, 0);
    if (!n) throw std::runtime_error("peer closed");
    if (n < 0) {
      if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) continue;
      system_failure(sending ? "send" : "recv");
    }
    data += n;
    size -= static_cast<size_t>(n);
  }
}
constexpr uint32_t magic = 0x52534350;  // RSCP, then version/type, length and 64-bit sequence.
void send_frames(int fd, const Frame* frames, size_t count, int timeout_ms) {
  if (!count || count > 65) throw std::length_error("invalid batch");
  std::array<std::array<uint32_t, 5>, 65> headers;
  std::array<iovec, 130> parts;
  size_t n = 0;
  for (size_t i = 0; i < count; ++i) {
    const auto& f = frames[i];
    if (f.body.size() > max_body) throw std::length_error("frame too large");
    auto& h = headers[i];
    h = {htonl(magic), htonl((1u << 16) | static_cast<uint16_t>(f.kind)),
         htonl(static_cast<uint32_t>(f.body.size())), htonl(static_cast<uint32_t>(f.seq >> 32)),
         htonl(static_cast<uint32_t>(f.seq))};
    parts[n++] = {h.data(), sizeof(h)};
    if (!f.body.empty()) parts[n++] = {const_cast<char*>(f.body.data()), f.body.size()};
  }
  const auto until = mono_ms() + timeout_ms;
  size_t first = 0;
  while (first < n) {
    msghdr msg{};
    msg.msg_iov = parts.data() + first;
    msg.msg_iovlen = n - first;
    auto written = sendmsg(fd, &msg, MSG_NOSIGNAL | MSG_DONTWAIT);
    if (written < 0) {
      if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) system_failure("sendmsg");
      wait_io(fd, POLLOUT, until);
      continue;
    }
    if (!written) throw std::runtime_error("peer closed");
    size_t used = static_cast<size_t>(written);
    while (first < n && used >= parts[first].iov_len) used -= parts[first++].iov_len;
    if (used) {
      parts[first].iov_base = static_cast<char*>(parts[first].iov_base) + used;
      parts[first].iov_len -= used;
    }
  }
}
void send_frame(int fd, const Frame& f, int timeout_ms) { send_frames(fd, &f, 1, timeout_ms); }
Frame recv_frame(int fd, int timeout_ms) {
  std::array<uint32_t, 5> h{};
  auto until = mono_ms() + timeout_ms;
  transfer(fd, reinterpret_cast<char*>(h.data()), sizeof(h), false, until);
  for (auto& n : h) n = ntohl(n);
  uint32_t type = h[1] & 0xffff;
  if (h[0] != magic || (h[1] >> 16) != 1 || type < 1 || type > static_cast<uint32_t>(Kind::Trace) ||
      h[2] > max_body)
    throw std::runtime_error("invalid frame header");
  Frame f{static_cast<Kind>(type), (uint64_t(h[3]) << 32) | h[4], std::string(h[2], '\0')};
  transfer(fd, f.body.data(), f.body.size(), false, until);
  return f;
}
}  // namespace scope
