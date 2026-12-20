#include <iostream>
#include <vector>

#include "robotscope/trace.hpp"
int main() {
  using namespace rs_trace;
  std::vector<std::thread> threads;
  // Four ROS callbacks can finish together. A busy peer is not a full queue.
  constexpr size_t writers = 4, per_writer = 256;
  Buffer<writers * per_writer> burst;
  std::atomic<size_t> ready{0};
  for (size_t i = 0; i < writers; ++i)
    threads.emplace_back([&, i] {
      ++ready;
      while (ready.load() < writers) std::this_thread::yield();
      for (size_t j = 0; j < per_writer; ++j)
        burst.push({"control", "callback", i * per_writer + j, 0, 1});
    });
  for (auto& t : threads) t.join();
  threads.clear();
  Event e[32];
  size_t left;
  if (burst.dropped) {
    std::cerr << burst.dropped << " dropped despite sufficient capacity\n";
    return 4;
  }
  std::array<size_t, writers> next{};
  for (size_t read = 0; read < writers * per_writer;) {
    const auto count = burst.drain(e, 17, left);
    if (!count || read + count + left != writers * per_writer) return 5;
    for (size_t j = 0; j < count; ++j) {
      auto i = e[j].seq / per_writer;
      if (i >= writers || e[j].seq % per_writer != next[i]++) return 6;
    }
    read += count;
  }
  Buffer<32> q;
  for (int i = 0; i < 4; i++)
    threads.emplace_back([&] {
      for (int j = 0; j < 10000; j++) q.push({"control", "execution", 1, 0, 1});
    });
  for (auto& t : threads) t.join();
  auto n = q.drain(e, 32, left);
  if (n != 32 || left || n + q.dropped != 40000) return 2;
  // Force many ring wraparounds while the single consumer is copying.
  Buffer<32> concurrent;
  constexpr size_t total = 12500;
  threads.clear();
  next.fill(0);
  for (size_t i = 0; i < writers; ++i)
    threads.emplace_back([&, i] {
      for (size_t j = 0; j < total; ++j) {
        Event item{"ros", "callback", i * total + j, 0, static_cast<Ns>(j)};
        item.add("counter", static_cast<double>(item.seq));
        while (!concurrent.push(item)) std::this_thread::yield();
      }
    });
  bool intact = true;
  for (size_t read = 0; read < writers * total; read += n) {
    n = concurrent.drain(e, 13, left);
    if (!n) std::this_thread::yield();
    for (size_t j = 0; j < n; ++j) {
      auto i = e[j].seq / total;
      if (i >= writers || e[j].seq % total != next[i]++ || e[j].fields[0].value != e[j].seq)
        intact = false;
    }
  }
  for (auto& t : threads) t.join();
  if (!intact || left) return 3;
  Publisher p;
  Span root(p, "control", "execution", 42);
  Span child(p, "control", "lock_wait", 42, root.event.id);
  std::cout << q.dropped << " dropped under intentional overflow\n";
}
