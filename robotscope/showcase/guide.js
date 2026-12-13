function setupShowcase() {
  const archive = globalThis.robotScopeArchive;
  const slow = archive.profile.model.tail[0];
  const device = archive.devices[0];
  const wrapper = el("div", "portfolio-bar");
  wrapper.setAttribute("role", "navigation");
  wrapper.setAttribute("aria-label", "项目演示");
  const intro = el("div", "portfolio-intro");
  intro.append(
    el("strong", "", "RK3576 实测回放"),
    el("span", "", archive.profile.model.points.length + " 帧视觉推理 · 只读"),
  );
  const nav = el("div", "portfolio-links");
  const go = (id) => {
    navigate(id);
    window.scrollTo(0, 0);
  };
  const trace = button(
    "定位最慢帧 · " + fmt(slow.v, 1) + " ms",
    async () => {
      S.traceFocus = {
        ...slow,
        session: device.session,
        device: device.device,
        instance: device.instance,
      };
      await enter(
        "history",
        device.session,
        device.device,
        device.instance,
        slow.t,
      );
      go("latency");
    },
    "portfolio-trace",
  );
  trace.title = "查看同一帧的图像排队、推理和 ROS 2 回调，比较中位帧";
  const repo = el("a", "", "GitHub 源码 ↗");
  repo.href = "https://github.com/LQ719/robot_vision";
  repo.rel = "noopener noreferrer";
  repo.target = "_blank";
  nav.append(
    trace,
    button("探索地图", () => go("exploration")),
    button("对比实验", () => go("experiments")),
    repo,
  );
  wrapper.append(intro, nav);
  document.querySelector(".workspace").prepend(wrapper);
  document.querySelector(".product").textContent =
    "RobotScope V3.0 · 机器人性能分析";
  document.getElementById("mode").disabled = true;
}
