"""Chromium + HTTP checks on real local archives, with no embedded robot values."""

import argparse
import re
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
from dashboard_archive import service
from dashboard_v3 import navigate


def zh(page, url):
    expect(page.locator("nav details")).to_have_count(5)
    expect(page.locator('nav [data-tab="latency"]')).to_have_text("全链路时延分析")
    d = page.request.get(url + "/api/metrics").json()
    assert all(
        r["formula"] and r["name_zh"] and r["source_zh"] for r in d["metrics"].values()
    )
    expect(page.locator("#session")).to_be_visible()
    expect(page.locator("nav [aria-current=page]")).to_have_attribute(
        "data-tab", "overview"
    )
    expect(page.locator("#view .kpi strong").first).to_have_text(re.compile(r"\d+.*"))
    page.get_by_role("button", name="CPU 使用率 指标说明", exact=True).first.click()
    expect(page.locator("#drawer")).to_contain_text("有效样本数量")
    expect(page.locator("#drawer")).to_contain_text(
        d["metrics"]["system.cpu_pct"]["formula"]
    )
    page.locator("#drawer-close").click()
    assert "ROBOTICS OBSERVABILITY" not in page.locator("body").inner_text()


def profile(page, url, **params):
    scope = page.evaluate(
        """async()=>{const {scope}=await import("/core/store.js");return scope()}"""
    )
    res = page.request.get(url + "/api/profile", params={**scope, **params})
    assert res.ok, res.status
    return res.json()


def tab(page, i):
    t = page.locator(".latency-tabs button").nth(i)
    t.click()
    expect(t).to_have_attribute("aria-selected", "true")
    expect(page.locator(".profile-view")).not_to_contain_text("正在读取")


def case_stats(p, url):
    import math

    expect(p.locator(".score")).to_have_count(8)
    d = profile(p, url)
    s = next(g for g in d["groups"] if g["id"] == d["group"])["stats"][d["metric"]]
    a = sorted(x["v"] for x in d["points"])
    assert s["n"] == len(a) > 1
    for q in (50, 95, 99):
        assert a[math.ceil(q * len(a) / 100) - 1] == s["percentiles"][str(q)]
    assert sum(
        p.locator("rect[data-count]").evaluate_all("ns=>ns.map(n=>+n.dataset.count)")
    ) == len(a)
    assert int(p.locator("path[data-total]").get_attribute("data-total")) == len(a)
    expect(p.locator(".latency-tabs button")).to_have_count(8)
    expect(p.locator(".profile-view")).to_contain_text("各链路健康状态")
    expect(p.locator(".score").last).to_contain_text(str(len(a)))
    expect(p.locator(".profile-controls")).to_contain_text(
        "样本量不足，分位数可信度有限"
    )
    tab(p, 1)
    p.get_by_label("分析指标", exact=True).select_option("vision.inference_ms")
    expect(p.get_by_label("分析指标", exact=True)).to_have_value("vision.inference_ms")
    expect(p.locator(".histogram")).to_have_count(1)
    tab(p, 2)
    expect(p.locator(".profile-view")).to_contain_text("发布至回调")
    tab(p, 3)
    expect(p.locator(".profile-view")).to_contain_text("暂无有效样本")
    tab(p, 0)
    expect(p.locator(".histogram")).to_have_count(1)


def case_empty(p, url):
    expect(p.locator(".profile-view")).to_contain_text("暂无有效样本")
    assert profile(p, url)["groups"] == []
    tab(p, 6)
    expect(p.locator(".profile-view")).to_contain_text("链路不完整")


