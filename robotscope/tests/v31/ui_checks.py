"""Repeat the original counterexamples in an actual browser. Use private DB copies only."""

import sys
from types import SimpleNamespace as NS

from board_check import ROOT, WORK, save

# isort: split
import probe_trace
from base import load
from browser import button, cards
from playwright.sync_api import expect, sync_playwright
from service import service


def main():
    sys.path.insert(0, str(ROOT / "adapters/ros2"))
    from adapter import Observer

    probe = Observer(2)
    probe.watched["/odom"] = 1
    msg = NS(
        header=NS(frame_id="odom"),
        pose=NS(pose=NS(position=NS(x=1.0, y=2.0))),
        twist=NS(twist=NS(linear=NS(x=0.125), angular=NS(z=-0.25))),
    )
    probe.accept("/odom", msg, 1)
    fresh = probe.snapshot(1.1)
    stale = probe.snapshot(6)
    probe.accept("/odom", msg, 7)
    recovered = probe.snapshot(7.1)
    assert "/odom" not in stale["values"] and stale["rates"]["/odom"]["timeout"]
    probe_trace.main()
    duplicate = load("duplicate.json")
    assert "#3 同名最长阶段，相对参考变化 -0.0001 ms" in duplicate[1]["facts"], duplicate
    print("A10 PASS")
    evidence = {}
    with service(WORK / "tests/vision.sqlite") as (url, _), sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1560, "height": 1000})
        p.set_default_timeout(11000)
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        for kind, fixture in [("fresh", fresh), ("stale", stale), ("recovery", recovered)]:

            def alter(route, _request, fixture=fixture):
                response = route.fetch()
                v = response.json()
                for r in v["records"]:
                    ros = r["data"].setdefault("ros", {})
                    # Even old snapshots which retained the value must hide it at timeout.
                    ros.update(
                        available=True,
                        age_ms=0,
                        timeout_s=2,
                        values=fresh["values"],
                        rates=fixture["rates"],
                    )
                route.fulfill(response=response, json=v)

            p.route("**/api/window*", alter)
            p.goto(url + "/#robot")
            if kind != "fresh":
                p.reload()
            p.locator("[role=tab][data-tab=nav]").first.click()
            card = p.locator(".panel").filter(has_text="里程计与停车反馈").last
            expect(card).to_contain_text("无法确认运动或停车" if kind == "stale" else "0.125")
            t = card.inner_text()
            for shown in ("0.125", "-0.25", "1 / 2"):
                assert (shown in t) == (kind != "stale"), t
            evidence["odom_" + kind] = t[:330]
            p.unroute("**/api/window*")
        print("A22 PASS")
        p.goto(url + "/#history")
        compute = button(p, "计算统计")
        expect(compute).to_be_enabled()
        compute.click()
        area = p.locator(".panel").filter(has_text="有效读数").last
        expect(area).to_contain_text("统计已完成")
        evidence["before_503"] = area.locator("tbody tr").count()
        texts = area.inner_text()
        nxt = area.get_by_role("button", name="下一页", exact=True).first
        if nxt.count() and nxt.is_enabled():
            nxt.click()
            texts += "\n" + area.inner_text()
        evidence["units"] = [
            line
            for line in texts.splitlines()
            if "queue_length" in line or "local_dropped" in line
        ]
        assert "queue_length (帧)" in texts and "local_dropped (帧，累计计数快照)" in texts, (
            evidence["units"]
        )
        print("A09 PASS")
        p.route(
            "**/api/summary*",
            lambda r: r.fulfill(status=503, body="{}", content_type="application/json"),
        )
        compute.click()
        expect(area).to_contain_text("HTTP 503")
        assert "系统 CPU" not in area.inner_text() and "queue_length" not in area.inner_text()
        evidence["503"] = area.inner_text()[:240]
        p.unroute("**/api/summary*")
        compute.click()
        expect(area).to_contain_text("统计已完成")
        expect(area).to_contain_text("系统 CPU")
        evidence["after_retry"] = area.locator("tbody tr").count()
        print("A15 PASS")
        p.goto((WORK / "branch.html").as_uri() + "#network", timeout=40000)
        for label in ("Linux 网络接口分析", "RobotScope 自身遥测质量"):
            p.get_by_text(label, exact=True).first.click()
        p.get_by_label("网络接口", exact=True).select_option("lo")
        p.wait_for_timeout(300)
        evidence["lo"] = cards(p)
        for i in range(2):
            p.locator(".kpi .metric-help").nth(i).click()
            text = p.locator("#drawer").inner_text()
            evidence["help" + str(i)] = text[:300]
            assert "lo" in text and "非回环" not in text and ("接收", "发送")[i] in text, text[
                :360
            ]
            p.keyboard.press("Escape")
        p.evaluate("location.hash='overview'")
        p.get_by_label("总览指标", exact=True).wait_for()
        p.locator(".kpi .metric-help").nth(4).click()
        text = p.locator("#drawer").inner_text()
        assert "接收与发送" in text and "KiB/s" in text, text[:300]
        p.keyboard.press("Escape")
        print("A08 PASS")
        p.evaluate("location.hash='robot'")
        p.locator("[role=tab][data-tab=vision]").first.click()
        expect(p.locator("#view")).to_contain_text("暂无同帧图像证据")
        assert not button(p, "查看同帧图像与空间证据").count()
        button(p, "查看独立任务归档").click()
        expect(p.locator("#view")).to_contain_text("独立任务归档")
        evidence["independent_target"] = p.url.split("#")[-1]
        print("A14 PASS")
        for tab, notice in [
            ("reports", "仅提供已审核的附件"),
            ("settings", "未公开"),
            ("incidents", "不能据此判定没有故障"),
        ]:
            p.evaluate("x=>location.hash=x", tab)
            view = p.locator("#view")
            expect(view).to_contain_text(notice)
            assert all(x not in view.inner_text() for x in ["undefined", "NaN", "not iterable"])
        evidence["assets"] = p.evaluate("""async()=>{
          const {publicAsset}=await import('rs/core/api.js'), d=robotScopeArchive, mid=d.mission.id;
          let count=0, rejected=0;
          for(const k of Object.keys(d.assets)){
            const [id,...tail]=k.split('/');
            const file=tail.join('/');
            const mission=['photo','room','trajectory','map'].includes(id);
            const a=publicAsset(mission?'mission-asset':'experiment-asset',mission?{id:mid,kind:id,object:file}:{id,file});
            if(!a.startsWith("blob:"))throw Error(k);
            count++;
          }
          for(const [k,q] of [['mission-asset',{id:mid,kind:'../data'}],['mission-asset',{id:'other',kind:'map'}],['mission-asset',{id:mid,kind:'photo',object:'../history.sqlite'}],['experiment-asset',{id:'bench',file:'../../history.sqlite'}],['experiment-asset',{id:'bench',file:'private.json'}]]){
            try{publicAsset(k,q)}catch(e){rejected++}
          }
          return {count,rejected};
        }""")
        assert evidence["assets"]["count"] > 0 and evidence["assets"]["rejected"] == 5
        print("A12 A13 A16 PASS")
        assert not errors, errors
        b.close()
    save("ui.json", evidence)


if __name__ == "__main__":
    main()
