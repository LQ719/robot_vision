import { el, button, set, drawer, copy } from "./ui.js";
const cell = (v) => (v !== null && typeof v === "object" ? v : { text: v });
const collator = new Intl.Collator("zh-CN", { numeric: true });
function sortValue(v) {
  return typeof v === "string" && /^-?[0-9][0-9,]*(?:\.\d+)?%?$/.test(v)
    ? Number(v.replace(/[%,]/g, ""))
    : v;
}
function order(a, b) {
  const left = sortValue(a),
    right = sortValue(b);
  return typeof left === "number" && typeof right === "number"
    ? left - right
    : collator.compare(String(a), String(b));
}
export function table(
  parent,
  headers,
  {
    search = false,
    limit = 12,
    empty = "当前范围暂无记录",
    key = (r) => String(cell(r[0]).text),
    initialSort = null,
  } = {},
) {
  const tool = el("div", "table-tools"),
    wrap = el("div", "scroller"),
    t = el("table"),
    head = t.createTHead().insertRow(),
    body = t.createTBody(),
    msg = el("p", "note", empty),
    foot = el("div", "pager"),
    count = el("span", "meta");
  const query = el("input");
  query.type = "search";
  query.placeholder = "搜索表格";
  query.setAttribute(
    "aria-label",
    search === true ? "搜索表格" : search || "搜索",
  );
  const cache = new Map();
  let source = [],
    page = 0,
    sort = initialSort,
    sign = -1;
  const prev = button("上一页", () => {
      page--;
      draw();
    }),
    next = button("下一页", () => {
      page++;
      draw();
    });
  foot.append(count, prev, next);
  if (search) {
    tool.append(query);
    parent.append(tool);
    query.oninput = () => {
      page = 0;
      draw();
    };
  }
  const titles = headers.map((title, j) => {
    const th = el("th"),
      b = button(
        title,
        () => {
          sign = sort === j ? -sign : 1;
          sort = j;
          page = 0;
          draw();
        },
        "th-sort",
      );
    th.scope = "col";
    th.append(b);
    head.append(th);
    return th;
  });
  wrap.append(t);
  parent.append(wrap, msg, foot);
  function content(td, v) {
    const c = cell(v),
      label = String(c.text ?? "—"),
      type = c.action
        ? "action"
        : c.tone
          ? "badge"
          : Number.isFinite(c.pct)
            ? "meter"
            : "plain";
    if (td.dataset.type !== type) {
      const n = el(
        type === "action" ? "button" : "span",
        type === "action" ? "link" : type === "badge" ? "tag" : "cell-text",
      );
      if (type === "action") n.onclick = () => td.action?.();
      td.replaceChildren(n);
      if (type === "meter") td.append(el("progress"));
      td.dataset.type = type;
    }
    if (c.help && td.lastChild !== c.help) {
      td.querySelector(".metric-help")?.remove();
      td.append(c.help);
    }
    td.action = c.action;
    if (label.length > 24 && type !== "action") td.tabIndex = 0;
    else td.removeAttribute("tabindex");
    const n = td.firstElementChild;
    set(n, label);
    td.title = String(c.title ?? label);
    if (type === "badge") n.className = "tag " + c.tone;
    if (type === "meter") {
      td.lastChild.max = Math.max(1, c.max || 100);
      td.lastChild.value = c.pct;
    }
  }
  function draw() {
    let rows = source;
    if (search && query.value) {
      const q = query.value.trim().toLowerCase();
      rows = rows.filter((r) =>
        r.some((v) =>
          String(cell(v).text ?? "")
            .toLowerCase()
            .includes(q),
        ),
      );
    }
    if (sort !== null)
      rows = [...rows].sort((a, b) => {
        const x = cell(a[sort]),
          y = cell(b[sort]);
        return sign * order(x.sort ?? x.text ?? "", y.sort ?? y.text ?? "");
      });
    titles.forEach((th, i) => {
      if (sort === i)
        th.setAttribute("aria-sort", sign === 1 ? "ascending" : "descending");
      else th.removeAttribute("aria-sort");
    });
    page = Math.max(0, Math.min(page, Math.ceil(rows.length / limit) - 1));
    const visible = rows.slice(page * limit, (page + 1) * limit),
      keys = new Set();
    visible.forEach((r, i) => {
      let id = key(r);
      if (keys.has(id)) id += "#" + i;
      keys.add(id);
      let tr = cache.get(id);
      if (!tr) {
        tr = el("tr");
        r.forEach(() => tr.insertCell());
        cache.set(id, tr);
      }
      r.forEach((v, j) => content(tr.cells[j], v));
      if (body.children[i] !== tr)
        body.insertBefore(tr, body.children[i] || null);
    });
    for (const [id, tr] of cache)
      if (!keys.has(id)) {
        tr.remove();
        cache.delete(id);
      }
    msg.hidden = rows.length > 0;
    wrap.hidden = !rows.length;
    foot.hidden = rows.length <= limit;
    prev.disabled = page === 0;
    next.disabled = (page + 1) * limit >= rows.length;
    set(
      count,
      page +
        1 +
        " / " +
        Math.ceil(rows.length / limit) +
        " 页 · " +
        rows.length +
        " 条",
    );
  }
  function inspect(td) {
    if (!td?.title) return;
    drawer("字段详情", (n) => {
      n.append(
        el("pre", "", td.title),
        button("复制", () => copy(td.title)),
      );
    });
  }
  wrap.ondblclick = (e) => inspect(e.target.closest("td"));
  wrap.onkeydown = (e) => {
    if (e.key === "Enter" && e.target.matches("td[tabindex]")) {
      e.preventDefault();
      inspect(e.target);
    }
  };
  return (rows) => {
    source = rows;
    draw();
  };
}
