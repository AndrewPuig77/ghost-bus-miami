import { useEffect, useState } from "react";

import { routeLabel, type Route } from "../api";
import type { ColorMode } from "../lateness";
import { load, save } from "../storage";
import { MyAlerts } from "./MyAlerts";
import { ReportCardList } from "./ReportCardList";
import { RouteBadge } from "./RouteBadge";
import { RoutePicker } from "./RoutePicker";
import { RouteReportCard } from "./RouteReportCard";
import { TodayCard } from "./TodayCard";

interface Props {
  routes: Route[];
  activeByRoute: Map<string, number>;
  selectedRouteId: string;
  onSelectRoute: (routeId: string) => void;
  showOutOfService: boolean;
  onShowOutOfService: (show: boolean) => void;
  colorMode: ColorMode;
  onColorMode: (mode: ColorMode) => void;
  legend: LegendItem[];
}

export interface LegendItem {
  key: string;
  label: string;
  color: string;
  count: number;
}

const COLOR_MODES: { mode: ColorMode; label: string; caption: string }[] = [
  { mode: "lateness", label: "How late", caption: "Estimated from each bus's next stop" },
  { mode: "freshness", label: "GPS age", caption: "When each bus last reported its position" },
];

// Narrow screens, and phones held sideways (short screens).
const PHONE = "(max-width: 600px), (max-height: 500px)";

export function Panel(props: Props) {
  const {
    routes,
    activeByRoute,
    selectedRouteId,
    onSelectRoute,
    showOutOfService,
    onShowOutOfService,
    colorMode,
    onColorMode,
    legend,
  } = props;
  // Remembered between visits; the first visit starts minimized on phones only.
  const [expanded, setExpanded] = useState(() =>
    load<boolean>("panelOpen", !window.matchMedia(PHONE).matches),
  );
  useEffect(() => save("panelOpen", expanded), [expanded]);
  const selected = routes.find((r) => r.route_id === selectedRouteId);

  return (
    <aside className={`panel ${expanded ? "" : "panel--minimized"}`}>
      {/* The whole bar is the toggle, so it's an easy target on a phone. */}
      <h1 className="panel__heading">
        <button
          type="button"
          className="panel__bar"
          aria-expanded={expanded}
          aria-controls="panel-content"
          onClick={() => setExpanded((e) => !e)}
        >
          <span className="panel__title">Ghost Bus Miami</span>
          {!expanded && selected && <RouteBadge route={selected} />}
          <span className="visually-hidden">
            {expanded ? "Minimize panel" : `Open panel${selected ? `, route ${routeLabel(selected)}` : ""}`}
          </span>
          <span className={`panel__arrow ${expanded ? "panel__arrow--up" : ""}`} aria-hidden />
        </button>
      </h1>

      {/* inert keeps the hidden controls out of the tab order while minimized. */}
      <div className="panel__content" id="panel-content" inert={!expanded}>
        <p className="panel__tagline">Where your bus is, and how much to trust it.</p>

        <RoutePicker
          routes={routes}
          activeByRoute={activeByRoute}
          selectedRouteId={selectedRouteId}
          onSelectRoute={onSelectRoute}
        />
        {selectedRouteId && (
          <details className="section" open>
            <summary className="section__title">Route report card</summary>
            <p className="section__hint">Click a stop on the map to see its next buses.</p>
            <RouteReportCard routeId={selectedRouteId} />
          </details>
        )}

        <details className="section" open={!selectedRouteId}>
          <summary className="section__title">How buses actually did</summary>
          <TodayCard onSelectRoute={onSelectRoute} />
        </details>

        <details className="section">
          <summary className="section__title">All route report cards</summary>
          <ReportCardList onSelectRoute={onSelectRoute} />
        </details>

        <details className="section" open>
          <summary className="section__title">Map key</summary>
          <div className="segmented" role="radiogroup" aria-label="Color buses by">
            {COLOR_MODES.map((m) => (
              <button
                key={m.mode}
                type="button"
                role="radio"
                aria-checked={colorMode === m.mode}
                className="segmented__option"
                onClick={() => onColorMode(m.mode)}
              >
                {m.label}
              </button>
            ))}
          </div>
          <div className="legend">
            <span className="field__label">
              {COLOR_MODES.find((m) => m.mode === colorMode)?.caption}
            </span>
            <ul>
              {legend.map((item) => (
                <li key={item.key}>
                  <span className="dot" style={{ background: item.color }} />
                  <span>{item.label}</span>
                  <span className="legend__count">{item.count}</span>
                </li>
              ))}
            </ul>
          </div>
          <label className="check">
            <input
              type="checkbox"
              checked={showOutOfService}
              onChange={(e) => onShowOutOfService(e.target.checked)}
            />
            Show buses not in service
          </label>
        </details>

        <MyAlerts />
      </div>
    </aside>
  );
}
