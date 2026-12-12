import { useEffect, useState } from "react";

import { fetchToday, routeLabel, tidyName, type TodaySummary } from "../api";
import { RouteBadge } from "./RouteBadge";

const REFRESH_MS = 5 * 60 * 1000; // the detection job runs every 5 minutes

interface Props {
  onSelectRoute: (routeId: string) => void;
}

function pct(part: number, whole: number): string {
  return whole ? `${Math.round((100 * part) / whole)}%` : "–";
}

function dayLabel(isoDate: string): string {
  // Noon avoids the date shifting across time zones.
  return new Date(`${isoDate}T12:00:00`).toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
}

/** How buses actually did on the latest service day, from the detection job. */
export function TodayCard({ onSelectRoute }: Props) {
  const [today, setToday] = useState<TodaySummary | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const load = () =>
      fetchToday(controller.signal)
        .then((t) => {
          setToday(t);
          setFailed(false);
        })
        .catch((err: unknown) => {
          if (err instanceof DOMException) return; // aborted on unmount
          console.warn(err);
          setFailed(true);
        });
    load();
    const timer = window.setInterval(load, REFRESH_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, []);

  if (!today && failed) {
    return <p className="note note--error">Couldn't load results. Retrying in a few minutes.</p>;
  }
  if (!today) return <p className="today__empty">Loading results…</p>;
  if (!today.service_date || !today.trips) {
    return (
      <p className="today__empty">
        Reliability results appear once trips have finished and been checked.
      </p>
    );
  }

  const t = today.trips;
  const judged = t.completed + t.partial + t.canceled + t.ghost;
  const ran = t.completed + t.partial;

  return (
    <div className="today">
      <p className="today__meta">
        {dayLabel(today.service_date)} · {judged.toLocaleString()} finished trips checked
      </p>
      <dl className="stats">
        <div>
          <dt>Showed up</dt>
          <dd>{pct(ran, judged)}</dd>
        </div>
        <div className="stats--bad">
          <dt title="Scheduled, never canceled, never tracked">Ghost</dt>
          <dd>{pct(t.ghost, judged)}</dd>
        </div>
        <div>
          <dt>Canceled</dt>
          <dd>{pct(t.canceled, judged)}</dd>
        </div>
        <div>
          <dt title="Stops reached between 1 minute early and 5 minutes late">On time</dt>
          <dd>{today.on_time_pct == null ? "–" : `${Math.round(today.on_time_pct)}%`}</dd>
        </div>
      </dl>
      {today.bunching_events ? (
        <p className="today__meta">
          {today.bunching_events.toLocaleString()} times a bus caught up with the one ahead
        </p>
      ) : null}

      {today.worst_routes && today.worst_routes.length > 0 && (
        <>
          <span className="field__label">Most missed trips</span>
          <ul className="ranking">
            {today.worst_routes.map((r) => (
              <li key={r.route_id}>
                <button type="button" onClick={() => onSelectRoute(r.route_id)}>
                  <RouteBadge route={r} />
                  <span className="ranking__name">{r.long_name ? tidyName(r.long_name) : routeLabel(r)}</span>
                  <span className="ranking__value">
                    {r.ghost + r.canceled}/{r.trips}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
