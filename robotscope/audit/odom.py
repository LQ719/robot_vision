"""Isolated synthetic timeout. Does not publish ROS messages or change any database."""

import sys
from types import SimpleNamespace as NS

from base import DB, ROOT, save
from playwright.sync_api import expect, sync_playwright
from service import service


def main():
    sys.path.insert(0, str(ROOT / "adapters/ros2"))
    from adapter import Observer

    probe = Observer(2)
    probe.watched["/odom"] = 1
    probe.accept(
        "/odom",
        NS(
            header=NS(frame_id="odom"),
            pose=NS(pose=NS(position=NS(x=1.0, y=2.0))),
            twist=NS(twist=NS(linear=NS(x=0.125), angular=NS(z=-0.25))),
        ),
        1,
    )
    fixture = probe.snapshot(6)
    rate = fixture["rates"]["/odom"]
    assert rate["timeout"]
    with service(DB / "vision.sqlite") as (url, _), sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page()

        def alter(route):
            reply = route.fetch()
            v = reply.json()
            for r in v["records"]:
                ros = r["data"].setdefault("ros", {})
                ros.update(
                    available=True, values=fixture["values"], rates=fixture["rates"]
                )
            route.fulfill(response=reply, json=v)

        p.route("**/api/window*", alter)
        p.goto(url + "/#robot")
        p.locator("[role=tab][data-tab=nav]").first.click()
        expect(p.locator("#view")).to_contain_text("里程计与停车反馈")
        card = p.locator(".panel").filter(has_text="里程计与停车反馈").last
        save(
            "odom.json",
            dict(
                fixture=True,
                timeout=rate["timeout"],
                age_s=rate["age_s"],
                ros=fixture["values"]["/odom"],
                DOM=card.inner_text()[:350],
            ),
        )
        b.close()


if __name__ == "__main__":
    main()
