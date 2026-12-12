// Shapes of the backend's responses (backend/app/api) and small fetch helpers.

export interface Vehicle {
  vehicle_id: string;
  gps_ts: string; // ISO time of the bus's own GPS fix
  lat: number;
  lon: number;
  bearing: number | null;
  speed: number | null; // metres per second
  trip_id: string | null; // null when the bus is not running a scheduled trip
  route_id: string | null;
  direction_id: number | null;
  stop_id: string | null;
}

export interface VehicleMessage {
  type: "snapshot" | "update";
  server_time: string;
  vehicles: Vehicle[];
}

export interface Route {
  route_id: string;
  short_name: string | null;
  long_name: string | null;
  route_type: number | null;
  color: string | null; // hex without '#'
  text_color: string | null;
}

export interface FeedStatus {
  last_attempt: string | null;
  last_ok: string | null;
  last_error: string | null;
}

/** live: fresh data. delayed: a few polls missed. down: fallback mode (schedule and history). */
export type LiveMode = "live" | "delayed" | "down";

export interface StatusResponse {
  server_time: string;
  mode: LiveMode;
  feeds: Record<string, FeedStatus>;
}

export interface ShapeCollection {
  type: "FeatureCollection";
  features: {
    type: "Feature";
    geometry: { type: "LineString"; coordinates: [number, number][] };
    properties: { shape_id: string; direction_id: number | null; headsign: string | null; trips: number };
  }[];
}

export type TripStatus = "completed" | "partial" | "canceled" | "ghost" | "no_data";

export interface RouteRanking {
  route_id: string;
  short_name: string | null;
  long_name: string | null;
  color: string | null;
  text_color: string | null;
  trips: number;
  ghost: number;
  canceled: number;
  missed_pct: number;
}

export interface TodaySummary {
  service_date: string | null; // null until the detection job has judged any trips
  updated_at?: string | null;
  trips?: Record<TripStatus, number>;
  on_time_pct?: number | null;
  bunching_events?: number;
  worst_routes?: RouteRanking[];
}

type RouteInfo = Pick<Route, "route_id" | "short_name" | "long_name" | "color" | "text_color">;

export type Grade = "A" | "B" | "C" | "D" | "F";

export interface ReportCard extends RouteInfo {
  days: number;
  judged: number;
  trips: Record<TripStatus, number>;
  showed_up_pct: number | null;
  ghost_pct: number | null;
  canceled_pct: number | null;
  on_time_pct: number | null;
  typical_delay_s: number | null;
  bunching_per_100_trips: number | null;
  grade: Grade | null; // null until a route has enough judged trips
  score: number | null;
}

export interface ReportCards {
  days: number;
  since: string;
  routes: ReportCard[];
}

export interface Breakdown {
  judged: number;
  missed_pct: number | null;
  on_time_pct: number | null;
}

export interface RouteReport extends Partial<ReportCard> {
  route_id: string;
  since: string;
  period_days: number;
  judged: number;
  grade: Grade | null;
  daily: (Breakdown & { date: string })[];
  by_hour: (Breakdown & { hour: number })[];
}

export interface Stop {
  stop_id: string;
  name: string | null;
  code: string | null;
  lat: number;
  lon: number;
  directions: number[];
}

export interface Departure {
  trip_id: string;
  route: RouteInfo;
  direction_id: number | null;
  headsign: string | null;
  scheduled_at: string;
  live: {
    status: "canceled" | "tracking" | "not_tracking" | "unknown"; // unknown: live data down
    vehicle_id: string | null;
    gps_ts: string | null;
  };
  history: {
    samples: number;
    early: string | null; // 10th percentile arrival
    typical: string | null;
    late: string | null; // 90th percentile arrival
    trips_judged: number;
    missed_pct: number | null;
  };
}

export interface Departures {
  stop: Pick<Stop, "stop_id" | "name" | "code">;
  server_time: string;
  mode?: LiveMode;
  departures: Departure[];
}

/** A running trip, for the bus popup: progress against the schedule and its track record. */
export interface TripDetail {
  trip_id: string;
  service_date: string;
  headsign: string | null;
  direction_id: number | null;
  route: RouteInfo & {
    grade: Grade | null;
    on_time_pct: number | null;
    showed_up_pct: number | null;
  };
  shape: { type: "LineString"; coordinates: [number, number][] } | null;
  progress: { stops_total: number; stops_passed: number };
  // The last stop the bus has passed, and how late it was there.
  latest: { stop_id: string; stop_name: string | null; delay_s: number; at: string } | null;
  next_stop: { stop_id: string; stop_name: string | null; scheduled_at: string } | null;
  history: { days: number; judged: number; showed_up: number; typical_delay_s: number | null };
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal });
  if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
  return (await response.json()) as T;
}

