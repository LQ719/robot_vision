// Run from robotscope with Node. Prefer the locally installed Prettier parser.
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const parser = fs.existsSync("build-tools/prettier/package/plugins/acorn.mjs")
  ? (
      await import(
        path.resolve("build-tools/prettier/package/plugins/acorn.mjs")
      )
    ).default.parsers.acorn
  : {
      parse: (s) =>
        require("acorn").parse(s, {
          ecmaVersion: "latest",
          sourceType: "module",
          locations: true,
        }),
    };
const walk = (d) =>
  fs
    .readdirSync(d, { withFileTypes: true })
    .flatMap((e) =>
      e.isDirectory() ? walk(d + "/" + e.name) : [d + "/" + e.name],
    );
let rows = [],
  patterns = [];
for (const file of [...walk("dashboard"), ...walk("showcase")]
  .filter((f) => f.endsWith(".js"))
  .sort()) {
  const code = fs.readFileSync(file, "utf8");
  const src = (n) => code.slice(n.start, n.end).replace(/\s+/g, " ").trim();
  const put = (n, kind, label, expr) =>
    rows.push([file, n.loc.start.line, n.loc.start.column, kind, label, expr]);
  function visit(n, par) {
    if (!n?.type) return;
    const { type } = n;
    const emit = (kind, name) => put(n, kind, name, src(n));
    if (type === "CallExpression") {
      const call = src(n.callee),
        arg = n.arguments;
      if (
        ["table", "cards"].includes(call) &&
        arg[1]?.type === "ArrayExpression"
      ) {
        for (const it of arg[1].elements.filter(Boolean)) {
          const c = call === "cards" ? it.elements?.[0] || it : it;
          put(c, call, c.value ?? src(c), src(it));
        }
      }
      if (
        [
          "fmt",
          "mib",
          "gib",
          "rate",
          "clock",
          "ts",
          "metric",
          "metricHelp",
          "exceeds",
          "scale",
          "duration",
          "percent",
          "line",
          "plot",
          "chart",
          "badge",
          "status",
          "point",
          "distribution",
          "sensor",
          "trend",
          "table",
          "cards",
          "kv",
          "raw",
          "panel",
          "note",
          "api",
          "counterRate",
          "set",
          "download",
          "saveJson",
          "draw",
          "options",
          "interpret",
          "valid",
          "el",
        ].includes(call)
      )
        emit("call", call);
    }
    if (
      type === "ArrayExpression" &&
      typeof n.elements[0]?.value === "string" &&
      n.elements.length >= 2 &&
      /[\u4e00-\u9fffA-Za-z]/.test(n.elements[0].value)
    )
      emit("tuple", n.elements[0].value);
    if (
      type === "MemberExpression" &&
      !(par?.type === "MemberExpression" && par.object === n) &&
      !n.computed &&
      par?.callee !== n &&
      !["style", "dataset", "prototype", "classList"].includes(n.property.name)
    )
      emit("field", n.property.name);
    if (
      type === "Literal" &&
      typeof n.value === "string" &&
      /[\u4e00-\u9fff]/.test(n.value)
    )
      put(n, "text", n.value, src(par));
    if (type === "TemplateLiteral") emit("template", src(n));
    if (
      type === "AssignmentExpression" &&
      /title|textContent|inner(Text|HTML)|\\.value/i.test(src(n.left))
    )
      emit("output", src(n.left));
    if (
      type === "LogicalExpression" ||
      type === "CallExpression" ||
      type === "ConditionalExpression" ||
      type === "BinaryExpression"
    ) {
      if (
        (type === "LogicalExpression" &&
          /^(0|100|1|false|["']—["'])$/.test(src(n.right))) ||
        (type === "CallExpression" &&
          /^(Math\.(abs|min|max|round)|Number|parse(Int|Float))$/.test(
            src(n.callee),
          )) ||
        (type === "ConditionalExpression" &&
          ["0", "100"].includes(src(n.alternate))) ||
        (type === "BinaryExpression" && ["/", "*"].includes(n.operator))
      )
        patterns.push([file, n.loc.start.line, src(n)]);
    }
    for (const x of Object.values(n))
      if (Array.isArray(x)) x.forEach((v) => visit(v, n));
      else if (x?.type) visit(x, n);
  }
  visit(parser.parse(code));
}
const tsv = (name, values) =>
  fs.writeFileSync(
    "docs/audit/" + name + ".tsv",
    values
      .map((line) =>
        line.map((s) => String(s).replace(/[\t\n\r]/g, " ")).join("\t"),
      )
      .join("\n") + "\n",
  );
tsv("sites", [
  ["文件", "行", "列", "种类", "名称", "上下文"],
  ...rows.map((r) => [...r.slice(0, 5), r[5].slice(0, 230)]),
]);
tsv("patterns", [
  ["文件", "行", "表达式"],
  ...patterns.map(([f, l, e]) => [f, l, e.slice(0, 220)]),
]);
console.log(rows.length, patterns.length);
