import { useEffect, useState } from "react";

import { fetchReportCards, tidyName, type ReportCards } from "../api";
import { GradeBadge } from "./GradeBadge";
import { RouteBadge } from "./RouteBadge";

const REFRESH_MS = 15 * 60 * 1000;

/** Every route's grade over the last 30 days, worst first. */
export function ReportCardList({ onSelectRoute }: { onSelectRoute: (id: string) => void }) {
  const [cards, setCards] = useState<ReportCards | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const load = () =>
      fetchReportCards(controller.signal)
        .then((c) => {
          setCards(c);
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

  if (!cards && failed) {
    return <p className="note note--error">Couldn't load report cards. Retrying soon.</p>;
  }
  if (!cards) return <p className="today__empty">Loading report cards…</p>;
  if (cards.routes.length === 0) {
    return <p className="today__empty">Report cards appear once trips have been checked.</p>;
  }
  return (
    <>
      <p className="today__meta">
        Last {cards.days} days. Grade = average of trips that showed up and stops on time.
      </p>
      <ul className="ranking ranking--scroll">
        {cards.routes.map((c) => (
          <li key={c.route_id}>
            <button type="button" onClick={() => onSelectRoute(c.route_id)}>
              <GradeBadge grade={c.grade} />
              <RouteBadge route={c} />
              <span className="ranking__name">{c.long_name ? tidyName(c.long_name) : ""}</span>
              <span className="ranking__value" title="Trips that showed up">
                {c.showed_up_pct == null ? "" : `${Math.round(c.showed_up_pct)}%`}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}
