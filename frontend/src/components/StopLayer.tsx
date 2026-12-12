import { useEffect, useState } from "react";
import { CircleMarker, Popup } from "react-leaflet";

import {
  clockTime,
  fetchDepartures,
  fetchStops,
  destination,
  tidyName,
  type Departure,
  type Departures,
  type Stop,
} from "../api";
import { alertForDeparture, useAlertsAvailable } from "../alerts";
import { RouteBadge } from "./RouteBadge";

const MIN_TRIPS_FOR_MISS_RATE = 5;

interface Props {
  routeId: string;
  color: string;
}

/** The selected route's stops; clicking one shows its next buses. */
export function StopLayer({ routeId, color }: Props) {
  const [stops, setStops] = useState<Stop[]>([]);

  useEffect(() => {
    setStops([]);
    const controller = new AbortController();
    fetchStops(routeId, controller.signal).then(setStops).catch(console.warn);
    return () => controller.abort();
  }, [routeId]);

  return (
    <>
      {stops.map((s) => (
        <CircleMarker
          key={s.stop_id}
          center={[s.lat, s.lon]}
          radius={4}
          bubblingMouseEvents={false}
          pathOptions={{ color, weight: 2, fillColor: "#ffffff", fillOpacity: 1 }}
        >
          {/* Popup content mounts only while open, so departures load on click. */}
          <Popup>
            <StopDepartures stop={s} routeId={routeId} />
          </Popup>
        </CircleMarker>
      ))}
    </>
  );
}

/** A stop's next buses: on one route, or on every route when routeId is left out. */
export function StopDepartures({
  stop,
  routeId,
}: {
  stop: Pick<Stop, "stop_id" | "name">;
  routeId?: string;
}) {
  const alertsAvailable = useAlertsAvailable();
  const [data, setData] = useState<Departures | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    fetchDepartures(stop.stop_id, routeId, controller.signal)
      .then(setData)
      .catch((e) => {
        if (!controller.signal.aborted) {
          console.warn(e);
          setFailed(true);
        }
      });
    return () => controller.abort();
  }, [stop.stop_id, routeId]);

  return (
    <div className="stop-popup">
      <div className="bus-popup__title">{stop.name ? tidyName(stop.name) : stop.stop_id}</div>
      {failed && <p className="today__meta">Couldn't load departures.</p>}
      {!data && !failed && <p className="today__meta">Loading…</p>}
      {data && data.departures.length === 0 && (
        <p className="today__meta">No buses scheduled here in the next 90 minutes.</p>
      )}
      {data && data.departures.length > 0 && (
        <ul className="departures">
          {data.departures.map((d) => (
            <DepartureRow
              key={d.trip_id}
              departure={d}
              stopId={stop.stop_id}
              alertsAvailable={alertsAvailable}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

const LIVE_LABEL = {
  canceled: "Canceled",
  tracking: "Tracking live",
  not_tracking: "Not tracking yet",
  unknown: "Live data unavailable",
} as const;

interface RowProps {
  departure: Departure;
  stopId: string;
  alertsAvailable: boolean;
}

function DepartureRow({ departure: d, stopId, alertsAvailable }: RowProps) {
  const h = d.history;
  return (
    <li className={d.live.status === "canceled" ? "departure departure--canceled" : "departure"}>
      <div className="departure__line">
        <RouteBadge route={d.route} />
        <span className="departure__time">{clockTime(d.scheduled_at)}</span>
        <span className={`live live--${d.live.status}`}>{LIVE_LABEL[d.live.status]}</span>
      </div>
      {d.headsign && <div className="departure__headsign">{destination(d.headsign)}</div>}
      <div className="departure__history">
        {h.early && h.late ? (
          <>
            Usually arrives{" "}
            <strong>
              {clockTime(h.early)}–{clockTime(h.late)}
            </strong>
          </>
        ) : (
          "Not enough history for a range yet"
        )}
        {h.trips_judged >= MIN_TRIPS_FOR_MISS_RATE && h.missed_pct != null && h.missed_pct > 0 && (
          <span className="departure__miss">
            {" "}
            · {Math.round(h.missed_pct)}% of trips at this time never came
          </span>
        )}
      </div>
      {alertsAvailable && <AlertButton departure={d} stopId={stopId} />}
    </li>
  );
}

type AlertState =
  | { kind: "idle" }
  | { kind: "saving" }
  | { kind: "saved" }
  | { kind: "error"; message: string };

/** One tap: get a notification if this bus is canceled or isn't tracking on future days. */
function AlertButton({ departure, stopId }: { departure: Departure; stopId: string }) {
  const [state, setState] = useState<AlertState>({ kind: "idle" });

  const save = () => {
    setState({ kind: "saving" });
    alertForDeparture(departure, stopId)
      .then(() => setState({ kind: "saved" }))
      .catch((e: unknown) =>
        setState({ kind: "error", message: e instanceof Error ? e.message : String(e) }),
      );
  };

  if (state.kind === "saved") {
    return <div className="alert-note">Alert saved. See "My alerts" in the panel.</div>;
  }
  return (
    <>
      <button
        type="button"
        className="link-button"
        onClick={save}
        disabled={state.kind === "saving"}
      >
        {state.kind === "saving" ? "Saving…" : "Alert me about this bus"}
      </button>
      {state.kind === "error" && (
        <div className="alert-note alert-note--error">{state.message}</div>
      )}
    </>
  );
}
