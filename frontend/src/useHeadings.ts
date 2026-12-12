import { useMemo, useRef } from "react";

import type { Vehicle } from "./api";
import { bearingBetween } from "./lateness";

// Less movement than this is GPS jitter, not a direction.
const MIN_MOVE_DEG = 0.00015; // about 15 m

interface Track {
  lat: number;
  lon: number;
  bearing: number | undefined;
}

/**
 * Which way each bus is heading. Many buses don't report a bearing, so this falls back to
 * the direction between the bus's last two distinct positions.
 */
export function useHeadings(vehicles: Map<string, Vehicle>): Map<string, number> {
  const tracks = useRef(new Map<string, Track>());
  return useMemo(() => {
    const out = new Map<string, number>();
    for (const v of vehicles.values()) {
      const prev = tracks.current.get(v.vehicle_id);
      let bearing = prev?.bearing;
      if (!prev) {
        tracks.current.set(v.vehicle_id, { lat: v.lat, lon: v.lon, bearing: undefined });
      } else if (Math.hypot(v.lat - prev.lat, v.lon - prev.lon) > MIN_MOVE_DEG) {
        bearing = bearingBetween(prev, v);
        tracks.current.set(v.vehicle_id, { lat: v.lat, lon: v.lon, bearing });
      }
      const heading = v.bearing ?? bearing;
      if (heading !== undefined && heading !== null) out.set(v.vehicle_id, heading);
    }
    return out;
  }, [vehicles]);
}
