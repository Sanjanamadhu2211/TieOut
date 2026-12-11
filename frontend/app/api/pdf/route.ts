import type { NextRequest } from "next/server";

export const dynamic = "force-dynamic";

function backendUrl() {
  return (process.env.BACKEND_URL ?? "http://localhost:8000").replace(
    /\/$/,
    "",
  );
}

export async function GET(request: NextRequest) {
  const source = request.nextUrl.searchParams.get("source");
  if (!source) {
    return Response.json({ error: "missing_source" }, { status: 400 });
  }

  let upstream: Response;

  const requestHeaders = new Headers();
  const range = request.headers.get("range");
  if (range) requestHeaders.set("Range", range);

  try {
    upstream = await fetch(
      `${backendUrl()}/pdf?source=${encodeURIComponent(source)}`,
      { cache: "no-store", headers: requestHeaders },
    );
  } catch {
    return Response.json({ error: "backend_unavailable" }, { status: 502 });
  }

  const headers = new Headers();
  for (const name of [
    "Content-Type",
    "Content-Length",
    "Content-Range",
    "Accept-Ranges",
    "Retry-After",
  ]) {
    const value = upstream.headers.get(name);
    if (value) headers.set(name, value);
  }
  headers.set("Cache-Control", "no-cache");

  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers,
  });
}
