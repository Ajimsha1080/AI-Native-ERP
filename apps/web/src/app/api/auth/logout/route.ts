import { NextRequest, NextResponse } from "next/server";
import { API_BASE, backendHeaders } from "@/lib/backend";

export async function POST(req: NextRequest) {
  const csrfCookie = req.cookies.get("csrf_token")?.value;
  const csrfHeader = req.headers.get("x-csrf-token");
  if (csrfCookie && csrfCookie !== csrfHeader) {
    return NextResponse.json({ error: "CSRF validation failed" }, { status: 403 });
  }
  // End the session in the API as well; a copied token would stay valid otherwise
  const accessToken = req.cookies.get("access_token")?.value;
  const refreshToken = req.cookies.get("refresh_token")?.value;
  if (accessToken || refreshToken) {
    try {
      await fetch(`${API_BASE}/api/v1/auth/logout`, {
        method: "POST",
        headers: backendHeaders(req, accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
        body: JSON.stringify(refreshToken ? { refresh_token: refreshToken } : {}),
        signal: AbortSignal.timeout(5000),
      });
    } catch (err) {
      console.error("The API could not end the session:", err);
    }
  }

  const response = NextResponse.json({ success: true, message: "Logged out" });
  
  response.cookies.set("access_token", "", {
    httpOnly: true,
    expires: new Date(0),
    path: "/",
  });

  response.cookies.set("refresh_token", "", {
    httpOnly: true,
    expires: new Date(0),
    path: "/",
  });

  response.cookies.set("csrf_token", "", {
    httpOnly: false,
    expires: new Date(0),
    path: "/",
  });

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
}
