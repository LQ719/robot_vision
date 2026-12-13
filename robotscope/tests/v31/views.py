"""Reuse the previous DOM extractor on both builds, including tabs and conditional rows."""

import sys

from board_check import OUT, ROOT, base

# isort: split
import browser
from browser import TABS, button, route, snapshot
from playwright.sync_api import expect, sync_playwright


def inspect(name, html):
    dest = OUT / name
    dest.mkdir(exist_ok=True)
    base.OUT = browser.OUT = dest
    browser.errors = []
    browser.seen = []
    browser.fields = []
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1560, "height": 1000})
        p.on("pageerror", lambda e: browser.errors.append(str(e)))
        p.on(
            "console", lambda m: browser.errors.append(m.text[:130]) if m.type == "error" else None
        )
        p.on(
            "request",
            lambda r: (
                browser.errors.append(r.url[:100])
                if r.url.startswith(("http:", "https:"))
                else None
            ),
        )
        p.set_default_timeout(13000)
        p.goto(html.resolve().as_uri(), timeout=48000)
        p.wait_for_selector(".portfolio-trace")
        p.context.set_offline(True)
        src = "public"
        more = {}
        try:
            for t in TABS:
                print(name, t, flush=True)
                route(p, src, t)
                assert p.evaluate("document.documentElement.scrollWidth <= innerWidth"), t
                if t == "overview":
                    p.screenshot(path=dest / "overview.png")
                    for choice in ["accelerator", "freq", "memory", "load", "io", "resource"]:
                        p.get_by_label("总览指标", exact=True).select_option(choice)
                        snapshot(p, src, t + "." + choice)
                        if choice == "accelerator":
                            more["paths"] = p.locator(".plot svg").first.evaluate(
                                """s=>[...s.children[1].children].map(g=>g.lastElementChild.getAttribute('d'))"""
                            )
                    more["cards"] = browser.cards(p)
                if t == "process":
                    button(p, "查询已观测进程").click()
                    expect(button(p, "查看末次观测")).to_be_visible()
                    area = p.locator(".panel").filter(has_text="历史进程生命周期").last
                    more["lifecycles"] = area.locator("tbody tr").evaluate_all(
                        "r=>r.map(x=>Array.from(x.cells,c=>c.innerText))"
                    )
                    snapshot(p, src, "process.instances")
                if t == "network":
                    for v in ("Linux 网络接口分析", "RobotScope 自身遥测质量"):
                        p.get_by_text(v, exact=True).first.click()
                    p.get_by_label("网络接口", exact=True).select_option("lo")
                    snapshot(p, src, t + ".lo")
                if t == "robot":
                    for option in ["sensor", "vision", "nav", "tf", "hw", "graph"]:
                        p.locator("[role=tab][data-tab=" + option + "]").first.click()
                        snapshot(p, src, t + "." + option)
                        if option == "hw":
                            p.screenshot(path=dest / "npu.png")
                            more["hw"] = p.locator("#view").inner_text()[:1500]
                if t == "latency":
                    p.locator(".portfolio-trace").click()
                    p.wait_for_selector(".diagnosis")
                    snapshot(p, src, t + ".trace")
                    p.screenshot(path=dest / "trace.png", full_page=True)
                    more["trace"] = p.locator(".diagnosis").inner_text()
                    assert "公开归档未提供故障窗口" in more["trace"]
                    for i in range(8):
                        p.locator(".latency-tabs button").nth(i).click()
                        snapshot(p, src, t + "." + str(i))
                        if not i:
                            p.screenshot(path=dest / "latency.png")
                if t == "history":
                    button(p, "计算统计").click()
                    area = p.locator(".panel").filter(has_text="有效读数").last
                    expect(area).to_contain_text("统计已完成")
                    snapshot(p, src, t + ".summary")
                    nxt = area.get_by_role("button", name="下一页", exact=True).first
                    if nxt.count() and nxt.is_enabled():
                        nxt.click()
                        snapshot(p, src, t + ".next")
                    button(p, "计算分布与差值").click()
                    expect(button(p, "导出本次统计")).to_be_visible()
                    snapshot(p, src, t + ".distribution")
                if t == "experiments":
                    sel = p.get_by_label("实验归档", exact=True)
                    for i in range(sel.locator("option").count()):
                        sel.select_option(index=i)
                        snapshot(p, src, t + "." + str(i))
                if t == "vision":
                    button(p, "读取逐帧检测").click()
                    snapshot(p, src, t + ".frames")
                if t == "events":
                    more["events"] = p.locator("#view tbody tr").evaluate_all(
                        "r=>r.map(x=>Array.from(x.cells,c=>c.innerText))"
                    )
                    more["bins"] = p.locator("#view svg rect title").all_text_contents()
                if t == "settings":
                    more["settings"] = p.locator("#view dt").evaluate_all(
                        "a=>Object.fromEntries(a.map(el=>[el.innerText,el.nextElementSibling.innerText]))"
                    )
        finally:
            base.table("views", "来源 路由或页签 抽取项 字符数 可疑文本 累计错误", browser.seen)
            base.table("render", "路由 控件 面板 名称 首行或当前值", browser.fields)
            base.save("browser-errors.json", browser.errors)
            base.save("visible.json", more)
            b.close()
        print("pages", len(TABS), "views", len(browser.seen), "render", len(browser.fields))
        assert not browser.errors, browser.errors
        assert all(row[4] == "—" for row in browser.seen), [r for r in browser.seen if r[4] != "—"]


if __name__ == "__main__":
    folder = ROOT / "build-showcase-v31"
    for item in sys.argv[1:] or ["legacy", "public"]:
        inspect(item, folder / ("legacy/index.html" if item == "legacy" else "index.html"))
