import Link from "next/link";
import Ask from "./ask";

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
      <header className="page-head">
        <h1>TieOut</h1>
        <p className="muted">
          Answers about Indian company filings, with every figure checked
          against its source.
        </p>
        {!healthy ? (
          <p className="health-note" data-testid="backend-unavailable">
            backend unavailable
          </p>
        ) : null}
        <p>
          <Link href="/alerts">Change alerts</Link>
        </p>
      </header>
      <Ask />
    </main>
  );
}
