export async function api(endpoint, params = {}, signal) {
  const url = new URL("/api/" + endpoint, location.origin);
  for (const [key, value] of Object.entries(params)) {
    if (value !== "" && value != null) url.searchParams.set(key, value);
  }
  const response = await fetch(url, { signal, cache: "no-store" });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw Error(error.error || response.statusText);
  }
  return response.json();
}
