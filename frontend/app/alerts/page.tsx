import Link from "next/link";

type Figure = {
  fact_id: number;
  period_end: string;
  value: string;
};

type AlertRow = {
  id: number;
  company: string;
  kind: "metric_jump" | "new_risk_text";
  metric: string | null;
  period: string;
  created_at: string;
  payload: {
    basis?: string;
    percent_change?: number;
    old?: Figure;
    new?: Figure;
    source?: string;
    page?: number | null;
    text?: string;
  };
};

async function loadAlerts(): Promise<AlertRow[] | null> {
  const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

  try {
    const response = await fetch(`${backendUrl}/alerts?limit=50`, {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    if (!response.ok) return null;

    const body: { alerts: AlertRow[] } = await response.json();
    return body.alerts;
  } catch {
    return null;
  }
}

export default async function AlertsPage() {
  const alerts = await loadAlerts();

  return (
    <main className="page">
      <header className="page-head">
        <h1>Change alerts</h1>
        <p className="muted">
          Large moves in a metric and new risk language, compared with the
          previous filing.
        </p>
        <p>
          <Link href="/">Back to questions</Link>
        </p>
      </header>

      {alerts === null ? (
        <p className="notice">Alerts are unavailable right now.</p>
      ) : alerts.length === 0 ? (
        <p className="muted">No alerts yet.</p>
      ) : (
        <ul className="alert-list">
          {alerts.map((alert) => (
            <li key={alert.id} className="answer">
              {alert.kind === "metric_jump" ? (
                <>
                  <p className="passage-head">
                    {alert.company} {alert.metric} for {alert.period}:{" "}
                    {alert.payload.percent_change}% ({alert.payload.basis})
                  </p>
                  <p className="muted">
                    Previous {alert.payload.old?.period_end}:{" "}
                    {alert.payload.old?.value}. Latest{" "}
                    {alert.payload.new?.period_end}: {alert.payload.new?.value}.
                  </p>
                </>
              ) : (
                <>
                  <p className="passage-head">
                    {alert.company} new risk language in {alert.payload.source}
                    {alert.payload.page ? `, page ${alert.payload.page}` : ""}
                  </p>
                  <p className="answer-text">{alert.payload.text}</p>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
