import { useEffect, useState } from "react";
import { CircleMarker, Polyline, Popup } from "react-leaflet";

import {
  clockTime,
  delayText,
  destination,
  fetchTrip,
  isOnTime,
  tidyName,
  type Route,
  type TripDetail,
  type Vehicle,
} from "../api";
import { FRESHNESS, formatAge, freshnessOf } from "../freshness";
import { LATENESS, compass, latenessOf, pathBearing, type ColorMode } from "../lateness";
import { GradeBadge } from "./GradeBadge";
import { RouteBadge } from "./RouteBadge";

interface Props {
  vehicles: Vehicle[];
  routes: Map<string, Route>;
  serverNow: number;
  onSelectRoute: (routeId: string) => void;
  colorMode: ColorMode;
  delays: Record<string, number>;
  headings: Map<string, number>;
  /** Bumped when the map is tapped, to close the open bus and its path. */
  clearSignal: number;
}

const MPS_TO_MPH = 2.23694;

const TRIP_REFRESH_MS = 30_000;

/** The open bus's trip: fetched when its popup opens, refreshed while it stays open. */
function useTripDetail(tripId: string | null): { detail: TripDetail | null; failed: boolean } {
  const [detail, setDetail] = useState<TripDetail | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setDetail(null);
    setFailed(false);
    if (!tripId) return;
    const controller = new AbortController();
    const load = () =>
      fetchTrip(tripId, controller.signal)
        .then((d) => {
          setDetail(d);
          setFailed(false);
        })
        .catch((err: unknown) => {
          if (err instanceof DOMException) return; // aborted: the popup closed
          console.warn(err);
          setFailed(true);
        });
    load();
    const id = window.setInterval(load, TRIP_REFRESH_MS);
    return () => {
      controller.abort();
      window.clearInterval(id);
    };
  }, [tripId]);
  return { detail, failed };
}

function TripStats({
  detail,
  onSelectRoute,
}: {
  detail: TripDetail;
  onSelectRoute: (routeId: string) => void;
}) {
  const { latest, next_stop: next, progress, history, route } = detail;
  return (
    <div className="bus-popup__trip">
      {latest ? (
        <div className="bus-popup__row">
          <strong className={isOnTime(latest.delay_s) ? "delay delay--ok" : "delay delay--bad"}>
            {delayText(latest.delay_s)}
          </strong>
          <span className="bus-popup__muted">
            at {latest.stop_name ? tidyName(latest.stop_name) : latest.stop_id}, {clockTime(latest.at)}
          </span>
        </div>
      ) : (
        <div className="bus-popup__row bus-popup__muted">Hasn't reached its first stop yet</div>
      )}
      {next && (
        <div className="bus-popup__row">
          Next: {next.stop_name ? tidyName(next.stop_name) : next.stop_id} · scheduled {clockTime(next.scheduled_at)}
          {latest && Math.abs(latest.delay_s) >= 60 && (
            // A rough estimate: assumes the bus stays as late as it is now.
            <>
              , about{" "}
              {clockTime(
                new Date(Date.parse(next.scheduled_at) + latest.delay_s * 1000).toISOString(),
              )}
            </>
          )}
        </div>
      )}
      <div className="bus-popup__row bus-popup__muted">
        Passed {progress.stops_passed} of {progress.stops_total} stops
      </div>

      {history.judged > 0 && (
        <div className="bus-popup__row">
          This trip, last {history.days} days: showed up {history.showed_up} of {history.judged}
          {history.typical_delay_s !== null && <>, usually {delayText(history.typical_delay_s)}</>}
        </div>
      )}
      <div className="bus-popup__row">
        <GradeBadge grade={route.grade} />
        <span>
          Route {route.short_name ?? route.route_id}
          {route.on_time_pct !== null && <> · {Math.round(route.on_time_pct)}% of stops on time</>}
        </span>
      </div>
      <button type="button" className="link-button" onClick={() => onSelectRoute(route.route_id)}>
        Open route report card
      </button>
    </div>
  );
}

