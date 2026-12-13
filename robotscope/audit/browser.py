"""Traverse real, unmodified pages. Only retain public values and anonymized local counts."""

import re
import sys

from base import DBS, OUT, TMP, save, table
from playwright.sync_api import expect, sync_playwright
from service import service

TABS = "overview hardware process network robot latency exploration map plans vision patrol experiments training performance history collection reports incidents events settings".split()
EXTRACT = """() => {
 const out=[], root=document.getElementById('view');
 const text=n=>n?.textContent.trim().replace(/\\s+/g,' ')||'';
 const add=(el,k,l,v)=>out.push([k,text(el.closest('.panel')?.querySelector('h2')),l,v]);
 for(const e of root.querySelectorAll('.kpi'))add(e,'card',text(e.querySelector('.kpi-head span')),text(e.querySelector('strong'))+' '+text(e.querySelector('small')));
 for(const e of root.querySelectorAll('dt')) add(e,'kv',text(e),text(e.nextElementSibling));
 for(const e of root.querySelectorAll('th')) add(e,'table',text(e),text(e.closest('table').querySelector('tbody tr')?.cells[e.cellIndex]));
 for(const e of root.querySelectorAll('.score'))add(e,'score',text(e.querySelector('.meta')).replace('?',''),text(e.querySelector('strong')));
 for(const e of root.querySelectorAll('.legend>span'))add(e,'legend',text(e),'');
 for(const e of root.querySelectorAll('.matrix-item,.core-cell'))add(e,'state',text(e.querySelector('strong')),text(e.querySelector('small')));
 for(const e of root.querySelectorAll('.metric-help'))add(e,'help',e.ariaLabel||e.getAttribute('aria-label'),'');
 for(const e of root.querySelectorAll('svg[aria-label],canvas[aria-label]'))add(e,'plot',e.getAttribute('aria-label'),'');
 for(const e of root.querySelectorAll('h2'))add(e,'panel',text(e),'');
 return out
}"""


def cards(page):
    return page.locator(".kpi strong").all_text_contents()


def snapshot(page, source, tab):
    page.wait_for_timeout(230)
    if tab.startswith("latency"):
        page.wait_for_function(
            "!document.getElementById('view').innerText.includes('正在读取追踪数据')"
        )
    n = page.locator("#view").inner_text()
    assert n.strip(), (tab, "empty")
    nodes = page.evaluate(EXTRACT)
    problem = re.findall(
        r"NaN|Infinity|undefined|查询失败|读取失败|无法读取|加载失败|请求失败|未能载入|此查询需要",
        n,
    )
    seen.append(
        [source, tab, len(nodes), len(n), ",".join(problem) or "—", len(errors)]
    )
    for k, p, l, v in nodes:
        if not l:
            continue
        if source == "public":
            fields.append([tab, k, p[:70], l[:110], v[:115]])
    return n


def route(p, src, tab):
    p.evaluate("x=>location.hash=x", tab)
    store = "rs/core/store.js" if src == "public" else "/core/store.js"
    p.wait_for_function("async x=>(await import(x[0])).S.tab===x[1]", arg=[store, tab])
    return snapshot(p, src, tab)


def button(page, label):
    return page.get_by_role("button", name=label, exact=True).first


