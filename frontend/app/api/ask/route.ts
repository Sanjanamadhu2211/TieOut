export const dynamic = "force-dynamic";

function backendUrl() {
  return (process.env.BACKEND_URL ?? "http://localhost:8000").replace(
    /\/$/,
    "",
  );
}

export async function POST(request: Request) {
  let upstream: Response;

  try {
    upstream = await fetch(`${backendUrl()}/ask`, {
      method: "POST",
      headers: {
        "Content-Type":
          request.headers.get("content-type") ?? "application/json",
        Accept: request.headers.get("accept") ?? "text/event-stream",
      },
      body: await request.text(),
      cache: "no-store",
    });
  } catch {
    return Response.json({ error: "backend_unavailable" }, { status: 502 });
  }

  const headers = new Headers();
  const contentType = upstream.headers.get("content-type");
  if (contentType) headers.set("Content-Type", contentType);
  const retryAfter = upstream.headers.get("retry-after");
  if (retryAfter) headers.set("Retry-After", retryAfter);
  // Keep SSE unbuffered through any proxy in between.
  headers.set("Cache-Control", "no-cache");
  headers.set("X-Accel-Buffering", "no");

  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers,
  });
}
