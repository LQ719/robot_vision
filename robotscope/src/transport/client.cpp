#include <iostream>
#include <thread>

#include "robotscope/compression.hpp"
#include "robotscope/wire.hpp"

namespace scope {
void transmit(const Config& cfg, const Json& identity,
              BoundedQueue<Frame>& outbox, const std::atomic<bool>& running,
              LinkStats& stats) {
  Json hello = identity;
  hello["codec"] = codec;
  const auto header = hello.dump();
  const auto prefix =
      std::string("{\"metadata\":") + identity.at("metadata").dump() + ",";
  int delay = 100;
  int64_t disconnected = 0;
  bool had_link = false;
  while (running.load()) {
    try {
      auto peer = dial(cfg.host, cfg.port);
      send_frame(peer.get(), {Kind::Hello, 0, header});
      bool compressed = false;
      int64_t last_ping = 0;
      auto heartbeat = [&] {
        auto sent = mono_ms();
        send_frame(peer.get(), {Kind::Ping, static_cast<uint64_t>(sent), {}});
        auto echo = recv_frame(peer.get(), 2500);
        if (echo.kind != Kind::Pong || echo.seq != static_cast<uint64_t>(sent))
          throw std::runtime_error("invalid heartbeat echo");
        compressed = *codec && echo.body == codec;
        stats.rtt_ms = mono_ms() - sent;
        ++stats.heartbeats;
        last_ping = sent;
      };
      heartbeat();
      if (had_link) {
        ++stats.reconnects;
        stats.recovery_ms = mono_ms() - disconnected;
      }
      had_link = true;
      disconnected = 0;
      stats.connected = true;
      delay = 100;
      while (running.load() || outbox.stats().first) {
        if (mono_ms() - last_ping >= 1000) heartbeat();
        if (auto sample = outbox.pop(Millis(150))) {
          if (compressed)
            compress_body(sample->body);
          else if (sample->body.size() + prefix.size() - 1 <= max_body)
            sample->body.replace(0, 1, prefix);
          send_frame(peer.get(), *sample);
        }
      }
      send_frame(peer.get(), {Kind::Bye, 0, {}});
    } catch (const std::exception& e) {
      if (!disconnected) {
        disconnected = mono_ms();
        if (running) std::cerr << "telemetry degraded: " << e.what() << '\n';
      }
      stats.connected = false;
      ++stats.send_errors;
      for (int ms = 0; ms < delay && running; ms += 50)
        std::this_thread::sleep_for(Millis(50));
      delay = std::min(3000, delay * 2);
    }
  }
}
}  // namespace scope