export function BusLayer(props: Props) {
  const { vehicles, routes, serverNow, onSelectRoute, colorMode, delays, headings, clearSignal } =
    props;
  const [openId, setOpenId] = useState<string | null>(null);
  // A tap on the empty map closes the popup (Leaflet does that) and forgets the bus here.
  useEffect(() => setOpenId(null), [clearSignal]);
  const openBus = openId ? vehicles.find((v) => v.vehicle_id === openId) : undefined;
  const { detail, failed } = useTripDetail(openBus?.trip_id ?? null);
  // GeoJSON is [lon, lat]; Leaflet wants [lat, lon].
  const path = detail?.shape?.coordinates.map(([lon, lat]) => [lat, lon] as [number, number]);

  return (
    <>
      {path && detail && (
        <Polyline
          positions={path}
          pathOptions={{ color: `#${detail.route.color ?? "334155"}`, weight: 5, opacity: 0.7 }}
          interactive={false}
        />
      )}
      {vehicles.map((v) => {
        const ageS = (serverNow - Date.parse(v.gps_ts)) / 1000;
        const freshness = freshnessOf(ageS);
        const lateness = latenessOf(delays[v.vehicle_id]);
        const color =
          colorMode === "lateness" && v.trip_id !== null
            ? LATENESS[lateness].color
            : FRESHNESS[freshness].color;
        // In lateness mode an old position fades, so stale buses still stand out.
        const faded = colorMode === "lateness" && (freshness === "stale" || freshness === "lost");
        const inService = v.trip_id !== null;
        const route = v.route_id ? routes.get(v.route_id) : undefined;
        const trip = detail && v.vehicle_id === openId && detail.trip_id === v.trip_id;
        // No reported or observed direction yet: read it off the trip's path once loaded.
        const heading =
          headings.get(v.vehicle_id) ??
          (trip && detail.shape ? pathBearing(detail.shape.coordinates, v) : undefined);
        return (
          <CircleMarker
            key={v.vehicle_id}
            center={[v.lat, v.lon]}
            radius={inService ? 6 : 4}
            bubblingMouseEvents={false}
            pathOptions={{
              color: "#ffffff",
              weight: 1.5,
              fillColor: color,
              fillOpacity: !inService ? 0.45 : faded ? 0.5 : 0.95,
            }}
            eventHandlers={{
              popupopen: () => setOpenId(v.vehicle_id),
              popupclose: () => setOpenId((id) => (id === v.vehicle_id ? null : id)),
            }}
          >
            <Popup>
              <div className="bus-popup">
                <div className="bus-popup__title">
                  {route ? (
                    <>
                      <RouteBadge route={route} />
                      {trip && detail.headsign
                        ? `to ${destination(detail.headsign)}`
                        : route.long_name && tidyName(route.long_name)}
                    </>
                  ) : (
                    "Not in service"
                  )}
                </div>
                {route && route.long_name && (
                  <div className="bus-popup__row bus-popup__muted">
                    Route {route.short_name ?? route.route_id} · {tidyName(route.long_name)}
                  </div>
                )}
                {heading !== undefined && (
                  <div className="bus-popup__row">
                    <span
                      className="heading-arrow"
                      style={{ transform: `rotate(${heading}deg)` }}
                      aria-hidden
                    >
                      ↑
                    </span>
                    Heading {compass(heading)}
                    {v.speed !== null && v.speed > 0.5 && (
                      <> at {Math.round(v.speed * MPS_TO_MPH)} mph</>
                    )}
                  </div>
                )}
                {colorMode === "lateness" &&
                  inService &&
                  !trip &&
                  delays[v.vehicle_id] !== undefined && (
                  <div className="bus-popup__row">
                    <span className="dot" style={{ background: color }} />
                    About {delayText(delays[v.vehicle_id])}
                  </div>
                )}
                <div className="bus-popup__row bus-popup__muted">
                  <span className="dot" style={{ background: FRESHNESS[freshness].color }} />
                  Position updated {formatAge(ageS)}
                </div>
                {trip ? (
                  <TripStats detail={detail} onSelectRoute={onSelectRoute} />
                ) : (
                  inService &&
                  v.vehicle_id === openId && (
                    <div className="bus-popup__row bus-popup__muted">
                      {failed ? "Couldn't load this trip's details." : "Loading trip details…"}
                    </div>
                  )
                )}
                <div className="bus-popup__meta">
                  Bus {v.vehicle_id}
                  {v.trip_id && <> · trip {v.trip_id}</>}
                </div>
              </div>
            </Popup>
          </CircleMarker>
        );
      })}
    </>
  );
}
