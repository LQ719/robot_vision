#include <iostream>
#include <thread>

#include "robotscope/compression.hpp"
#include "robotscope/wire.hpp"

namespace scope {
void transmit(const Config& cfg, const Json& identity, BoundedQueue<Frame>& outbox,
              const std::atomic<bool>& running, LinkStats& stats) {
  Json hello = identity;
  hello["codec"] = cfg.compression ? codec : "";
  const auto header = hello.dump();
  const auto prefix = std::string("{\"metadata\":") + identity.at("metadata").dump() + ",";
  int delay = 100;
  int64_t disconnected = 0;
  bool had_link = false;
  std::optional<Frame> pending;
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
        compressed = cfg.compression && *codec && echo.body == codec;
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
      while (running.load() || pending || outbox.stats().first) {
        if (mono_ms() - last_ping >= 1000) heartbeat();
        if (!pending)
          pending = outbox.pop(Millis(std::max<int64_t>(0, last_ping + 1000 - mono_ms())));
        if (!pending) continue;
        auto age = mono_ms() - pending->queued;
        if (!pending->urgent &&
            (age > cfg.max_age_ms || (stats.level >= 2 && outbox.stats().first))) {
          ++stats.expired;
          pending.reset();
          continue;
        }
        // Retain only urgent originals until a subsequent Pong confirms parsing.
        auto sample = pending->urgent ? *pending : std::move(*pending);
        if (!sample.urgent) pending.reset();
        if (compressed) {
          if (sample.body.size() >= size_t(cfg.compress_min)) compress_body(sample.body);
        } else if (sample.body.size() + prefix.size() - 1 <= max_body)
          sample.body.replace(0, 1, prefix);
        send_frame(peer.get(), sample);
        if (sample.urgent) heartbeat();
        ++stats.samples_sent;
        pending.reset();
        if (running && outbox.stats().first)
          wait_stop(std::min(500, cfg.retry_ms * (1 + stats.level.load())));
      }
      send_frame(peer.get(), {Kind::Bye, 0, {}});
    } catch (const std::exception& e) {
      if (!disconnected) {
        disconnected = mono_ms();
        if (running) std::cerr << "telemetry degraded: " << e.what() << '\n';
      }
      stats.connected = false;
      ++stats.send_errors;
      if (running) wait_stop(delay);
      delay = std::min(3000, delay * 2);
    }
  }
}
}  // namespace scope
