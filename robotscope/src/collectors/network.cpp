#include <arpa/inet.h>
#include <ifaddrs.h>
#include <netdb.h>

#include <fstream>
#include <memory>
#include <sstream>

#include "robotscope/collectors.hpp"

namespace scope {
Json NetworkCollector::sample(int64_t now, Json& events, bool socket_scan) {
  std::map<std::string, Json> ips;
  ifaddrs* raw = nullptr;
  bool have_ips = getifaddrs(&raw) == 0;
  std::unique_ptr<ifaddrs, decltype(&freeifaddrs)> addresses(raw, freeifaddrs);
  for (auto* i = raw; i; i = i->ifa_next) {
    if (!i->ifa_addr) continue;
    int af = i->ifa_addr->sa_family;
    if (af != AF_INET && af != AF_INET6) continue;
    char address[NI_MAXHOST];
    if (!getnameinfo(i->ifa_addr, af == AF_INET ? sizeof(sockaddr_in) : sizeof(sockaddr_in6),
                     address, sizeof(address), nullptr, 0, NI_NUMERICHOST))
      ips[i->ifa_name].push_back(address);
  }
  Json links = Json::array(), sockets;
  std::ifstream dev("/proc/net/dev");
  std::string line;
  std::map<std::string, Link> next;
  while (std::getline(dev, line)) {
    auto split = line.find(':');
    if (split == std::string::npos) continue;
    std::string name =
        line.substr(line.find_first_not_of(" \t"), split - line.find_first_not_of(" \t"));
    std::istringstream row(line.substr(split + 1));
    uint64_t v[16]{};
    for (auto& field : v) row >> field;
    if (!row) continue;
    auto state = read_text(fs::path("/sys/class/net") / name / "operstate", 256);
    Link link{v[0], v[8], v[2] + v[10], v[3] + v[11], state.value_or("unavailable")};
    std::error_code ec;
    const auto path = fs::canonical(fs::path("/sys/class/net") / name, ec);
    Json kind = nullptr;
    if (name == "lo")
      kind = "loopback";
    else if (!ec)
      kind = path.string().find("/devices/virtual/") != std::string::npos ? "virtual" : "physical";
    Json out = {{"name", name},
                {"kind", kind},
                {"ips", have_ips ? (ips.count(name) ? ips[name] : Json::array()) : Json(nullptr)},
                {"state", link.state},
                {"rx_bytes", v[0]},
                {"tx_bytes", v[8]},
                {"rx_packets", v[1]},
                {"tx_packets", v[9]},
                {"rx_errors", v[2]},
                {"tx_errors", v[10]},
                {"rx_drops", v[3]},
                {"tx_drops", v[11]},
                {"rx_Bps", nullptr},
                {"tx_Bps", nullptr}};
    auto old = previous_.find(name);
    if (old != previous_.end()) {
      double sec = (now - previous_ms_) / 1000.0;
      out["rx_Bps"] = counter_rate(link.rx, old->second.rx, sec);
      out["tx_Bps"] = counter_rate(link.tx, old->second.tx, sec);
      if ((link.state == "down" && old->second.state != "down") || link.errors > old->second.errors)
        events.push_back(event("interface_error", "WARN", name));
    }
    links.push_back(std::move(out));
    next[name] = link;
  }
  previous_.swap(next);
  previous_ms_ = now;
  if (socket_scan) {
    for (const char* protocol : {"tcp", "tcp6", "udp", "udp6"}) {
      std::ifstream table(fs::path("/proc/net") / protocol);
      if (!table) {
        sockets[protocol] = nullptr;
        continue;
      }
      std::getline(table, line);
      std::map<std::string, int> counts;
      int rows = 0;
      while (rows < 8192 && std::getline(table, line)) {
        std::string slot, local, remote, state;
        if (std::istringstream(line) >> slot >> local >> remote >> state) ++counts[state];
        ++rows;
      }
      sockets[protocol] = {{"states_hex", counts}, {"truncated", rows == 8192}};
    }
    sockets_ = std::move(sockets);
    sockets_at_ = now;
  }
  return {{"interfaces", std::move(links)},
          {"sockets", sockets_},
          {"sample_mono_ms", now},
          {"sockets_mono_ms", sockets_at_ ? Json(sockets_at_) : Json(nullptr)}};
}
}  // namespace scope
