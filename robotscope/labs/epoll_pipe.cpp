/* Independent readiness/IPC exercise. Run with no robot processes. */
#include <sys/epoll.h>
#include <sys/wait.h>
#include <unistd.h>

#include <array>
#include <cerrno>
#include <cstring>
#include <iostream>

int main() {
  int pipefd[2];
  if (pipe(pipefd) < 0) {
    perror("pipe");
    return 1;
  }
  auto child = fork();
  if (child < 0) {
    perror("fork");
    return 1;
  }
  if (child == 0) {
    close(pipefd[0]);
    const char data[] = "sample\n";
    bool ok = write(pipefd[1], data, sizeof(data) - 1) == sizeof(data) - 1;
    close(pipefd[1]);
    _exit(ok ? 0 : 1);
  }
  close(pipefd[1]);
  int ep = epoll_create1(EPOLL_CLOEXEC);
  epoll_event event{};
  event.events = EPOLLIN;
  event.data.fd = pipefd[0];
  bool ok = ep >= 0 && epoll_ctl(ep, EPOLL_CTL_ADD, pipefd[0], &event) == 0;
  std::array<char, 32> data{};
  if (ok && epoll_wait(ep, &event, 1, 2000) > 0) {
    auto n = read(event.data.fd, data.data(), data.size());
    ok = n == 7 && std::memcmp(data.data(), "sample\n", 7) == 0;
    if (ok) std::cout.write(data.data(), n);
  } else
    ok = false;
  close(pipefd[0]);
  if (ep >= 0) close(ep);
  int status;
  while (waitpid(child, &status, 0) < 0)
    if (errno != EINTR) return 1;
  return ok && WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : 1;
}
