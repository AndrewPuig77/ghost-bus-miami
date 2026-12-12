import { useEffect, useState } from "react";

import { delayText, fetchRouteReport, type RouteReport } from "../api";
import { GradeBadge } from "./GradeBadge";

function pct(value: number | null | undefined): string {
  return value == null ? "–" : `${Math.round(value)}%`;
}

/** The selected route's report card: grade, rates, and on-time by day. */
export function RouteReportCard({ routeId }: { routeId: string }) {
  const [report, setReport] = useState<RouteReport | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setReport(null);
    setFailed(false);
    const controller = new AbortController();
    fetchRouteReport(routeId, controller.signal)
      .then(setReport)
      .catch((err: unknown) => {
        if (err instanceof DOMException) return; // aborted: the route changed
        console.warn(err);
        setFailed(true);
      });
    return () => controller.abort();
  }, [routeId]);

  if (failed) {
    return <p className="note note--error">Couldn't load this route's report card.</p>;
  }
  if (!report) return <p className="today__empty">Loading report card…</p>;
  if (!report.judged) {
    return <p className="today__empty">No finished trips checked on this route yet.</p>;
  }

  return (
    <div className="report">
      <div className="report__head">
        <GradeBadge grade={report.grade} size="large" />
        <p className="today__meta">
          {report.judged.toLocaleString()} trips over {report.days} day
          {report.days === 1 ? "" : "s"}
          <br />
          Typical delay: {report.typical_delay_s == null ? "–" : delayText(report.typical_delay_s)}
        </p>
      </div>
      <dl className="stats">
        <div>
          <dt>Showed up</dt>
          <dd>{pct(report.showed_up_pct)}</dd>
        </div>
        <div className="stats--bad">
          <dt>Ghost</dt>
          <dd>{pct(report.ghost_pct)}</dd>
        </div>
        <div>
          <dt>Canceled</dt>
          <dd>{pct(report.canceled_pct)}</dd>
        </div>
        <div>
          <dt>On time</dt>
          <dd>{pct(report.on_time_pct)}</dd>
        </div>
      </dl>
      {report.bunching_per_100_trips != null && report.bunching_per_100_trips > 0 && (
        <p className="today__meta">
          Buses bunched together {Math.round(report.bunching_per_100_trips)} times per 100 trips
        </p>
      )}
      {report.by_hour.length > 1 && (
        <>
          <span className="field__label">On time by hour</span>
          <div className="bars" role="img" aria-label="Share of stops reached on time, by hour">
            {report.by_hour.map((h) => (
              <div
                key={h.hour}
                className="bars__bar"
                title={`${h.hour}:00 · ${pct(h.on_time_pct)} on time · ${h.judged} trips`}
              >
                <span style={{ height: `${Math.max(h.on_time_pct ?? 0, 2)}%` }} />
                <small>{h.hour}</small>
              </div>
            ))}
          </div>
        </>
      )}
      {report.grade == null && (
        <p className="today__meta">A grade needs at least 20 checked trips.</p>
      )}
    </div>
  );
}