def test(b, url, src):
    p = b.new_page(viewport={"width": 1560, "height": 1000})
    p.set_default_timeout(7000)
    p.on("pageerror", lambda err: errors.append([src, str(err)[:100]]))
    p.on(
        "console",
        lambda m: errors.append([src, m.text[:100]]) if m.type == "error" else None,
    )
    p.goto(url + "#network", timeout=30000)
    p.wait_for_selector("#view h2", timeout=18000)
    evidence = {}
    targets = (
        TABS
        if src in ["public", "vision"]
        else [
            "overview",
            "hardware",
            "process",
            "network",
            "robot",
            "latency",
            "incidents",
            "events",
            "history",
            "settings",
        ]
    )
    for tab in targets:
        print(src, tab, flush=True)
        n = route(p, src, tab)
        if src == "public" and tab in ["reports", "settings"]:
            evidence[tab] = [
                line[:200] for line in n.splitlines() if "undefined" in line
            ]
        if tab == "overview":
            evidence["cards"] = cards(p)
            p.get_by_label("总览指标", exact=True).select_option("accelerator")
            snapshot(p, src, "overview.accelerator")
            plot = p.locator(".plot svg").first
            plot.hover()
            evidence["trend"] = p.locator(".legend").first.inner_text()
            evidence["hover"] = plot.locator("..").inner_text()[:140]
            if src == "public":
                p.screenshot(path=OUT / "overview.png")
                for v in ["freq", "memory", "load", "io", "resource"]:
                    p.get_by_label("总览指标", exact=True).select_option(v)
                    snapshot(p, src, "overview." + v)
                p.locator(".kpi .metric-help").nth(4).click()
                evidence["throughput_help"] = p.locator("#drawer").inner_text()[:188]
                p.keyboard.press("Escape")
                button(p, "起点").click()
                p.wait_for_timeout(750)
                evidence["first"] = cards(p)
                button(p, "终点").click()
                p.wait_for_timeout(250)
                evidence["end"] = cards(p)
        if tab == "network":
            evidence["network_cards"] = cards(p)
            p.get_by_text("Linux 网络接口分析", exact=True).first.click()
            p.get_by_text("RobotScope 自身遥测质量", exact=True).first.click()
            if src == "public":
                p.get_by_label("网络接口", exact=True).select_option("lo")
                p.wait_for_timeout(140)
                evidence["lo"] = cards(p)
                p.locator(".kpi .metric-help").first.click()
                evidence["lo_help"] = p.locator("#drawer").inner_text()[:160]
                p.keyboard.press("Escape")
        if tab == "incidents":
            if src == "public":
                evidence["incident_text"] = n[:540]
            if src == "field" and p.locator("#view tbody button").count():
                p.locator("#view tbody button").first.click()
                p.wait_for_timeout(500)
                snapshot(p, src, "incidents.details")
        if tab == "robot":
            for t in ["sensor", "vision", "nav", "tf", "hw", "graph"]:
                p.locator("[role=tab][data-tab=" + t + "]").first.click()
                text = snapshot(p, src, tab + "." + t)
                if src == "public" and t in ["hw", "vision"]:
                    evidence[t] = text[-520:]
        if tab == "latency":
            p.wait_for_timeout(320)
            evidence["scores"] = p.locator(".scores .score strong").all_inner_texts()[
                :8
            ]
            if src == "public":
                p.screenshot(path=OUT / "latency.png")
                p.locator(".portfolio-trace").click()
                p.wait_for_selector(".diagnosis")
                evidence["diagnosis"] = p.locator(".diagnosis").inner_text()
                evidence["ref"] = p.locator(".trace-focus").inner_text()[:1200]
                p.wait_for_timeout(250)
                p.screenshot(path=OUT / "trace.png")
                snapshot(p, src, "latency.trace")
                p.locator(".latency-tabs button").first.click()
                p.wait_for_timeout(200)
                button(p, "放大").click()
                p.wait_for_timeout(300)
                evidence["zoom"] = p.locator(".scores .score strong").all_inner_texts()[
                    :8
                ]
                button(p, "重置缩放").click()
            for i in range(8):
                p.locator(".latency-tabs button").nth(i).click()
                if src == "motion" and i == 4:
                    expect(p.locator("#view")).to_contain_text(
                        "精确截止期违约率", timeout=12000
                    )
                text = snapshot(p, src, "latency." + str(i))
                if i == 4 and src == "motion":
                    evidence["deadline"] = re.findall("精确截止[^\\n]+", text)
                    p.screenshot(path=OUT / "control.png")
                if i == 7:
                    evidence["monitor"] = p.locator(
                        ".scores .score strong"
                    ).all_inner_texts()[:5]
        if tab == "history":
            button(p, "计算统计").click()
            p.wait_for_timeout(800 if src != "field" else 3800)
            snapshot(p, src, "history.summary")
            if src in ("public", "vision"):
                area = p.locator(".panel").filter(has_text="有效读数").last
                all_rows = area.locator("tbody tr").all_inner_texts()
                nxt = area.get_by_role("button", name="下一页", exact=True).first
                if nxt.count() and nxt.is_enabled():
                    nxt.click()
                    snapshot(p, src, "history.next")
                    all_rows += area.locator("tbody tr").all_inner_texts()
                evidence["history"] = [
                    x.split("/robot_vision/")[-1]
                    for x in all_rows
                    if "local_dropped" in x or "queue_length" in x
                ]
            if src == "public":
                button(p, "计算分布与差值").click()
                expect(button(p, "导出本次统计")).to_be_visible()
                snapshot(p, src, "history.distribution")
        if tab == "experiments" and src == "public":
            sel = p.get_by_label("实验归档", exact=True)
            for i in range(sel.locator("option").count()):
                sel.select_option(index=i)
                snapshot(p, src, "experiments." + str(i))
        if tab == "vision" and src == "public":
            button(p, "读取逐帧检测").click()
            snapshot(p, src, "vision.frames")
    if src == "public":
        evidence["checkscope"] = (
            p.evaluate("""async()=>{const a=await import('rs/core/api.js');const d=robotScopeArchive;
         const rows=d.samples,probe=rows[0].received_ms, last=rows.at(-1).received_ms;
         const w=await a.api('window',{session:'other',device:'other',instance:'other'});
         const late=await a.api('latest',{from:last+1e6});
         const empty=await a.api('distribution',{from:probe+1,to:probe+2,metric:'cpu'});
         const outside=await a.api('profile',{session:'other',device:'other',instance:'other'});
         return {unexpected_rows:w.records.length,latest_after_range:late.length,empty_weight:empty.weight_ms??'missing',wrong_scope_frames:outside.points.length,
          groups:d.profile.model.groups.map(x=>x.rates),hidden_commands:d.samples.filter(x=>x.data.metadata.command_lines!=null).length, incidents:d.sessions[0].incidents,
          lab:d.lab.length,frames:d.frames.length,represented_missions:d.missions.length,samples:rows.length,spans:Object.values(d.profile.chains).reduce((n,x)=>n+x.spans.length,0)}
         }""")
        )
    save("browser-" + src + ".json", evidence)
    p.close()


if __name__ == "__main__":
    seen = []
    fields = []
    errors = []
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        files = sys.argv[1:] or ["public", "vision", "motion", "field"]
        try:
            for source in files:
                if source == "public":
                    test(b, (TMP / "branch.html").as_uri(), source)
                else:
                    db = next(p for p in DBS if p.stem == source)
                    with service(db) as (url, _):
                        test(b, url + "/", source)
        finally:
            b.close()
            table("views", "来源 路由或页签 抽取项 字符数 可疑文本 累计错误", seen)
            if fields:
                table("render", "路由 控件 面板 名称 首行或当前值", fields)
            save("browser-errors.json", errors)
    print("views", len(seen), "render", len(fields), "errors", len(errors))
