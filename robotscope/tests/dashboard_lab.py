"""Verify saved runs against raw rows via the same read-only API used by Chromium."""

import json
from pathlib import Path
import math
import sys
from dashboard_archive import service, ROOT, expect, sync_playwright
from dashboard_v3 import navigate


def check(db, folder):
    with service(db, lab_root=folder) as url, sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1600, "height": 1000})
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.goto(url)
        expect(p.locator("nav details")).to_have_count(5)
        navigate(p, "experiments")
        data = p.request.get(url + "/api/lab").json()
        assert len({r["kind"] for r in data}) == 11
        assert p.request.get(url + "/api/lab", params={"id": "../config/agent.json"}).status == 400
        for entry in data:
            doc = p.request.get(url + "/api/lab", params={"id": entry["id"]}).json()
            assert doc == json.loads((folder / entry["id"]).read_text())
            for g in doc["groups"]:
                values = sorted(m["ms"] for m in g["raw"] if m["ms"] is not None)
                assert g["stats"]["n"] == len(values)
                assert g["stats"]["percentiles"]["95"] == values[math.ceil(0.95 * len(values)) - 1]
        expect(p.locator(".lab canvas")).to_be_visible()
        pick = p.get_by_label("实验归档", exact=True)
        for name in ("queue", "sampling", "backend"):
            entry = next(r for r in data if r["kind"] == name)
            pick.select_option(entry["id"])
            doc = json.loads((folder / entry["id"]).read_text())
            expect(p.locator(".lab table")).to_contain_text(doc["groups"][0]["name"])
            expect(p.locator(".lab canvas")).to_be_visible()
        with p.expect_download() as dl:
            p.locator(".lab").get_by_text("导出中文实验报告").click()
        report = json.loads(dl.value.path().read_text())
        assert report["原始记录"] == doc and report["实验名称"] == doc["title"]
        expect(p.locator(".lab table")).to_contain_text("丢帧率")
        expect(p.locator(".lab table")).to_contain_text("峰值常驻内存")
        assert not errors, errors
        assert p.evaluate("document.body.scrollWidth<=innerWidth")
        p.evaluate("window.scrollTo(0,0)")
        p.screenshot(path=ROOT / "docs/screenshots/lab.png")
        b.close()
    print("11 experiment types passed raw counts, P95, API, selection and Chinese download")


if __name__ == "__main__":
    check(Path(sys.argv[1]), Path(sys.argv[2]))
