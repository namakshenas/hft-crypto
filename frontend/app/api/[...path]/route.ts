// Same-origin proxy to the FastAPI backends: /api/* -> <backend of the chosen simulation>/api/*.
// Every simulation is a backend of its own (lib/sim.ts); the login (/api/auth/*) always goes to
// the first one, and its session cookie is valid on all of them (same SESSION_SECRET).
// Streams responses (needed for the SSE feed) and passes cookies both ways.
import type { NextRequest } from "next/server";
import { SIM_COOKIE, SIM_HEADER, backendFor } from "@/lib/sim";

export const dynamic = "force-dynamic";

const PASS_REQUEST = ["cookie", "content-type", "accept", "user-agent", "last-event-id"];
const DROP_RESPONSE = new Set(["content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie"]);

async function handle(request: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const sim = path[0] === "auth" ? "default" : request.headers.get(SIM_HEADER) ?? request.cookies.get(SIM_COOKIE)?.value;
  const backend = backendFor(sim);
  // 409: the cookie names a simulation this server does not run; the page goes back to the picker.
  if (!backend) return Response.json({ detail: "Unknown simulation" }, { status: 409 });
  const target = new URL(`/api/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`, backend);

  const headers = new Headers();
  for (const name of PASS_REQUEST) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const forwardedFor = request.headers.get("x-forwarded-for");
  if (forwardedFor) headers.set("x-forwarded-for", forwardedFor);
  headers.set(
    "x-forwarded-proto",
    request.headers.get("x-forwarded-proto") ?? request.nextUrl.protocol.replace(":", ""),
  );

  const init: RequestInit = { method: request.method, headers, redirect: "manual", cache: "no-store", signal: request.signal };
  if (request.method !== "GET" && request.method !== "HEAD") {
    init.body = await request.arrayBuffer();
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch {
    return Response.json({ detail: "Backend unavailable" }, { status: 502 });
  }

  const out = new Headers();
  upstream.headers.forEach((value, key) => {
    if (!DROP_RESPONSE.has(key.toLowerCase())) out.set(key, value);
  });
  for (const cookie of upstream.headers.getSetCookie()) out.append("set-cookie", cookie);
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export { handle as GET, handle as POST, handle as PUT, handle as PATCH, handle as DELETE };
