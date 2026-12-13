"""V3 navigation assertions and repeated, real Chromium lifecycle check."""

import sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from dashboard_archive import service

PARENTS = dict(
    process="hardware",
    robot="network",
    map="exploration",
    plans="exploration",
    patrol="exploration",
    performance="experiments",
    training="experiments",
    collection="history",
    reports="history",
    events="incidents",
)


def navigate(page, tab):
    parent = PARENTS.get(tab, tab)
    page.locator(f'nav [data-tab="{parent}"]').click()
    expect(page.locator("nav [aria-current=page]")).to_have_attribute("data-tab", parent)
    if tab in PARENTS:
        b = page.locator(f'#sections [data-tab="{tab}"]')
        b.click()
        expect(b).to_have_attribute("aria-pressed", "true")
    expect(page).to_have_url(page.url.split("#")[0] + "#" + tab)


def check(db):
    with sync_playwright() as pw, service(db) as url:
        browser = pw.chromium.launch()
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script("""window.active=0; window.intervals=new Set();
        window.ResizeObserver=class extends ResizeObserver {
         observe(...args){if(!this.used){this.used=true;active++}return super.observe(...args)}
         disconnect(){if(this.used){this.used=false;active--}return super.disconnect()}
        };
        const set=window.setInterval,clear=window.clearInterval;
        window.setInterval=(...a)=>{const k=set(...a);intervals.add(k);return k};
        window.clearInterval=k=>{intervals.delete(k);clear(k)};""")
        page.goto(url + "#process")
        expect(page.locator("#sections [aria-pressed=true]")).to_have_attribute(
            "data-tab", "process"
        )
        expect(page.locator("nav details")).to_have_count(5)
        ids = page.locator("nav [data-tab]").evaluate_all("ns=>ns.map(n=>n.dataset.tab)")
        assert len(set(ids)) == 10
        levels = []
        for i in range(2):
            for key in [*ids, *PARENTS, "overview"]:
                page.evaluate("(t)=>location.hash=t", key)
                expect(page.locator("nav [aria-current=page]")).to_have_attribute(
                    "data-tab", PARENTS.get(key, key)
                )
                if key in PARENTS:
                    expect(page.locator("#sections [aria-pressed=true]")).to_have_attribute(
                        "data-tab", key
                    )
                page.wait_for_timeout(80)
                assert page.locator("#view").inner_text().strip(), key
            levels.append(page.evaluate("()=>[active,intervals.size]"))
        assert levels[0] == levels[1] and not errors, (levels, errors)
        browser.close()
        print("5 groups, 10 entries, all hashes twice", levels)


if __name__ == "__main__":
    check(Path(sys.argv[1]))
