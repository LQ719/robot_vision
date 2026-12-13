"""Isolated measured sleeps exercise trigger, persistence, recovery and drill-down."""

import json
from pathlib import Path
import time
import tempfile
from dashboard_profile_live import run, new_id, navigate, expect


def check(p, url, pub):
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(url)
    expect(p.locator("#device option").last).to_contain_text("browser-fixture", timeout=11000)
    traces = []
    for i in range(6):
        traces.append(new_id())
        with pub.span(traces[-1], "vision", "queue_wait", i, attrs={"run": "browser-test"}):
            if i < 4:
                time.sleep(0.018)
        time.sleep(0.16)
    p.wait_for_timeout(1600)
    scope = p.evaluate("""async()=>{const {scope}=await import("/core/store.js");return scope()}""")
    minutes = p.request.get(url + "/api/trace-minutes", params=scope).json()
    assert sum(g["n"] for g in minutes) == len(traces)
    assert not p.request.get(
        url + "/api/trace-minutes", params=dict(scope, instance="other")
    ).json()
    events = p.request.get(url + "/api/events", params=scope).json()
    selected = [x for x in events if x["type"] in ("queue_wait_high", "latency_recovered")]
    assert len(selected) == 2 and selected[-1]["trace_id"] == traces[1], selected
    hits = p.request.get(url + "/api/incidents", params=scope).json()
    assert len(hits) == 1, hits
    cfg = {**scope, "id": hits[0]["incident_id"]}
    case = p.request.get(url + "/api/incident", params=cfg).json()
    assert any(r["kind"] == "sample" for r in case["records"])
    assert any(e.get("trace_id") == traces[1] for r in case["records"] for e in r["events"])
    p.evaluate(
        """async id=>{const {S}=await import("/core/store.js"); S.openIncident=id}""", cfg["id"]
    )
    navigate(p, "incidents")
    p.get_by_role("button", name="关联链路 " + traces[1][-10:]).click()
    expect(p.locator(".waterfall")).to_contain_text(traces[1], timeout=9000)
    p.get_by_role("button", name="查看故障黑匣子").click()
    expect(p.locator("#view")).to_contain_text("故障窗口 · " + cfg["id"][:12])
    assert not errors, errors
    print("one incident, one recovery, same trace through both directions")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "test.json"
        f.write_text(
            json.dumps(
                {
                    "detail_every": 10000,
                    "rules": {"queue_wait_high": {"threshold": 10, "consecutive": 2}},
                }
            )
        )
        run(check, f)
