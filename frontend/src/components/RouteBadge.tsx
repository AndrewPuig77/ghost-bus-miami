import { routeLabel, type Route } from "../api";

type BadgeRoute = Pick<Route, "route_id" | "short_name" | "color" | "text_color">;

/** The route number in the agency's own colors. */
export function RouteBadge({ route }: { route: BadgeRoute }) {
  return (
    <span
      className="route-badge"
      style={{
        background: `#${route.color ?? "334155"}`,
        color: `#${route.text_color ?? "ffffff"}`,
      }}
    >
      {routeLabel(route)}
    </span>
  );
}
