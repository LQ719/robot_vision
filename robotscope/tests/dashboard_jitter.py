"""Apply a test-only symmetric tolerance to measured control cycles on a read-only copy."""

import json
import sys
import tempfile
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
from dashboard_archive import service
from dashboard_latency import navigate, profile, tab


def check(db):
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        # Test fixture only. The normal configuration has no default jitter budget.
        policy = Path(tmp) / "override.json"
        limit = 0.01
        policy.write_text(json.dumps({"budgets_ms": {"control.jitter_ms": limit}}))
        with service(db, latency_config=policy) as url:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.goto(url)
            navigate(page, "latency")
            tab(page, 4)
            page.get_by_label("分析指标", exact=True).select_option("control.jitter_ms")
            expect(page.locator(".profile-controls")).to_contain_text(
                "使用指定回放预算"
            )
            expect(
                page.locator('.profile-trend path[stroke-dasharray="6 4"]')
            ).to_have_count(2)
            d = profile(page, url, view="control", metric="control.jitter_ms")
            group = next(g for g in d["groups"] if g["id"] == d["group"])
            stats = group["stats"][d["metric"]]
            scope = page.evaluate(
                """async()=>{const {scope}=await import("/core/store.js");return scope()}"""
            )
            raw = page.request.get(
                url + "/api/traces",
                params={
                    **scope,
                    "process": group["process"],
                    "pipeline": "control",
                    "limit": 6000,
                },
            ).json()
            values = [
                s["attributes"]["jitter_ms"]
                for s in raw
                if s["stage"] == "execution"
                and s["attributes"].get("jitter_ms") is not None
            ]
            assert stats["n"] == len(values)
            assert len(d["points"]) <= 320
            assert {min(values), max(values)} <= {p["v"] for p in d["points"]}
            high = sum(abs(value) > limit for value in values)
            assert stats["deadline_miss_rate"] == high / stats["n"]
            page.get_by_label("异常筛选", exact=True).select_option("budget")
            hits = [p for p in d["tail"] if abs(p["v"]) > limit]
            assert any(p["v"] < 0 for p in hits)
            expect(page.locator(".tail-dot")).to_have_count(len(hits))
            hit = next(row for row in hits if row["v"] < 0)
            page.locator('.tail-dot[data-trace="' + hit["trace"] + '"]').first.click()
            expect(page.locator(".trace-focus")).to_contain_text(
                "所选序号 " + str(hit["seq"]) + "（超限）"
            )
            browser.close()
            print(
                "signed jitter, both budget lines, absolute rate and negative highlights passed",
                high,
                stats["n"],
            )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
