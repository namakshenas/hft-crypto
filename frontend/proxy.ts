import { NextResponse, type NextRequest } from "next/server";
import { COOKIE_NAME, verifySession } from "@/lib/session";

// Redirects visitors without a valid session to /login. The backend enforces auth on
// every /api route itself (401), so /api is not handled here.
export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const authed = verifySession(request.cookies.get(COOKIE_NAME)?.value, process.env.SESSION_SECRET);

  if (pathname === "/login") {
    return authed ? NextResponse.redirect(new URL("/", request.url)) : NextResponse.next();
  }
  if (!authed) {
    const url = new URL("/login", request.url);
    if (pathname !== "/") url.searchParams.set("next", pathname + search);
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!api/|_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|ico|webp)$).*)"],
};
