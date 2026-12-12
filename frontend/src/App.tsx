import { canvas } from "leaflet";
import { useEffect, useMemo, useRef, useState } from "react";
import { MapContainer, TileLayer } from "react-leaflet";

import { fetchDelays, fetchRoutes, fetchShapes, type Route, type ShapeCollection } from "./api";
import { BusLayer } from "./components/BusLayer";
import { FallbackBanner } from "./components/FallbackBanner";
import { MapTap } from "./components/MapTap";
import { NearMe } from "./components/NearMe";
import { Panel, type LegendItem } from "./components/Panel";
import { RouteShapes } from "./components/RouteShapes";
import { StatusBar } from "./components/StatusBar";
import { StopLayer } from "./components/StopLayer";
import { FRESHNESS, FRESHNESS_ORDER, freshnessOf } from "./freshness";
import { LATENESS, LATENESS_ORDER, latenessOf, type ColorMode } from "./lateness";
import { load, save } from "./storage";
import { useHeadings } from "./useHeadings";
import { useLiveVehicles, useNow } from "./useLiveVehicles";
import { useServiceStatus } from "./useServiceStatus";

const MIAMI: [number, number] = [25.77, -80.25];
// Bus dots are small; a canvas tolerance widens their click area so they're easy to tap.
const RENDERER = canvas({ tolerance: 8 });
const DELAYS_REFRESH_MS = 30_000;

function routeFromUrl(): string | null {
  return new URLSearchParams(window.location.search).get("route");
}

/** Live lateness per bus, polled only while the map is colored by it. */
function useDelays(enabled: boolean): Record<string, number> {
  const [delays, setDelays] = useState<Record<string, number>>({});
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const load = () =>
      fetchDelays(controller.signal)
        .then((d) => setDelays(d.delays))
        .catch((err: unknown) => {
          if (!(err instanceof DOMException)) console.warn(err);
        });
    load();
    const timer = window.setInterval(load, DELAYS_REFRESH_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [enabled]);
  return delays;
}

