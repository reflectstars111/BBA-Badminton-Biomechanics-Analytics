// This Worker owns only /api/v1/fast-parts/*. No object storage or video logging.
import { DurableObject } from "cloudflare:workers";

const ROOT = "/api/v1/fast-parts/";
const encoder = new TextEncoder();
const fail = (code = 503) => new Response(null, {
  status: code, headers: {"cache-control": "no-store", "retry-after": "2"}
});

async function allowed(request, key, path) {
  const value = request.headers.get("X-BBA-Permit") || "";
  const match = /^(\d{10})\.([a-f0-9]{64})$/.exec(value);
  if (!match || Number(match[1]) < Date.now() / 1000) return false;
  const hmac = await crypto.subtle.importKey("raw", encoder.encode(key),
    {name: "HMAC", hash: "SHA-256"}, false, ["verify"]);
  const signature = Uint8Array.from(match[2].match(/../g), h => parseInt(h, 16));
  return crypto.subtle.verify("HMAC", hmac, signature, encoder.encode(path + ":" + match[1]));
}

export default {
  async fetch(request, env) {
    if (!env.BBA_INGRESS_SECRET || env.BBA_INGRESS_SECRET.length < 32) return fail();
    const url = new URL(request.url);
    if (url.protocol !== "https:" || !url.pathname.startsWith(ROOT)) return fail(404);
    const path = url.pathname.slice(ROOT.length);
    if (path === "connect" && request.method === "GET") {
      if (request.headers.get("Upgrade")?.toLowerCase() !== "websocket" ||
          !(await allowed(request, env.BBA_INGRESS_SECRET, "connect"))) return fail(403);
    } else {
      const match = /^(u_[0-9a-f]{32})\/(\d{1,5})$/.exec(path);
      if (!match || request.method !== "PUT") return fail(404);
      const size = Number(request.headers.get("content-length"));
      if (size <= 0 || size > 1048576 ||
          request.headers.get("content-type") !== "application/octet-stream" ||
          !/^[a-f0-9]{64}$/.test(request.headers.get("x-part-sha256"))) return fail(422);
      if (!/^Bearer [\w-]{20,128}$/i.test(request.headers.get("authorization")) ||
          !(await allowed(request, env.BBA_INGRESS_SECRET, match[1]))) return fail(403);
    }
    const id = env.INGRESS.idFromName("gpu-1");
    const hub = env.INGRESS.get(id, {locationHint: "wnam"});
    return hub.fetch(request);
  }
};

export class Ingress extends DurableObject {
  pending = new Map();
  latency = new WeakMap();

  async fetch(request) {
    const path = new URL(request.url).pathname.slice(ROOT.length);
    if (path === "connect") {
      if (this.ctx.getWebSockets().length >= 32) return fail();
      const [client, server] = Object.values(new WebSocketPair());
      this.ctx.acceptWebSocket(server);
      return new Response(null, {status: 101, webSocket: client});
    }
    const [key, index] = path.split("/");
    const start = Date.now();
    const data = await request.arrayBuffer();
    const sent = Date.now();
    if (data.byteLength !== Number(request.headers.get("content-length"))) return fail(422);
    const lanes = this.ctx.getWebSockets().filter(ws => ws.readyState === 1 && !this.pending.has(ws));
    if (!lanes.length) return fail();
    // Prefer recently successful lanes. New connections get an initial trial.
    const ws = lanes.sort((a,b) => (this.latency.get(a) ?? 0) - (this.latency.get(b) ?? 0))[0];
    const id = crypto.randomUUID();
    return new Promise(resolve => {
      const timeout = setTimeout(() => this.disconnect(ws), 55000);
      this.pending.set(ws, {id, resolve, timeout, start, sent});
      try {
        ws.send(JSON.stringify({id, key, index, sha: request.headers.get("x-part-sha256"),
          authorization: request.headers.get("authorization")}));
        ws.send(data);
      } catch {
        this.disconnect(ws);
      }
    });
  }

  disconnect(ws) {
    const item = this.pending.get(ws);
    if (item) {
      clearTimeout(item.timeout);
      this.pending.delete(ws);
      item.resolve(fail());
    }
    try { ws.close(1011, "lane unavailable"); } catch {}
  }

  webSocketMessage(ws, message) {
    const item = this.pending.get(ws);
    try {
      const {id, status, body} = JSON.parse(message);
      if (!item || id !== item.id || typeof body !== "string" || body.length > 4096)
        throw new Error("Invalid receipt");
      const ms = Date.now() - item.sent;
      this.latency.set(ws, ms);
      const response = new Response(body, {status, headers: {
        "Content-Type": "application/json", "Cache-Control": "private, no-store",
        "X-BBA-Transport": "edge-v1",
        "Server-Timing": "input;dur=" + (item.sent-item.start) + ", origin;dur=" + ms
      }});
      clearTimeout(item.timeout);
      this.pending.delete(ws);
      item.resolve(response);
    } catch { this.disconnect(ws); }
  }

  webSocketClose(ws) { this.disconnect(ws); }
  webSocketError(ws) { this.disconnect(ws); }
}
