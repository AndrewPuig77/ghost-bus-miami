import { useEffect, useState } from "react";

import { fetchReportCards, type ReportCards } from "../api";
import { GradeBadge } from "./GradeBadge";
import { RouteBadge } from "./RouteBadge";

const REFRESH_MS = 15 * 60 * 1000;

/** Every route's grade over the last 30 days, worst first. */
export function ReportCardList({ onSelectRoute }: { onSelectRoute: (id: string) => void }) {
  const [cards, setCards] = useState<ReportCards | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const load = () => fetchReportCards(controller.signal).then(setCards).catch(console.warn);
    load();
    const timer = window.setInterval(load, REFRESH_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, []);

  if (!cards) return null;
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
              <span className="ranking__name">{c.long_name}</span>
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
