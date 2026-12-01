import type { LiveMode } from "../api";

interface Props {
  mode: LiveMode | null;
  unreachable: boolean;
  routeSelected: boolean;
}

/**
 * Fallback mode: when live data is down, say so plainly and point riders at what still
 * works, instead of letting stale dots look like real buses.
 */
export function FallbackBanner({ mode, unreachable, routeSelected }: Props) {
  if (mode !== "down") return null;
  return (
    <div className="fallback" role="alert">
      <strong>{unreachable ? "Can't reach Ghost Bus Miami." : "Live bus data is down."}</strong>{" "}
      {unreachable
        ? "Check your connection; the map will update when it's back."
        : "Bus positions may be out of date. " +
          (routeSelected
            ? "Click a stop to see scheduled times and when buses usually arrive."
            : "Pick a route, then click a stop for scheduled times and usual arrival ranges.")}
    </div>
  );
}
