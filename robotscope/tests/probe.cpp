#include <iostream>
#include <vector>

#include "robotscope/trace.hpp"
int main() {
  using namespace rs_trace;
  Buffer<32> q;
  std::vector<std::thread> threads;
  for (int i = 0; i < 4; i++)
    threads.emplace_back([&] {
      for (int j = 0; j < 10000; j++) q.push({"control", "execution", 1, 0, 1});
    });
  for (auto& t : threads) t.join();
  Event e[32];
  size_t left;
  auto n = q.drain(e, 32, left);
  if (!n || left || n + q.dropped != 40000) return 2;
  // Force many ring wraparounds while the single consumer is copying.
  Buffer<32> concurrent;
  constexpr size_t total = 50000;
  std::thread writer([&] {
    for (size_t j = 1; j <= total; ++j) {
      Event item{"ros", "callback", j, 0, static_cast<Ns>(j)};
      item.add("counter", static_cast<double>(j));
      while (!concurrent.push(item)) std::this_thread::yield();
    }
  });
  size_t expected = 1;
  bool intact = true;
  while (expected <= total) {
    n = concurrent.drain(e, 13, left);
    if (!n) std::this_thread::yield();
    for (size_t j = 0; j < n; ++j, ++expected)
      if (e[j].seq != expected || e[j].fields[0].value != expected)
        intact = false;
  }
  writer.join();
  if (!intact || expected != total + 1) return 3;
  Publisher p;
  Span root(p, "control", "execution", 42);
  Span child(p, "control", "lock_wait", 42, root.event.id);
  std::cout << q.dropped << " dropped under intentional overflow\n";
}