export default function App() {
  const { vehicles, connection, clockOffsetMs } = useLiveVehicles();
  const serverNow = useNow(5000) + clockOffsetMs;
  const service = useServiceStatus();
  const headings = useHeadings(vehicles);

  const [routes, setRoutes] = useState<Route[]>([]);
  // A link or notification opens /?route=<id>; otherwise pick up where this browser left off.
  const [selectedRouteId, setSelectedRouteId] = useState(
    () => routeFromUrl() ?? load<string>("route", ""),
  );
  const [showOutOfService, setShowOutOfService] = useState(false);
  const [colorMode, setColorMode] = useState<ColorMode>(() =>
    load<ColorMode>("colorMode", "lateness"),
  );
  const [shapes, setShapes] = useState<ShapeCollection | null>(null);
  const [clearSignal, setClearSignal] = useState(0);
  const delays = useDelays(colorMode === "lateness");

  useEffect(() => {
    const controller = new AbortController();
    fetchRoutes(controller.signal).then(setRoutes).catch(console.warn);
    return () => controller.abort();
  }, []);

  // A remembered or linked route that no longer exists would show an empty map.
  useEffect(() => {
    if (routes.length && selectedRouteId && !routes.some((r) => r.route_id === selectedRouteId)) {
      setSelectedRouteId("");
    }
  }, [routes, selectedRouteId]);

  // Keep the address bar and this browser's memory in step with the chosen route, so the
  // link can be shared and the back button undoes a pick.
  const firstSync = useRef(true);
  useEffect(() => {
    save("route", selectedRouteId);
    const url = new URL(window.location.href);
    if ((url.searchParams.get("route") ?? "") !== selectedRouteId) {
      if (selectedRouteId) url.searchParams.set("route", selectedRouteId);
      else url.searchParams.delete("route");
      if (firstSync.current) window.history.replaceState(null, "", url);
      else window.history.pushState(null, "", url);
    }
    firstSync.current = false;
  }, [selectedRouteId]);

  useEffect(() => {
    const onPop = () => setSelectedRouteId(routeFromUrl() ?? "");
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  useEffect(() => save("colorMode", colorMode), [colorMode]);

  useEffect(() => {
    setShapes(null);
    if (!selectedRouteId) return;
    const controller = new AbortController();
    fetchShapes(selectedRouteId, controller.signal).then(setShapes).catch(console.warn);
    return () => controller.abort();
  }, [selectedRouteId]);

  const routesById = useMemo(() => new Map(routes.map((r) => [r.route_id, r])), [routes]);
  const selectedRoute = routesById.get(selectedRouteId);

  const shown = useMemo(
    () =>
      [...vehicles.values()].filter(
        (v) =>
          (showOutOfService || v.trip_id !== null) &&
          (!selectedRouteId || v.route_id === selectedRouteId),
      ),
    [vehicles, showOutOfService, selectedRouteId],
  );

  // Buses in service on each route right now, for the route picker.
  const activeByRoute = useMemo(() => {
    const m = new Map<string, number>();
    for (const v of vehicles.values()) {
      if (v.trip_id !== null && v.route_id) m.set(v.route_id, (m.get(v.route_id) ?? 0) + 1);
    }
    return m;
  }, [vehicles]);

  const legend: LegendItem[] = useMemo(() => {
    if (colorMode === "lateness") {
      const c = Object.fromEntries(LATENESS_ORDER.map((k) => [k, 0]));
      for (const v of shown) if (v.trip_id !== null) c[latenessOf(delays[v.vehicle_id])]++;
      return LATENESS_ORDER.map((k) => ({ key: k, ...LATENESS[k], count: c[k] }));
    }
    const c = Object.fromEntries(FRESHNESS_ORDER.map((k) => [k, 0]));
    for (const v of shown) c[freshnessOf((serverNow - Date.parse(v.gps_ts)) / 1000)]++;
    return FRESHNESS_ORDER.map((k) => ({
      key: k,
      label: FRESHNESS[k].label,
      color: FRESHNESS[k].color,
      count: c[k],
    }));
  }, [colorMode, shown, delays, serverNow]);

  return (
    <div className="app">
      <MapContainer
        center={MIAMI}
        zoom={11}
        preferCanvas
        renderer={RENDERER}
        className="map"
        zoomControl={false}
      >
        {/* OpenStreetMap's own tiles: no key, attribution required, fine for light use.
            Busier sites should move to a dedicated tile provider. */}
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
          maxZoom={19}
        />
        {shapes && selectedRoute && (
          <RouteShapes shapes={shapes} color={`#${selectedRoute.color ?? "334155"}`} />
        )}
        {selectedRoute && (
          <StopLayer
            routeId={selectedRoute.route_id}
            color={`#${selectedRoute.color ?? "334155"}`}
          />
        )}
        <BusLayer
          vehicles={shown}
          routes={routesById}
          serverNow={serverNow}
          onSelectRoute={setSelectedRouteId}
          colorMode={colorMode}
          delays={delays}
          headings={headings}
          clearSignal={clearSignal}
        />
        <NearMe routes={routesById} />
        {/* First tap closes an open bus or stop; the next one leaves the route. */}
        <MapTap
          onClosePopup={() => setClearSignal((n) => n + 1)}
          onEmptyTap={() => {
            setClearSignal((n) => n + 1);
            setSelectedRouteId("");
          }}
        />
      </MapContainer>

      <Panel
        routes={routes}
        activeByRoute={activeByRoute}
        selectedRouteId={selectedRouteId}
        onSelectRoute={setSelectedRouteId}
        showOutOfService={showOutOfService}
        onShowOutOfService={setShowOutOfService}
        colorMode={colorMode}
        onColorMode={setColorMode}
        legend={legend}
      />
      <FallbackBanner
        mode={service.mode}
        unreachable={service.unreachable}
        routeSelected={!!selectedRoute}
      />
      <StatusBar
        service={service}
        connection={connection}
        serverNow={serverNow}
        shown={shown.length}
      />
    </div>
  );
}
