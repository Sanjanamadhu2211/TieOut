async function isBackendHealthy() {
  const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

  try {
    const response = await fetch(`${backendUrl}/healthz`, {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    if (!response.ok) return false;

    const body: { status?: unknown } = await response.json();
    return body.status === "ok";
  } catch {
    return false;
  }
}

export default async function Home() {
  const healthy = await isBackendHealthy();

  return (
    <main className="page">
      <h1>TieOut</h1>
      <p>{healthy ? "Backend: ok" : "backend unavailable"}</p>
    </main>
  );
}
