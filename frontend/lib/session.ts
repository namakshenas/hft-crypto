// Verifies the backend's session cookie (same format as backend/app/auth.py):
//   base64url(json {"u", "exp"}) "." base64url(HMAC-SHA256(SESSION_SECRET, first part))
import { createHmac, timingSafeEqual } from "node:crypto";

export const COOKIE_NAME = "arb_session";

function b64url(buf: Buffer): string {
  return buf.toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function verifySession(token: string | undefined, secret: string | undefined): boolean {
  if (!token || !secret) return false;
  const parts = token.split(".");
  if (parts.length !== 2) return false;
  const [body, sig] = parts;
  const expected = b64url(createHmac("sha256", secret).update(body).digest());
  const a = Buffer.from(sig);
  const b = Buffer.from(expected);
  if (a.length !== b.length || !timingSafeEqual(a, b)) return false;
  try {
    const payload = JSON.parse(Buffer.from(body, "base64url").toString("utf8"));
    return typeof payload?.exp === "number" && payload.exp * 1000 > Date.now();
  } catch {
    return false;
  }
}