export const fetchRoutes = (signal?: AbortSignal) => getJson<Route[]>("/api/routes", signal);
export const fetchStatus = (signal?: AbortSignal) => getJson<StatusResponse>("/api/status", signal);
export const fetchShapes = (routeId: string, signal?: AbortSignal) =>
  getJson<ShapeCollection>(`/api/routes/${encodeURIComponent(routeId)}/shapes`, signal);

export const fetchToday = (signal?: AbortSignal) => getJson<TodaySummary>("/api/today", signal);
export const fetchReportCards = (signal?: AbortSignal) =>
  getJson<ReportCards>("/api/report-cards", signal);
export const fetchRouteReport = (routeId: string, signal?: AbortSignal) =>
  getJson<RouteReport>(`/api/routes/${encodeURIComponent(routeId)}/report`, signal);
export const fetchTrip = (tripId: string, signal?: AbortSignal) =>
  getJson<TripDetail>(`/api/trips/${encodeURIComponent(tripId)}`, signal);
export interface NearbyStop extends Omit<Stop, "directions"> {
  distance_m: number;
  route_ids: string[];
}
export interface VehicleDelays {
  server_time: string;
  delays: Record<string, number>; // vehicle_id -> seconds late (negative: early)
}
export const fetchNearbyStops = (lat: number, lon: number, signal?: AbortSignal) =>
  getJson<NearbyStop[]>(`/api/stops/nearby?lat=${lat}&lon=${lon}`, signal);
export const fetchDelays = (signal?: AbortSignal) =>
  getJson<VehicleDelays>("/api/vehicles/delays", signal);
export const fetchStops = (routeId: string, signal?: AbortSignal) =>
  getJson<Stop[]>(`/api/routes/${encodeURIComponent(routeId)}/stops`, signal);
export const fetchDepartures = (stopId: string, routeId?: string, signal?: AbortSignal) =>
  getJson<Departures>(
    `/api/stops/${encodeURIComponent(stopId)}/departures` +
      (routeId ? `?route_id=${encodeURIComponent(routeId)}` : ""),
    signal,
  );

/** Clock time in Miami, whatever the viewer's time zone: "7:45 PM". */
export function clockTime(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
    timeZone: "America/New_York",
  });
}

export function routeLabel(route: Pick<Route, "route_id" | "short_name">): string {
  return route.short_name ?? route.route_id;
}

// Kept upper case when tidying names: directions and well-known abbreviations.
const KEEP_UPPER = new Set(["N", "S", "E", "W", "NE", "NW", "SE", "SW", "US", "SR", "FIU", "MDC", "VA", "II"]);
const KEEP_LOWER = new Set(["via", "to", "and", "of"]);

/** The agency's ALL-CAPS names in title case: "AVENTURA-DOWNTOWN VIA NE 2 AVE" → "Aventura-Downtown via NE 2 Ave". */
export function tidyName(name: string): string {
  // Names already in mixed case ("City of Coral Gables Trolley") are left alone.
  if (name !== name.toUpperCase()) return name;
  return name.replace(/[A-Z][A-Z']*/g, (word, offset: number) => {
    if (KEEP_UPPER.has(word)) return word;
    const lower = word.toLowerCase();
    if (offset > 0 && KEEP_LOWER.has(lower)) return lower;
    // Letters straight after a number are a suffix: "7ST" → "7st".
    if (offset > 0 && /\d/.test(name[offset - 1])) return lower;
    return lower[0].toUpperCase() + lower.slice(1);
  });
}

/** Headsigns repeat the route number ("100 - DOWNTOWN MIAMI"); badges already show it. */
export function destination(headsign: string): string {
  return tidyName(headsign.replace(/^[A-Za-z]*\d+[A-Za-z]*\s*-\s*/, ""));
}

/** "17 min late", "2 min early", "on time"; whole minutes. */
export function delayText(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  if (minutes === 0) return "on time";
  return minutes > 0 ? `${minutes} min late` : `${-minutes} min early`;
}

/** Whether a delay counts as on time: 1 minute early to 5 minutes late, as in the report cards. */
export function isOnTime(seconds: number): boolean {
  return seconds >= -60 && seconds <= 300;
}
