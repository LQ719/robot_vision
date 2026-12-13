"""Load the real waterfall module with the exact same trace API requests used in the UI."""

from base import DB, save
from playwright.sync_api import sync_playwright
from service import api, key, raw, service


def main():
    f = DB / "motion.sqlite"
    q = key(raw(f)[-1])
    with service(f) as (url, _), sync_playwright() as pw:
        groups = api(url, "profile", **q)["groups"]
        g = next(
            x
            for x in groups
            if x["pipeline"] == "control"
            and x["stats"]["control.execution_ms"]["n"] == 83
        )
        d = api(url, "profile", group=g["id"], metric="control.execution_ms", **q)
        b = pw.chromium.launch()
        page = b.new_page(viewport={"width": 1550, "height": 998})
        page.goto(url + "/#overview")
        page.wait_for_selector(".kpi strong")
        result = []
        for seq in (97, 154):
            x = next(x for x in d["points"] if x["seq"] == seq)
            v = api(
                url,
                "traces",
                **q,
                trace=x["trace"],
                span=x["span"],
                linked=1,
                evidence=1,
            )
            ref = api(url, "traces", **q, trace=d["normal"]["trace"], linked=1)
            text = page.evaluate(
                """async ([x,v,ref,d])=>{
                const {waterfall}=await import('/components/waterfall.js');
                const root=document.createElement('div');
                root.className='grid';document.body.append(root);
                waterfall(root,x,v,ref,d,{});
                const selected=[...root.querySelectorAll('tbody tr')].map(r=>r.innerText).filter(t=>t.includes('获取锁'));
                const facts=root.querySelector('.diagnosis .finding')?.innerText;
                root.remove();return {selected,facts};
            }""",
                [x, v, ref, d],
            )
            result.append(dict(seq=seq, normal=d["normal"]["seq"], **text))
        b.close()
        save("duplicate.json", result)


if __name__ == "__main__":
    main()
