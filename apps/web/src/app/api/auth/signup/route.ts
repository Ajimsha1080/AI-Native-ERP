import { randomBytes } from "crypto";
import { NextRequest, NextResponse } from "next/server";
import { API_BASE, backendHeaders, errorText } from "@/lib/backend";

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const { email, password, organization_name, first_name, last_name } = body;

    const registerRes = await fetch(`${API_BASE}/api/v1/auth/register`, {
      method: "POST",
      headers: backendHeaders(req),
      body: JSON.stringify({
        email,
        password,
        organization_name: organization_name || "My Organization",
        first_name: first_name || "Admin",
        last_name: last_name || "User",
      }),
    });

    const regData = await registerRes.json();

    if (!registerRes.ok) {
      return NextResponse.json(
        { error: errorText(regData, "Registration failed") },
        { status: registerRes.status }
      );
    }

    // Auto-login on success
    const loginRes = await fetch(`${API_BASE}/api/v1/auth/login`, {
      method: "POST",
      headers: backendHeaders(req),
      body: JSON.stringify({ email, password }),
    });

    const loginData = await loginRes.json();

    if (!loginRes.ok) {
      return NextResponse.json({
        success: true,
        message: "Account created. Please log in.",
        requires_login: true,
      });
    }

    const { access_token, refresh_token, expires_in } = loginData;
    const isSecure = req.nextUrl.protocol === "https:" || req.headers.get("x-forwarded-proto") === "https";

    const response = NextResponse.json({
      success: true,
      user: { email, organization_id: regData.organization_id },
    });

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

    return response;
  } catch (err: any) {
    return NextResponse.json(
      { error: err.message || "Internal server error" },
      { status: 500 }
    );
  }
}
