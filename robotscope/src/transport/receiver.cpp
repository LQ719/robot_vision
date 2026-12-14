#include <poll.h>
#include <arpa/inet.h>
#include <sys/socket.h>

#include <algorithm>
#include <condition_variable>
#include <future>
#include <iostream>
#include <thread>

#include "robotscope/compression.hpp"
#include "robotscope/wire.hpp"

using namespace scope;
namespace {
std::condition_variable activity;
std::mutex wake_mutex;
void peer(Socket sock, BoundedQueue<Json>& output, BoundedQueue<Json>& traces, int timeout) {
  std::string device, instance;
  bool trace = false;
  auto emit = [&](Json record) {
    record["device"] = device;
    record["instance"] = instance;
    record["received_ms"] = wall_ms();
    record["receiver_mono_ms"] = mono_ms();
    auto& queue = trace ? traces : output;
    record["receiver_dropped"] = queue.stats().second;
    {
      std::lock_guard<std::mutex> guard(wake_mutex);
      if (trace)
        queue.push(std::move(record));
      else
        queue.push_preserving(std::move(record), [](const Json& r) {
          if (r["kind"] != "sample") return false;
          const auto& d = r.at("data");
          return !(d.contains("agent") && d["agent"].contains("priority") &&
                   d["agent"]["priority"] == true);
        });
    }
    activity.notify_one();
  };
  try {
    auto hello = recv_frame(sock.get(), timeout);
    if (hello.kind != Kind::Hello) return;
    auto identity = Json::parse(hello.body);
    auto name = identity.at("device").get<std::string>();
    auto run = identity.at("instance").get<std::string>();
    if (name.empty() || name.size() > 100 || run.empty() || run.size() > 100) return;
    device = name;
    instance = run;
    bool compressed = *codec && identity.value("codec", "") == codec;
    trace = identity.value("channel", "") == "trace";
    if (!trace) emit({{"kind", "connected"}, {"metadata", identity.at("metadata")}});
    auto heartbeat_at = mono_ms();
    while (!interrupted) {
      auto remaining = timeout - (mono_ms() - heartbeat_at);
      if (remaining <= 0) throw std::runtime_error("heartbeat timeout");
      auto frame = recv_frame(sock.get(), static_cast<int>(remaining));
      if (frame.kind == Kind::Bye) {
        if (!trace) emit({{"kind", "stopped"}});
        return;
      }
      if (frame.kind == Kind::Ping) {
        heartbeat_at = mono_ms();
        send_frame(sock.get(), {Kind::Pong, frame.seq, compressed ? codec : ""});
        continue;
      }
      const auto wire_bytes = frame.body.size() + 20;
      if (compressed) expand_body(frame.body, trace ? 49152 : max_body);
      if (trace) {
        if (frame.kind != Kind::Trace || frame.body.size() > 49152)
          throw std::runtime_error("invalid trace");
        auto batch = Json::parse(frame.body, nullptr, false);
        if (batch.is_object())
          emit({{"kind", "trace"},
                {"seq", frame.seq},
                {"data", std::move(batch)},
                {"wire_bytes", wire_bytes}});
        continue;
      }
      if (frame.kind != Kind::Sample || frame.seq == 0 || frame.seq > INT64_MAX)
        throw std::runtime_error("invalid sample envelope");
      auto data = Json::parse(frame.body);
      if (!data.is_object() || !data.at("mono_ms").is_number_integer() ||
          !data.at("wall_ms").is_number_integer())
        throw std::runtime_error("invalid sample body");
      if (!data.contains("metadata")) data["metadata"] = identity.at("metadata");
      emit({{"kind", "sample"},
            {"seq", frame.seq},
            {"data", std::move(data)},
            {"wire_bytes", wire_bytes}});
    }
  } catch (const std::exception& e) {
    if (!trace && !device.empty() && !interrupted)
      emit({{"kind", "disconnected"}, {"reason", e.what()}});
  }
}
}  // namespace
int main(int argc, char** argv) {
  try {
    if (argc < 2 || argc > 5 || argc == 4)
      throw std::invalid_argument("robotscope-receiver PORT [timeout_ms [bind_ipv4 allow_ipv4]]");
    int port = std::stoi(argv[1]), timeout = argc >= 3 ? std::stoi(argv[2]) : 5000;
    if (port < 1 || port > 65535 || timeout < 200 || timeout > 60000)
      throw std::invalid_argument("invalid port or timeout");
    install_signals();
    std::string ip = argc == 5 ? argv[3] : "127.0.0.1";
    in_addr allowed{};
    if (argc == 5 &&
        (ip == "0.0.0.0" || inet_pton(AF_INET, argv[4], &allowed) != 1 || !allowed.s_addr))
      throw std::invalid_argument("explicit listener and allowed peer IPv4 required");
    auto listener = listen_local(port, ip);
    BoundedQueue<Json> output(64), traces(32);
    std::atomic<bool> accepting{true};
    std::cout << "{\"kind\":\"ready\"}" << std::endl;
    std::vector<std::future<void>> clients;
    std::thread writer([&] {
      while (accepting || output.stats().first || traces.stats().first) {
        std::unique_lock<std::mutex> lock(wake_mutex);
        activity.wait_for(lock, Millis(200), [&] {
          return !accepting || output.stats().first || traces.stats().first;
        });
        lock.unlock();
        auto record = output.pop(Millis(0));
        if (!record) record = traces.pop(Millis(0));

        if (record) {
          std::cout << record->dump(-1, ' ', false, Json::error_handler_t::replace) << '\n'
                    << std::flush;
          if (!std::cout) {
            accepting = false;
            return;
          }
        }
      }
    });
    pollfd p{listener.get(), POLLIN, 0};
    while (!interrupted && accepting) {
      clients.erase(std::remove_if(clients.begin(), clients.end(),
                                   [](auto& task) {
                                     return task.wait_for(Millis(0)) == std::future_status::ready;
                                   }),
                    clients.end());
      if (poll(&p, 1, 150) <= 0) continue;
      sockaddr_in remote{};
      socklen_t size = sizeof(remote);
      Socket sock(accept4(listener.get(), reinterpret_cast<sockaddr*>(&remote), &size,
                          SOCK_NONBLOCK | SOCK_CLOEXEC));
      if (sock.get() < 0 || clients.size() >= 16 ||
          (argc == 5 && remote.sin_addr.s_addr != allowed.s_addr))
        continue;
      clients.push_back(std::async(std::launch::async, peer, std::move(sock), std::ref(output),
                                   std::ref(traces), timeout));
    }
    interrupted.store(true, std::memory_order_relaxed);
    for (auto& t : clients) t.get();
    accepting = false;
    output.close();
    activity.notify_one();
    writer.join();
    return 0;
  } catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