def case_trend(p, url):
    expect(p.locator(".tail-dot").first).to_be_visible()
    d = profile(p, url)
    assert d["tail"][0]["trace"] == p.locator(".tail-dot").first.get_attribute(
        "data-trace"
    )
    p.locator(".profile-trend svg").hover()
    expect(p.locator(".profile-trend .tooltip")).to_be_visible()
    p.get_by_label("异常筛选", exact=True).select_option("none")
    expect(p.locator(".tail-dot")).to_have_count(0)
    p.get_by_label("异常筛选", exact=True).select_option("tail")
    # A drilldown requests the selected frame and its P50 reference concurrently.
    # Completion order is unconstrained. Check both identities and request counts.
    selected, reference = d["tail"][0]["trace"], d["normal"]["trace"]
    sent = []

    def trace_id(message):
        url = urlsplit(message.url)
        if url.path == "/api/traces":
            return parse_qs(url.query)["trace"][0]

    def observe(request):
        if ident := trace_id(request):
            sent.append(ident)

    p.on("request", observe)
    with (
        p.expect_response(lambda r: trace_id(r) == selected) as hit,
        p.expect_response(lambda r: trace_id(r) == reference) as base,
    ):
        p.locator(".tail-dot").first.click()
    for response, ident in [(hit, selected), (base, reference)]:
        r = response.value.json()
        assert r["complete"] and r["spans"]
        assert all(x["trace_id"] == ident for x in r["spans"])
    expect(p.locator(".trace-focus")).to_contain_text(selected)
    assert sorted(sent) == sorted({selected, reference}), sent
    p.remove_listener("request", observe)
    p.get_by_role("button", name="放大", exact=True).click()
    expect(p.locator(".profile-trend")).to_be_visible()
    assert int(
        p.locator(".histogram path[data-total]").get_attribute("data-total")
    ) < len(d["points"])
    p.get_by_role("button", name="重置缩放").click()
    expect(p.locator(".histogram path[data-total]")).to_have_attribute(
        "data-total", str(len(d["points"]))
    )
    tab(p, 1)
    expect(p.locator(".profile-trend")).to_be_visible()


def case_budget(p, url):
    tab(p, 4)
    expect(p.locator(".profile-trend")).to_contain_text("时延预算")
    d = profile(p, url, view="control")
    g = next(g for g in d["groups"] if g["id"] == d["group"])
    assert (
        g["stats"]["control.target_period_ms"]["mean"]
        == g["stats"]["control.execution_ms"]["budget_ms"]
    )
    expect(p.locator('.profile-trend path[stroke-dasharray="6 4"]')).to_have_count(1)


def case_waterfall(p, url):
    tab(p, 6)
    expect(p.locator(".waterfall")).to_contain_text("链路完整")
    d = profile(p, url)
    t = d["tail"][0]
    p.get_by_label("Trace ID", exact=True).fill(t["trace"])
    with p.expect_response("**/api/traces?*trace=" + t["trace"] + "*") as result:
        p.get_by_role("button", name="查询链路").click()
    chain = result.value.json()
    spans = chain["spans"]
    # Branch coverage only. Keep synthetic clock metadata off the real page.
    markers = p.evaluate(
        """async ([d, point, chain]) => {
            const {waterfall} = await import("/components/waterfall.js");
            const cb = chain.spans.find(s=>s.pipeline === "ros" && s.stage === "callback");
            chain.same_clock = false;
            const render = () => {
                const detached = document.createElement("section");
                waterfall(detached, point, chain, null, d, {});
                return detached.textContent;
            };
            cb.attributes.delay_method = "Estimated latency · NTP";
            cb.attributes.error_ms = 2;
            const estimated = render();
            cb.attributes.error_ms = null;
            return [estimated.includes("NTP 误差估计 2 ms"), !estimated.includes("跨设备时延不可用"),
                    render().includes("跨设备时延不可用")];
        }""",
        [d, t, chain],
    )
    assert all(markers), markers
    expect(p.locator(".waterfall .span-line[data-span]")).to_have_count(len(spans))
    for row in spans:
        v = p.locator('[data-span="' + row["span_id"] + '"]').get_attribute(
            "data-duration"
        )
        assert abs(float(v) - (row["end_ns"] - row["start_ns"]) / 1e6) < 1e-7
    expect(p.locator(".trace-focus")).to_contain_text(
        "参考序号 " + str(d["normal"]["seq"])
    )
    p.get_by_role("button", name="模型推理调用 阶段详情", exact=True).click()
    expect(p.locator("#drawer")).to_contain_text("视觉端到端时延")
    p.locator("#drawer .raw summary").click()
    expect(p.locator("#drawer pre")).to_contain_text(t["trace"])
    p.locator("#drawer-close").click()
    p.get_by_label("Trace ID", exact=True).fill("absent")
    p.get_by_role("button", name="查询链路").click()
    expect(p.locator(".waterfall")).to_contain_text("链路不完整")
    p.get_by_label("Trace ID", exact=True).fill(t["trace"])
    p.get_by_role("button", name="查询链路").click()
    expect(p.locator(".waterfall")).to_contain_text("链路完整")


