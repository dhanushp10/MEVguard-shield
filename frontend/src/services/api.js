import { API_URL } from "../config";

async function request(path, options) {
  let res;
  try {
    res = await fetch(`${API_URL}${path}`, { headers: { "Content-Type": "application/json" }, ...options });
  } catch {
    throw new Error(`The analysis API at ${API_URL} is not reachable. Start it with: uvicorn app.main:app --port 8000`);
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch { /* keep status text */ }
    throw new Error(`API ${res.status}: ${detail}`);
  }
  return res.json();
}

export const api = {
  families: () => request("/api/scenarios/families"),
  config: () => request("/api/config"),
  createScenario: (body) => request("/api/scenarios", { method: "POST", body: JSON.stringify(body) }),
  quote: (poolId, params) => request(`/api/pools/${encodeURIComponent(poolId)}/quote?${new URLSearchParams(params)}`),
  analyze: (body) => request("/api/analyze", { method: "POST", body: JSON.stringify(body) }),
  runExperiment: (body) => request("/api/experiments/run", { method: "POST", body: JSON.stringify(body) }),
  experiment: (id) => request(`/api/experiments/${encodeURIComponent(id)}`),
  metrics: (source = "live") => request(`/api/metrics?source=${source}`),
  plotUrl: (name) => `${API_URL}/api/results/plots/${name}`,
};
