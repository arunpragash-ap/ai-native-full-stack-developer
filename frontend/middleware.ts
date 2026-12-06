import { NextResponse, type NextRequest } from "next/server";

// UX only: redirect signed-out users to /login. The API enforces every permission.
export function middleware(req: NextRequest) {
  const hasSession = req.cookies.has("access_token");
  const { pathname } = req.nextUrl;
  if (!hasSession && pathname !== "/login") {
    const url = req.nextUrl.clone();
    url.pathname = "/login";
    url.searchParams.set("next", pathname);
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico).*)"],
};
