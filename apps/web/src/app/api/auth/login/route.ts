import { randomBytes } from "crypto";
import { NextRequest, NextResponse } from "next/server";
import { API_BASE, backendHeaders, errorText } from "@/lib/backend";

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const { email, password, otp } = body;

    // 1. Authenticate against real backend
    const res = await fetch(`${API_BASE}/api/v1/auth/login`, {
      method: "POST",
      headers: backendHeaders(req),
      body: JSON.stringify({ email, password, otp: otp || null }),
    });

    const data = await res.json();

    // 2. Stop-Ship: NEVER fabricate tokens if backend fails. Return actual error.
    if (!res.ok) {
      return NextResponse.json(
        { error: errorText(data, "Authentication failed"), mfa_required: res.headers.get("X-MFA-Required") === "true" },
        { status: res.status }
      );
    }

    const { access_token, refresh_token, expires_in } = data;

    // 3. Derive user and role from /auth/me using the validated token
    let userProfile = null;
    try {
      const meRes = await fetch(`${API_BASE}/api/v1/auth/me`, {
        method: "GET",
        headers: backendHeaders(req, { Authorization: `Bearer ${access_token}` }),
      });
      if (meRes.ok) {
        userProfile = await meRes.json();
      }
    } catch {
      // Fallback if me endpoint is unreachable
    }

    const isSecure = req.nextUrl.protocol === "https:" || req.headers.get("x-forwarded-proto") === "https";

    const response = NextResponse.json({
      success: true,
      user: userProfile || { email },
    });

    // 4. Secure HttpOnly cookies for tokens
    response.cookies.set("access_token", access_token, {
      httpOnly: true,
      secure: isSecure,
      sameSite: "lax",
      maxAge: expires_in || 1800,
      path: "/",
    });

    response.cookies.set("refresh_token", refresh_token, {
      httpOnly: true,
      secure: isSecure,
      sameSite: "lax",
      maxAge: 7 * 24 * 60 * 60,
      path: "/",
    });

    response.cookies.set("csrf_token", randomBytes(32).toString("hex"), {
      httpOnly: false,
      secure: isSecure,
      sameSite: "lax",
      maxAge: 7 * 24 * 60 * 60,
      path: "/",
    });

    // 5. Purge unauthenticated/spoofable client cookies (user_role, user_email)
    response.cookies.set("user_email", "", {
      httpOnly: false,
      expires: new Date(0),
      path: "/",
    });

    response.cookies.set("user_role", "", {
      httpOnly: false,
      expires: new Date(0),
      path: "/",
    });

    return response;
  } catch (err: any) {
    return NextResponse.json(
      { error: err.message || "Internal server error" },
      { status: 500 }
    );
  }
}
