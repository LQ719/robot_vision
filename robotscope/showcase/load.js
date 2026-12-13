// Load once, including from a file:// attachment. No runtime dependency on a server or CDN.
(async function openReplay() {
  const packed = document.getElementById("replay-pack");
  try {
    const bytes = Uint8Array.from(atob(packed.textContent), (c) =>
      c.charCodeAt(0),
    );
    packed.remove();
    const source = new Blob([bytes])
      .stream()
      .pipeThrough(new DecompressionStream("gzip"));
    const [archive, modules] = await new Response(source).json();
    globalThis.robotScopeArchive = archive;
    const imports = {};
    for (const [name, code] of Object.entries(modules)) {
      imports[name] = URL.createObjectURL(
        new Blob([code], { type: "text/javascript" }),
      );
    }
    const map = document.createElement("script");
    map.type = "importmap";
    map.textContent = JSON.stringify({ imports });
    document.head.append(map);
    window.addEventListener("pagehide", (e) => {
      if (!e.persisted)
        for (const uri of Object.values(imports)) URL.revokeObjectURL(uri);
    });
    await import("rs/app.js");
  } catch (error) {
    document.getElementById("connection").textContent = "载入失败";
    document.getElementById("notice").textContent =
      "回放文件未能加载。请用新版 Chrome、Edge、Firefox 或 Safari 打开完整网页。";
    console.error(error);
  }
})();
