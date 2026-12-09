# 06　沿着一个样本读懂 TCP 协议

Agent 主动 connect，Receiver 在回环地址 bind、listen，由 accept4 创建非阻塞、close-on-exec 的连接。远端可用 SSH 隧道到达 Receiver。连接先交换设备标识和实例元数据，之后协商的 v1 帧如下。[协议接口](../../../robotscope/include/robotscope/wire.hpp) · [编码与收发](../../../robotscope/src/transport/wire.cpp)

| 偏移 | 宽度 | 内容 |
|---:|---:|---|
| 0 | 4 | 魔数 RSCP |
| 4 | 2 + 2 | 版本 1 与类型，HELLO / SAMPLE / PING / PONG / BYE |
| 8 | 4 | UTF-8 JSON 或空负载的字节长度，上限 512 KiB |
| 12 | 8 | 样本序号或心跳 token，高低 32 位均为网络序 |

TCP 是有序字节流。transfer 循环前移已读写的字节数，recv_frame 先读满固定头，校验后才按长度分配负载。一次收包可以只含半个头，或者连接已关闭。一次 send 成功说明内核接收了数据，SQLite 提交发生在后续独立环节。服务端以设备实例加 seq 识别样本跳号、重复和逆序。

```bash
ctest --test-dir robotscope/build -R 'core|integration' --output-on-failure
ss -tn | rg '9411|19411'
```

在独立测试的私有端口观察重连。心跳 RTT 在 Agent 本机以毫秒计时，同机极短往返可能记录为 0 ms。SSH、中间缓冲和采样周期都会影响结果。跨设备单向延时还需要时钟同步误差预算。面试时可画出“发送完成”“对端收到”“持久化完成”三个时间点。
