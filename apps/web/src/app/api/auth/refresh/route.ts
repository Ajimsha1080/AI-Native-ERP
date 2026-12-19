import { randomBytes } from "crypto";
import { NextRequest, NextResponse } from "next/server";
import { API_BASE, backendHeaders } from "@/lib/backend";

export async function POST(req: NextRequest) {
  try {
    const csrfCookie = req.cookies.get("csrf_token")?.value;
    const csrfHeader = req.headers.get("x-csrf-token");
    if (csrfCookie && csrfCookie !== csrfHeader) {
      return NextResponse.json({ error: "CSRF validation failed" }, { status: 403 });
    }
    const refreshToken = req.cookies.get("refresh_token")?.value;

    if (!refreshToken) {
      return NextResponse.json(
        { error: "No refresh token provided" },
        { status: 401 }
      );
    }

    const res = await fetch(`${API_BASE}/api/v1/auth/refresh`, {
      method: "POST",
      headers: backendHeaders(req),
      body: JSON.stringify({ refresh_token: refreshToken }),
    });

    const data = await res.json();

    if (!res.ok) {
      const response = NextResponse.json(
        { error: "Refresh failed" },
        { status: 401 }
      );
      response.cookies.set("access_token", "", { expires: new Date(0), path: "/" });
      response.cookies.set("refresh_token", "", { expires: new Date(0), path: "/" });
      return response;
    }

    const { access_token, refresh_token: new_refresh_token, expires_in } = data;
    const isSecure = req.nextUrl.protocol === "https:" || req.headers.get("x-forwarded-proto") === "https";

    const response = NextResponse.json({
      success: true,
    });

    response.cookies.set("access_token", access_token, {
      httpOnly: true,
      secure: isSecure,
      sameSite: "lax",
      maxAge: expires_in || 1800,
      path: "/",
    });

    if (new_refresh_token) {
      response.cookies.set("refresh_token", new_refresh_token, {
        httpOnly: true,
        secure: isSecure,
        sameSite: "lax",
        maxAge: 7 * 24 * 60 * 60,
        path: "/",
      });
    }

    if (!csrfCookie) {
      response.cookies.set("csrf_token", randomBytes(32).toString("hex"), {
        httpOnly: false,
        secure: isSecure,
        sameSite: "lax",
        maxAge: 7 * 24 * 60 * 60,
        path: "/",
      });
    }

    return response;
  } catch (err: any) {
    return NextResponse.json(
      { error: err.message || "Refresh error" },
      { status: 500 }
    );
  }
}
