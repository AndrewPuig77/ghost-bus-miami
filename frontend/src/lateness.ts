// How late a bus is right now, in a few rider-friendly bands. The on-time band matches
// the report cards: from 1 minute early to 5 minutes late.

export type Lateness = "early" | "on_time" | "late" | "very_late" | "unknown";

export const LATENESS: Record<Lateness, { label: string; color: string }> = {
  on_time: { label: "On time", color: "#16a34a" },
  late: { label: "5–15 min late", color: "#ea580c" },
  very_late: { label: "Over 15 min late", color: "#b91c1c" },
  early: { label: "Early", color: "#2563eb" },
  unknown: { label: "No estimate", color: "#6b7280" },
};

export const LATENESS_ORDER: Lateness[] = ["on_time", "late", "very_late", "early", "unknown"];

export function latenessOf(delayS: number | undefined): Lateness {
  if (delayS === undefined) return "unknown";
  if (delayS < -60) return "early";
  if (delayS <= 300) return "on_time";
  return delayS <= 900 ? "late" : "very_late";
}

/** What the bus dots are colored by. */
export type ColorMode = "lateness" | "freshness";

const COMPASS = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"];

/** 0–360 degrees clockwise from north → "northeast". */
export function compass(bearing: number): string {
  return COMPASS[Math.round((((bearing % 360) + 360) % 360) / 45) % 8];
}

/** Bearing in degrees from one point to another (good enough at city scale). */
export function bearingBetween(
  from: { lat: number; lon: number },
  to: { lat: number; lon: number },
): number {
  const dLon = (to.lon - from.lon) * Math.cos((((from.lat + to.lat) / 2) * Math.PI) / 180);
  const dLat = to.lat - from.lat;
  return ((Math.atan2(dLon, dLat) * 180) / Math.PI + 360) % 360;
}

/**
 * Direction of travel at a point on a path ([lon, lat] pairs, in travel order): the bearing
 * of the path segment nearest to it.
 */
export function pathBearing(
  coords: number[][],
  at: { lat: number; lon: number },
): number | undefined {
  let best: number | undefined;
  let bestDist = Infinity;
  for (let i = 1; i < coords.length; i++) {
    const [lon1, lat1] = coords[i - 1];
    const [lon2, lat2] = coords[i];
    // Distance to the segment's midpoint is close enough to pick the right stretch.
    const d = Math.hypot((lon1 + lon2) / 2 - at.lon, (lat1 + lat2) / 2 - at.lat);
    if (d < bestDist && (lon1 !== lon2 || lat1 !== lat2)) {
      bestDist = d;
      best = bearingBetween({ lat: lat1, lon: lon1 }, { lat: lat2, lon: lon2 });
    }
  }
  return best;
}
