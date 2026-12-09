# 07　就绪通知与截止时间

非阻塞连接返回 EINPROGRESS 后等待 POLLOUT，再读 SO_ERROR 判定连接结果。poll 的可写事件不保证整帧都能写入。wire.cpp 的 wait_io 以同一单调截止时间约束整帧，在短轮询间隔检查停止信号；遇到 EINTR、EAGAIN 重试。[网络等待与收发](../../../robotscope/src/transport/wire.cpp)

实际部署上限为 16 路连接。监听线程 poll 一个监听 socket，每个客户端任务等待自己的 FD；无需维护一个全局 epoll 状态机。独立学习程序把管道读端用 EPOLL_CTL_ADD 登记到内核，再调用 epoll_wait。EPOLLIN 或挂断后仍可能有缓冲数据可读。[独立 epoll 实验](../../../robotscope/labs/epoll_pipe.cpp)

```bash
c++ -std=c++17 robotscope/labs/epoll_pipe.cpp -o /tmp/robotscope-ready
strace -f -e trace=epoll_create1,epoll_ctl,epoll_wait,read,write /tmp/robotscope-ready
```

关注父进程 wait 返回后读取的字节数。若扩展为边沿触发，通常需要持续读到 EAGAIN，再回到等待。面试练习是解释慢读连接如何占用发送缓冲区，以及一次 poll 返回后其他线程先消费事件的可能性。下一章检查有界队列在这段等待中如何保护采集线程。
