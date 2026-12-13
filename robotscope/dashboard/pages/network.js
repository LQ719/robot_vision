import { api } from "../core/api.js";
import { S } from "../core/store.js";
import {
  fmt,
  valid,
  rate,
  mib,
  scale,
  interfaceRate,
  ts,
} from "../core/metrics.js";
import {
  el,
  set,
  panel,
  cards,
  kv,
  select,
  ranks,
  raw,
  note,
} from "../components/ui.js";
import { table } from "../components/tables.js";
import { plot, line, options } from "../components/charts.js";
const tcp = {
  "01": "ESTABLISHED",
  "02": "SYN_SENT",
  "03": "SYN_RECV",
  "04": "FIN_WAIT1",
  "05": "FIN_WAIT2",
  "06": "TIME_WAIT",
  "07": "CLOSE",
  "08": "CLOSE_WAIT",
  "09": "LAST_ACK",
  "0A": "LISTEN",
  "0B": "CLOSING",
  "0C": "NEW_SYN_RECV",
};
const udp = { "01": "已指定对端（connected）", "07": "未连接（unconnected）" };
export function network(root, actions) {
  const businessHost = el("div", "grid span-12");
  root.append(businessHost);
  let comm = null,
    peers = [],
    peerAt = null,
    pending = null,
    timer = 0,
    disposed = false;
  if (["2.1", "3.0", "3.1"].includes(S.status.version))
    import("../components/business.js")
      .then(({ commOverview }) => {
        if (!disposed) {
          comm = commOverview(businessHost, actions);
          if (current) {
            refreshPeers(current);
            comm(current, peers);
          }
        }
      })
      .catch((e) => {
        if (!disposed) note(businessHost, e.message);
      });
  function refreshPeers(c) {
    const at = c.live && !S.paused ? Math.floor(c.time / 5000) : c.time;
    if (peerAt === at || !S.session) return;
    peerAt = at;
    clearTimeout(timer);
    pending?.abort();
    timer = setTimeout(async () => {
      const ctrl = new AbortController();
      pending = ctrl;
      try {
        const rows = await api(
          "latest",
          { session: S.session, to: c.live && !S.paused ? null : c.time },
          ctrl.signal,
        );
        if (!ctrl.signal.aborted && !disposed) {
          peers = rows.filter((r) => r.kind);
          comm?.(current, peers);
        }
      } catch (e) {
        if (!ctrl.signal.aborted && !disposed) {
          const msg = businessHost.querySelector(".peer-list");
          if (msg) set(msg, e.message);
        }
      }
    }, 100);
  }
  const advanced = (label) => {
    const d = el("details", "advanced span-12");
    d.append(el("summary", "", label));
    const body = el("div", "grid");
    d.append(body);
    root.append(d);
    return body;
  };
  const interfaces = advanced("Linux 网络接口分析"),
    internal = advanced("RobotScope 自身遥测质量");
  let current,
    selected = "external";
  const cardsUpdate = cards(internal, [
    ["接口 RX", "network", "blue"],
    ["接口 TX", "network", "teal"],
    ["遥测 RTT", "pulse", "purple"],
    ["采样抖动", "time", "amber"],
    ["重连 / 发送错误", "network", "pink"],
    ["队列 / 丢弃", "collection", "blue"],
  ]);
  const net = panel(interfaces, "网络接口吞吐", 7),
    filter = select("网络接口", [], (v) => {
      selected = v;
      update(current);
    });
  net.firstChild.append(filter);
  const graph = plot(net, { unit: "KiB/s", area: true }),
    trans = plot(panel(internal, "遥测心跳与采样抖动", 5), { unit: "ms" });
  const list = table(
    panel(
      interfaces,
      "接口明细",
      12,
      "非回环合计可能重复计算桥接、虚拟接口。业务流量未按 DDS 归因。",
    ),
    [
      "接口",
      "类型",
      "IP 地址",
      "链路",
      "RX 速率",
      "TX 速率",
      "累计 RX / TX MiB",
      "收 / 发包",
      "RX / TX 错误",
      "RX / TX 丢弃",
    ],
    { search: "搜索网络接口" },
  );
  const chainPanel = panel(internal, "遥测链路", 7),
    chain = el("div", "chain");
  ["Agent", "TCP Transport", "Receiver", "Server", "Dashboard"].forEach(
    (v, i) => {
      if (i) chain.append(el("i", "meta", "→"));
      chain.append(el("span", "", v));
    },
  );
  chainPanel.append(chain);
  const chainInfo = kv(chainPanel),
    states = ranks(panel(interfaces, "Socket 状态分布", 5));
  const socket = panel(interfaces, "TCP / UDP 明细", 12),
    sockTable = table(socket, [
      "协议",
      "原始状态",
      "状态解释",
      "数量",
      "扫描状态",
    ]);
  raw(socket, "查看原始 states_hex", () => current?.data.network?.sockets);
  function update(c) {
    if (!c) return;
    current = c;
    if (comm) {
      refreshPeers(c);
      comm(c, peers);
    }
    const a = c.data.agent || {},
      n = c.data.network || {},
      links = n.interfaces || [],
      rx = interfaceRate(n.interfaces, "rx", selected),
      tx = interfaceRate(n.interfaces, "tx", selected);
    const groupLabel =
      selected === "external"
        ? "非回环接口合计"
        : selected === "all"
          ? "全部接口含回环"
          : selected;
    const unit = (v) => {
      const s = rate(v).split(" ");
      return [s[0], s[1] || ""];
    };
    cardsUpdate([
      [...unit(rx), groupLabel],
      [...unit(tx), groupLabel],
      [fmt(a.rtt_ms), "ms", "Agent 单调时钟"],
      [fmt(a.jitter_ms), "ms", "采样调度偏差"],
      [fmt(a.reconnects, 0) + " / " + fmt(a.send_errors, 0), "", "累计计数"],
      [
        fmt(a.queue_depth, 0) + " / " + fmt(a.queue_dropped, 0),
        "",
        "当前积压 / 累计丢弃",
      ],
    ]);
    const names = links.map((x) => x.name),
      key = names.join("|");
    if (filter.dataset.options !== key) {
      filter.dataset.options = key;
      filter.replaceChildren(
        new Option("非回环接口合计", "external"),
        new Option("全部接口含回环", "all"),
        ...names.map((k) => new Option(k, k)),
      );
      if (!["all", "external", ...names].includes(selected))
        selected = "external";
      filter.value = selected;
    }
    const opts = options(c, (t) =>
      actions.jump(t, S.device, S.instance, "network"),
    );
    graph(
      ["rx", "tx"].map((k) =>
        line(c.rows, k.toUpperCase(), (r) =>
          scale(interfaceRate(r.data?.network?.interfaces, k, selected), 1024),
        ),
      ),
      opts,
    );
    trans(
      [
        line(c.rows, "RTT", (r) => r.data?.agent?.rtt_ms),
        line(c.rows, "调度抖动", (r) => r.data?.agent?.jitter_ms),
      ],
      opts,
    );
    const pair = (x, y) => fmt(x, 0) + " / " + fmt(y, 0);
    list(
      links.map((i) => [
        i.name,
        { physical: "物理", virtual: "虚拟", loopback: "回环" }[i.kind] ||
          (i.name === "lo" ? "回环" : "归档未分类"),
        i.ips?.join(", ") || "无已报告地址",
        i.state,
        rate(i.rx_Bps),
        rate(i.tx_Bps),
        mib(i.rx_bytes) + " / " + mib(i.tx_bytes),
        pair(i.rx_packets, i.tx_packets),
        pair(i.rx_errors, i.tx_errors),
        pair(i.rx_drops, i.tx_drops),
      ]),
    );
    chainInfo([
      ["遥测负载接收率", rate(c.stale ? null : c.last?.payload_Bps)],
      [
        "采样间隔 / 抖动",
        fmt(a.interval_ms) + " / " + fmt(a.jitter_ms) + " ms",
      ],
      ["最后恢复耗时", fmt(a.recovery_ms) + " ms"],
      ["接收时间", ts(c.last?.received_ms)],
      ["逐跳单向延迟", "未采集"],
      ["存储", c.live ? S.status.storage?.state || "未知" : "归档读取"],
      ["超大样本丢弃", fmt(a.oversize_dropped, 0)],
    ]);
    const rows = [];
    for (const [protocol, data] of Object.entries(n.sockets || {})) {
      if (!data) {
        rows.push([protocol, "—", "不可读取", null, "未采集"]);
        continue;
      }
      const dist = Object.entries(data.states_hex || {});
      if (!dist.length)
        rows.push([
          protocol,
          "—",
          "无已记录套接字",
          0,
          data.truncated ? "已截断" : "已扫描",
        ]);
      for (const [hex, n] of dist)
        rows.push([
          protocol,
          hex,
          (protocol.startsWith("tcp") ? tcp : udp)[hex.toUpperCase()] ||
            "未映射状态",
          n,
          data.truncated ? "已截断" : "已扫描",
        ]);
    }
    sockTable(rows);
    states(
      rows
        .filter((r) => r[3] > 0)
        .sort((a, b) => b[3] - a[3])
        .slice(0, 6)
        .map((r) => [r[0] + " " + r[2], r[3]]),
      "个",
    );
  }
  return {
    update,
    dispose() {
      disposed = true;
      clearTimeout(timer);
      pending?.abort();
      graph.dispose();
      trans.dispose();
    },
  };
}
