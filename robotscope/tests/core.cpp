#include "robotscope/compression.hpp"
#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>

#include <fstream>
#include <iostream>
#include <thread>

#include "robotscope/collectors.hpp"
#include "robotscope/wire.hpp"

using namespace scope;
#define CHECK(test)                               \
  do {                                            \
    if (!(test)) throw std::runtime_error(#test); \
  } while (false)
namespace {
std::string fixture(int pid, unsigned start, unsigned user) {
  std::vector<std::string> fields(39, "0");
  fields[0] = "S";
  fields[1] = "7";
  fields[7] = "5";
  fields[9] = "2";
  fields[11] = std::to_string(user);
  fields[15] = "20";
  fields[17] = "1";
  fields[19] = std::to_string(start);
  fields[20] = "8192";
  fields[21] = "2";
  std::string text = std::to_string(pid) + " (a ) worker)";
  for (const auto& f : fields) text += " " + f;
  return text;
}
void processes() {
  char temp[] = "/tmp/robotscope-proc-XXXXXX";
  CHECK(mkdtemp(temp));
  struct Temp {
    fs::path p;
    ~Temp() { fs::remove_all(p); }
  } root{temp};
  auto dir = root.p / "44";
  fs::create_directories(dir / "task/77");
  fs::create_directories(dir / "fd");
  Config cfg;
  cfg.self = false;
  cfg.pids = {44};
  cfg.fd_warn = 1;
  fs::create_symlink("pipe:[73]", dir / "fd/4");
  auto write = [&](int start, int cpu) {
    std::ofstream(dir / "stat") << fixture(44, start, cpu);
    std::ofstream(dir / "task/77/stat") << fixture(77, start, cpu);
  };
  write(100, 50);
  ProcessCollector collector(cfg, root.p);
  Json e = Json::array();
  auto first = collector.sample(1000, e).at(0);
  CHECK(first["cpu_pct"] == nullptr && first["start_ticks"] == 100);
  CHECK(first["name"] == "a ) worker" && first["minor_faults"] == 5 && first["major_faults"] == 2);
  CHECK(first["fd"]["types"]["pipe"] == 1 && first["tasks"].size() == 1);
  CHECK(first["io"]["read_bytes"] == nullptr);
  CHECK(first["scheduler"].empty() && first["sched_wait_enabled"] == false);
  fs::create_directories(root.p / "sys/kernel");
  std::ofstream(root.p / "sys/kernel/sched_schedstats") << "1\n";
  std::ofstream(dir / "schedstat") << "145 25 10\n";
  std::ofstream(dir / "task/77/schedstat") << "71 13 4\n";
  std::ofstream(dir / "task/77/status") << "Cpus_allowed_list:\t0-3\n";
  write(100, 50 + sysconf(_SC_CLK_TCK));
  auto second = collector.sample(2000, e).at(0);
  CHECK(second["cpu_pct"] == 100 && second["tasks"][0]["cpu_pct"] == 100);
  CHECK(second["scheduler"]["wait_ns"] == 25 && second["scheduler"]["runtime_ns"] == 145);
  CHECK(second["tasks"][0]["context"]["affinity"] == "0-3");
  CHECK(second["tasks"][0]["scheduler"]["wait_ns"] == 13);
  std::ofstream(root.p / "sys/kernel/sched_schedstats") << "0\n";
  auto zombie = fixture(44, 100, 55);
  zombie.replace(zombie.rfind(") S") + 2, 1, "Z");
  std::ofstream(dir / "stat") << zombie;
  e.clear();
  collector.sample(2500, e);
  CHECK(e.size() == 1 && e[0]["type"] == "process_exited");
  write(500, 2);
  e.clear();
  auto third = collector.sample(3000, e).at(0);
  CHECK(!third["scheduler"].contains("wait_ns"));
  CHECK(third["cpu_pct"] == nullptr && e[0]["type"] == "process_disappeared");
  fs::remove_all(dir);
  e.clear();
  CHECK(collector.sample(4000, e).empty() && e[0]["type"] == "process_disappeared");
  CHECK(!parse_stat("42 (broken) S"));
}
void queue_test() {
  BoundedQueue<int> q(2);
  q.push(1);
  q.push(2);
  q.push(3);
  CHECK(q.stats().second == 1 && q.pop(Millis(0)) == 2 && q.pop(Millis(0)) == 3);
  std::thread producer([&] {
    for (int i = 0; i < 1000; i++) q.push(i);
    q.close();
  });
  int last = -1;
  while (auto item = q.pop(Millis(1000))) {
    CHECK(*item > last);
    last = *item;
  }
  producer.join();
  CHECK(last == 999 && q.stats().first == 0);
}
void protocol() {
  int fd[2];
  CHECK(socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, fd) == 0);
  Socket a(fd[0]), b(fd[1]);
  send_frame(a.get(), {Kind::Sample, 1ULL << 35, "{}"});
  auto f = recv_frame(b.get(), 500);
  CHECK(f.seq == (1ULL << 35) && f.kind == Kind::Sample && f.body == "{}");
  uint32_t bad[] = {htonl(0x52534350), htonl(0x10002), htonl(max_body + 1), 0, 0};
  CHECK(write(a.get(), bad, sizeof(bad)) == sizeof(bad));
  bool failed = false;
  try {
    recv_frame(b.get(), 500);
  } catch (const std::exception&) {
    failed = true;
  }
  CHECK(failed);
}
}  // namespace
int main() {
  std::string raw(24000,'x'), data=raw;
  scope::compress_body(data);
  if (*scope::codec) {
    CHECK(data.size()<raw.size());
    auto corrupt=data;
    bool rejected=false;
    try { scope::expand_body(corrupt,16); } catch (const std::runtime_error&) {rejected=true;}
    CHECK(rejected);
  }
  scope::expand_body(data,raw.size());
  CHECK(data==raw);
  try {
    CHECK(std::abs(cpu_percent(200, 120, 100, 50).get<double>() - 30) < 1e-8);
    CHECK(cpu_percent(1, 0, 2, 0) == nullptr && counter_rate(2, 5, 1) == nullptr);
    processes();
    queue_test();
    protocol();
    return 0;
  } catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