def case_correlation(p, url):
    tab(p, 5)
    expect(p.locator(".threads")).to_be_visible()
    d = profile(p, url, context="resource")
    assert len(set(x["tid"] for x in d["lanes"])) > 1
    expect(p.locator(".threads rect")).to_have_count(len(d["lanes"]))
    # The original RK3576 archives have only an unverified devfreq value.
    assert any(x["cpu"] is not None for x in d["resources"])
    assert all(x["npu"] is None for x in d["resources"])
    p.locator(".profile-trend svg").hover()
    assert p.locator(".profile-view .tooltip:visible").count() >= 3
    tab(p, 7)
    expect(p.locator(".profile-view")).to_contain_text("追踪缓冲与丢失")
    assert (
        str(round(d["resources"][-1]["collect"], 3))
        in p.locator(".scores").inner_text()
    )
    tab(p, 5)
    expect(p.locator(".threads")).to_be_visible()


def case_overhead(p, url):
    tab(p, 2)
    ros = profile(p, url, view="ros")
    clock = next(g for g in ros["groups"] if g["topic"] == "/clock")
    assert clock["ros_detail_ms"] == 1000
    p.get_by_label("分析对象", exact=True).select_option(clock["id"])
    expect(p.locator(".profile-controls")).to_contain_text("分位数仅基于留存明细")
    samples = {
        g["topic"]: g["stats"]["ros.callback_ms"]["n"]
        for g in ros["groups"]
        if g["topic"] in ("/clock", "/joint_states")
    }
    assert len(samples) == 2
    tab(p, 7)
    box = p.locator(".profile-view")
    expect(box).to_contain_text("补写不重复计入分钟统计")
    expect(box).to_contain_text("按分钟聚合的已接收阶段")
    monitor = profile(p, url, context="monitor")
    last = monitor["resources"][-1]["monitor"]
    assert last["trace_batches_lost"] == last["trace_pre_evicted"] == 0
    for topic, count in samples.items():
        total = sum(i["n"] for i in monitor["minutes"] if i["workload"][4] == topic)
        assert total > count > 0, (topic, count, total)
    expect(box).to_contain_text("/joint_states")


def case_control(p, url):
    tab(p, 4)
    box = p.locator(".profile-view")
    expect(box).to_contain_text("周期误差 · 保留正负号")
    expect(box).to_contain_text("调度延迟不可测")
    d = profile(p, url, view="control,actuation", context="control")
    assert d["control"]["cycles"] and d["control"]["deadline"] == 0
    expect(box).to_contain_text("重叠 " + str(d["control"]["overlap"]) + " 次")
    assert any(v < 0 for t, v in d["lines"]["control.jitter_ms"])
    tab(p, 5)
    expect(box).to_contain_text("跨设备时延不可用")
    tab(p, 4)
    expect(box).to_contain_text("控制周期与目标周期")


def case_diagnosis(p, url):
    def inspect():
        p.locator(".tail-dot").first.click()
        box = p.locator(".diagnosis")
        for text in [
            "已观测事实",
            "疑似原因",
            "已验证根因",
            "优先检查图像队列和工作线程",
            "最近快照",
            "推理调用变化",
        ]:
            expect(box).to_contain_text(text)

    inspect()
    p.get_by_role("button", name="查看故障黑匣子").click()
    expect(p).to_have_url(url + "/#incidents")
    expect(p.locator("#view")).to_contain_text("故障记录")
    navigate(p, "latency")
    inspect()
    p.get_by_role("button", name="前往实验对比").click()
    expect(p).to_have_url(url + "/#experiments")
    navigate(p, "latency")
    inspect()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db", type=Path)
    ap.add_argument("--case", default="zh")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    with sync_playwright() as pw, service(args.db) as url:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(url)
        expect(page.locator("nav details")).to_have_count(5)
        if args.case == "zh":
            zh(page, url)
        else:
            navigate(page, "latency")
            globals()["case_" + args.case](page, url)
        page.wait_for_timeout(250)
        assert page.evaluate(
            "document.documentElement.scrollWidth<=document.documentElement.clientWidth"
        )
        assert not errors, errors
        if args.out:
            page.evaluate("window.scrollTo(0,0)")
            page.wait_for_timeout(170)
            page.screenshot(path=args.out, full_page=True)
        browser.close()
        print(args.case, "API, Chromium, Chinese text, layout and JS runtime passed")


if __name__ == "__main__":
    main()
