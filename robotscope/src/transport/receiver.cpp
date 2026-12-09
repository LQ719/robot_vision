#include <poll.h>
#include <sys/socket.h>

#include <algorithm>
#include <future>
#include <iostream>
#include <thread>

#include "robotscope/wire.hpp"

using namespace scope;
namespace {
void peer(Socket sock, BoundedQueue<Json>& output, int timeout) {
  std::string device, instance;
  auto emit = [&](Json record) {
    record["device"] = device;
    record["instance"] = instance;
    record["received_ms"] = wall_ms();
    record["receiver_mono_ms"] = mono_ms();
    record["receiver_dropped"] = output.stats().second;
    output.push(std::move(record));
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
    emit({{"kind", "connected"}, {"metadata", identity.at("metadata")}});
    auto heartbeat_at = mono_ms();
    while (!interrupted) {
      auto remaining = timeout - (mono_ms() - heartbeat_at);
      if (remaining <= 0) throw std::runtime_error("heartbeat timeout");
      auto frame = recv_frame(sock.get(), static_cast<int>(remaining));
      if (frame.kind == Kind::Bye) {
        emit({{"kind", "stopped"}});
        return;
      }
      if (frame.kind == Kind::Ping) {
        heartbeat_at = mono_ms();
        send_frame(sock.get(), {Kind::Pong, frame.seq, {}});
        continue;
      }
      if (frame.kind != Kind::Sample || frame.seq == 0 || frame.seq > INT64_MAX)
        throw std::runtime_error("invalid sample envelope");
      auto data = Json::parse(frame.body);
      if (!data.is_object() || !data.at("mono_ms").is_number_integer() ||
          !data.at("wall_ms").is_number_integer())
        throw std::runtime_error("invalid sample body");
      emit({{"kind", "sample"},
            {"seq", frame.seq},
            {"data", std::move(data)},
            {"wire_bytes", frame.body.size() + 20}});
    }
  } catch (const std::exception& e) {
    if (!device.empty() && !interrupted) emit({{"kind", "disconnected"}, {"reason", e.what()}});
  }
}
}  // namespace
int main(int argc, char** argv) {
  try {
    if (argc < 2 || argc > 3) throw std::invalid_argument("robotscope-receiver PORT [timeout_ms]");
    int port = std::stoi(argv[1]), timeout = argc == 3 ? std::stoi(argv[2]) : 5000;
    if (port < 1 || port > 65535 || timeout < 200 || timeout > 60000)
      throw std::invalid_argument("invalid port or timeout");
    install_signals();
    auto listener = listen_local(port);
    BoundedQueue<Json> output(64);
    std::atomic<bool> accepting{true};
    std::cout << "{\"kind\":\"ready\"}" << std::endl;
    std::vector<std::future<void>> clients;
    std::thread writer([&] {
      while (accepting || output.stats().first) {
        if (auto record = output.pop(Millis(150))) {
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
      Socket sock(accept4(listener.get(), nullptr, nullptr, SOCK_NONBLOCK | SOCK_CLOEXEC));
      if (sock.get() < 0 || clients.size() >= 16) continue;
      clients.push_back(
          std::async(std::launch::async, peer, std::move(sock), std::ref(output), timeout));
    }
    interrupted.store(true, std::memory_order_relaxed);
    for (auto& t : clients) t.get();
    accepting = false;
    output.close();
    writer.join();
    return 0;
  } catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
