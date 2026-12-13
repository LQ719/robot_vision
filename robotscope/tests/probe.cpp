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
  Publisher p;
  Span root(p, "control", "execution", 42);
  Span child(p, "control", "lock_wait", 42, root.event.id);
  std::cout << q.dropped << " dropped under intentional overflow\n";
}
