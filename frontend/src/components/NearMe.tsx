import { DomEvent, type CircleMarker as LeafletCircleMarker } from "leaflet";
import { useEffect, useRef, useState } from "react";
import { Circle, CircleMarker, Popup, useMap } from "react-leaflet";

import { fetchNearbyStops, tidyName, type NearbyStop, type Route } from "../api";
import { RouteBadge } from "./RouteBadge";
import { StopDepartures } from "./StopLayer";

type State =
  | { kind: "idle" }
  | { kind: "locating" }
  | { kind: "found"; lat: number; lon: number; accuracy: number; stops: NearbyStop[] }
  | { kind: "error"; message: string };

const MAX_ROUTE_BADGES = 4;

function errorMessage(err: GeolocationPositionError): string {
  if (err.code === err.PERMISSION_DENIED) {
    return "Location is blocked. Allow it for this site in your browser settings.";
  }
  if (err.code === err.TIMEOUT) return "Finding your location took too long. Try again.";
  return "Couldn't find your location.";
}

/** "Near me": a button that shows where you are and the stops within walking distance. */
export function NearMe({ routes }: { routes: Map<string, Route> }) {
  const map = useMap();
  const [state, setState] = useState<State>({ kind: "idle" });
  const nearest = useRef<LeafletCircleMarker | null>(null);
  const controls = useRef<HTMLDivElement>(null);

  // Taps on the button must not reach the map, which would clear the selected route.
  useEffect(() => {
    if (!controls.current) return;
    DomEvent.disableClickPropagation(controls.current);
    DomEvent.disableScrollPropagation(controls.current);
  }, []);

  const locate = () => {
    if (!("geolocation" in navigator)) {
      setState({ kind: "error", message: "This browser can't share your location." });
      return;
    }
    setState({ kind: "locating" });
    navigator.geolocation.getCurrentPosition(
      async ({ coords }) => {
        const { latitude: lat, longitude: lon, accuracy } = coords;
        map.flyTo([lat, lon], 16, { duration: 0.8 });
        try {
          const stops = await fetchNearbyStops(lat, lon);
          setState({ kind: "found", lat, lon, accuracy, stops });
        } catch {
          setState({ kind: "found", lat, lon, accuracy, stops: [] });
        }
      },
      (err) => setState({ kind: "error", message: errorMessage(err) }),
      { enableHighAccuracy: true, timeout: 15_000, maximumAge: 60_000 },
    );
  };

  // Open the closest stop's next buses once the map has arrived.
  const found = state.kind === "found" ? state : null;
  useEffect(() => {
    if (!found?.stops.length) return;
    const t = window.setTimeout(() => nearest.current?.openPopup(), 900);
    return () => window.clearTimeout(t);
  }, [found]);

  const clear = () => setState({ kind: "idle" });

  return (
    <>
      <div className="near-me" ref={controls}>
        {state.kind === "error" && (
          <p className="near-me__note" role="alert">
            {state.message}
          </p>
        )}
        {found && found.stops.length === 0 && (
          <p className="near-me__note">No bus stops within a 10-minute walk.</p>
        )}
        {found ? (
          <button type="button" className="near-me__button" onClick={clear}>
            <span className="near-me__icon" aria-hidden>
              ×
            </span>
            Hide my location
          </button>
        ) : (
          <button
            type="button"
            className="near-me__button"
            onClick={locate}
            disabled={state.kind === "locating"}
          >
            <span className="near-me__icon near-me__icon--target" aria-hidden />
            {state.kind === "locating" ? "Finding you…" : "Near me"}
          </button>
        )}
      </div>

      {found && (
        <>
          <Circle
            center={[found.lat, found.lon]}
            radius={found.accuracy}
            pathOptions={{ color: "#2563eb", weight: 1, fillOpacity: 0.08 }}
            interactive={false}
          />
          <CircleMarker
            center={[found.lat, found.lon]}
            radius={8}
            pathOptions={{ color: "#ffffff", weight: 3, fillColor: "#2563eb", fillOpacity: 1 }}
            interactive={false}
          />
          {found.stops.map((s, i) => (
            <CircleMarker
              key={s.stop_id}
              ref={i === 0 ? nearest : undefined}
              center={[s.lat, s.lon]}
              radius={7}
              bubblingMouseEvents={false}
              pathOptions={{ color: "#1e293b", weight: 3, fillColor: "#ffffff", fillOpacity: 1 }}
            >
              <Popup>
                <div className="near-stop">
                  <div className="near-stop__meta">
                    {Math.round(s.distance_m / 80) || 1} min walk ·{" "}
                    {s.route_ids.slice(0, MAX_ROUTE_BADGES).map((id) => {
                      const r = routes.get(id);
                      return r ? <RouteBadge key={id} route={r} /> : null;
                    })}
                    {s.route_ids.length > MAX_ROUTE_BADGES &&
                      ` +${s.route_ids.length - MAX_ROUTE_BADGES}`}
                  </div>
                  <StopDepartures stop={{ ...s, name: s.name && tidyName(s.name) }} />
                </div>
              </Popup>
            </CircleMarker>
          ))}
        </>
      )}
    </>
  );
}
