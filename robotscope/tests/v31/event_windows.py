"""Compare both archived execution-time axes using SQLite requests and actual browser JS."""

import sys

from board_check import ROOT, WORK, read, table

# isort: split
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(ROOT / "server"))
import profiler


def main():
    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for case, path, html in [
            ("legacy", WORK / "tests/vision.sqlite", "legacy/index.html"),
            ("public", ROOT / "data/v3.1-private/vision.sqlite", "index.html"),
        ]:
            page = browser.new_page()
            page.goto((ROOT / "build-showcase-v31" / html).as_uri(), timeout=40000)
            page.wait_for_selector(".portfolio-trace", timeout=20000)
            with read(path) as c:
                scope = dict(c.execute("select session,device,instance from devices").fetchone())
                times = [
                    r[0] / 1e6 for r in c.execute("select start_ns from spans order by start_ns")
                ]
                for lower, upper in [
                    (0, -1),
                    (11, 68),
                    (1, 1),
                    (75, 81),
                    (90, 103),
                    (170, 197),
                    (5, 120),
                    (-1, -1),
                    (0, 7),
                    (10, -20),
                    (7, 7),
                    (3, 18),
                ]:
                    for view in ["vision", "ros"]:
                        args = dict(
                            **scope,
                            axis="event",
                            view=view,
                            event_from=times[lower],
                            event_to=times[upper],
                            context="resource",
                        )
                        online = profiler.profile(c, args)
                        offline = page.evaluate(
                            "async q=>await (await import('rs/core/api.js')).api('profile',q)",
                            args,
                        )
                        errors = [
                            k for k in online if k != "lanes" and online[k] != offline.get(k)
                        ]
                        results.append(
                            [
                                case,
                                view,
                                times[lower],
                                times[upper],
                                len(online.get("points", [])),
                                ",".join(errors) or "相符",
                            ]
                        )
                        if errors and not any(x[-1] != "相符" for x in results[:-1]):
                            for name in errors[:4]:
                                print(name, str(online[name])[:180], str(offline.get(name))[:180])
            page.close()
        browser.close()
    table("event-windows", "归档 链路 起点ms 终点ms 点数 差异", results)
    failures = [x for x in results if x[-1] != "相符"]
    print("event windows", len(results), "mismatches", len(failures))
    assert not failures, failures[:3]


if __name__ == "__main__":
    main()
