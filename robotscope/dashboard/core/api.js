export async function api(endpoint, params = {}, signal) {
  const url = new URL("/api/" + endpoint, location.origin);
  for (const [key, value] of Object.entries(params)) {
    if (value !== "" && value != null) url.searchParams.set(key, value);
  }
  const response = await fetch(url, { signal, cache: "no-store" }).catch(e=>{
    if(e.name==="AbortError") throw e;
    throw Error("无法连接监控服务，请检查服务状态和网络。");
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw Error("请求失败（HTTP "+response.status+"）"+(error.error || "请核对查询条件与数据权限"));
  }
  return response.json();
}

// One immutable catalogue per short inspection burst. Never cache telemetry.
let experiments,
  expires = 0;
export function experimentCatalog() {
  if (!experiments || performance.now() >= expires) {
    expires = performance.now() + 15000;
    experiments = api("experiments").catch((error) => {
      experiments = null;
      throw error;
    });
  }
  return experiments;
}
