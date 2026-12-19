import { randomBytes } from "crypto";
import { NextRequest, NextResponse } from "next/server";
import { API_BASE, backendHeaders } from "@/lib/backend";

export async function GET(req: NextRequest) {
  const accessToken = req.cookies.get("access_token")?.value;

  if (!accessToken) {
    return NextResponse.json(
      { authenticated: false, user: null },
      { status: 401 }
    );
  }

  try {
    const res = await fetch(`${API_BASE}/api/v1/auth/me`, {
      method: "GET",
      headers: backendHeaders(req, { Authorization: `Bearer ${accessToken}` }),
    });

    if (!res.ok) {
      return NextResponse.json(
        { authenticated: false, user: null },
        { status: 401 }
      );
    }

    const userData = await res.json();
    const response = NextResponse.json({
      authenticated: true,
      user: userData,
    });
    if (!req.cookies.get("csrf_token")?.value) {
      response.cookies.set("csrf_token", randomBytes(32).toString("hex"), {
        httpOnly: false,
        secure: req.nextUrl.protocol === "https:" || req.headers.get("x-forwarded-proto") === "https",
        sameSite: "lax",
        maxAge: 7 * 24 * 60 * 60,
        path: "/",
      });
    }
    return response;
  } catch (err: any) {
    return NextResponse.json(
      { authenticated: false, user: null, error: err.message || "Failed to fetch user session" },
      { status: 500 }
    );
  }
}
