import { type KeyboardEvent, useId, useMemo, useRef, useState } from "react";

import { routeLabel, tidyName, type Route } from "../api";
import { useFavorites } from "../storage";
import { RouteBadge } from "./RouteBadge";

interface Props {
  routes: Route[];
  /** Buses in service per route right now. */
  activeByRoute: Map<string, number>;
  selectedRouteId: string;
  onSelectRoute: (routeId: string) => void;
}

const ALL = "";

function busCount(n: number | undefined): string {
  if (!n) return "none now";
  return n === 1 ? "1 bus" : `${n} buses`;
}

function matches(route: Route, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return (
    routeLabel(route).toLowerCase().startsWith(q) ||
    (route.long_name ?? "").toLowerCase().includes(q)
  );
}

/**
 * Route picker: click to see every route, or type a number or place to filter.
 * Follows the ARIA combobox pattern so arrow keys, Enter and Escape work.
 */
export function RoutePicker({ routes, activeByRoute, selectedRouteId, onSelectRoute }: Props) {
  const id = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [favorites, toggleFavorite] = useFavorites();

  const selected = routes.find((r) => r.route_id === selectedRouteId);
  const isFavorite = (routeId: string) => favorites.includes(routeId);
  // "All active routes" leads until the user types; then favorites, then everything else.
  const { options, favoriteCount } = useMemo(() => {
    const found = routes.filter((r) => matches(r, query)).map((r) => r.route_id);
    const favs = found.filter((rid) => favorites.includes(rid));
    const rest = found.filter((rid) => !favorites.includes(rid));
    const lead = query.trim() ? [] : [ALL];
    return { options: [...lead, ...favs, ...rest], favoriteCount: favs.length };
  }, [routes, query, favorites]);
  const firstFavorite = options[0] === ALL ? 1 : 0;
  const byId = useMemo(() => new Map(routes.map((r) => [r.route_id, r])), [routes]);

  function openList() {
    setQuery("");
    setActive(0);
    setOpen(true);
  }

  function choose(routeId: string) {
    onSelectRoute(routeId);
    setOpen(false);
    inputRef.current?.blur();
  }

  function moveTo(index: number) {
    const next = Math.max(0, Math.min(options.length - 1, index));
    setActive(next);
    document.getElementById(`${id}-opt-${next}`)?.scrollIntoView({ block: "nearest" });
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (!open) {
      if (e.key === "ArrowDown" || e.key === "Enter") {
        e.preventDefault();
        openList();
      }
      return;
    }
    if (e.key === "ArrowDown") moveTo(active + 1);
    else if (e.key === "ArrowUp") moveTo(active - 1);
    else if (e.key === "Enter" && options[active] !== undefined) choose(options[active]);
    else if (e.key === "Escape") setOpen(false);
    else return;
    e.preventDefault();
  }

  const closedText = selected
    ? selected.long_name
      ? tidyName(selected.long_name)
      : routeLabel(selected)
    : "All active routes";

  return (
    <div className="picker">
      <label className="field__label" htmlFor={`${id}-input`}>
        Route
      </label>
      <div className={`picker__box ${open ? "picker__box--open" : ""}`}>
        {selected && !open && <RouteBadge route={selected} />}
        <input
          ref={inputRef}
          id={`${id}-input`}
          className="picker__input"
          role="combobox"
          aria-expanded={open}
          aria-controls={`${id}-list`}
          aria-autocomplete="list"
          aria-activedescendant={open && options.length ? `${id}-opt-${active}` : undefined}
          autoComplete="off"
          spellCheck={false}
          placeholder="Type a route number or place"
          value={open ? query : closedText}
          onFocus={openList}
          onClick={() => !open && openList()}
          onBlur={() => setOpen(false)}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
          }}
          onKeyDown={onKeyDown}
        />
        {selected && !open && (
          <button
            type="button"
            className={`picker__star ${isFavorite(selected.route_id) ? "picker__star--on" : ""}`}
            aria-pressed={isFavorite(selected.route_id)}
            aria-label={`Favorite route ${routeLabel(selected)}`}
            title={isFavorite(selected.route_id) ? "Remove from favorites" : "Add to favorites"}
            onClick={() => toggleFavorite(selected.route_id)}
          >
            {isFavorite(selected.route_id) ? "★" : "☆"}
          </button>
        )}
        {selected && !open ? (
          <button
            type="button"
            className="picker__clear"
            aria-label="Show all routes"
            title="Show all routes"
            onClick={() => onSelectRoute(ALL)}
          >
            ×
          </button>
        ) : (
          <span className="picker__chevron" aria-hidden />
        )}
      </div>

      {open && (
        <ul className="picker__list" id={`${id}-list`} role="listbox">
          {options.length === 0 && <li className="picker__empty">No routes match "{query}"</li>}
          {options.map((routeId, i) => {
            const route = byId.get(routeId);
            // Group headings only when there are favorites to separate.
            const heading =
              favoriteCount > 0 && i === firstFavorite
                ? "Your favorites"
                : favoriteCount > 0 && i === firstFavorite + favoriteCount
                  ? "All routes"
                  : null;
            return [
              heading && (
                <li key={`h-${heading}`} role="presentation" className="picker__group">
                  {heading}
                </li>
              ),
              <li
                key={routeId || "all"}
                id={`${id}-opt-${i}`}
                role="option"
                aria-selected={routeId === selectedRouteId}
                className={`picker__option ${i === active ? "picker__option--active" : ""}`}
                // mousedown, not click: it fires before the input's blur closes the list.
                onMouseDown={(e) => {
                  e.preventDefault();
                  choose(routeId);
                }}
                onMouseEnter={() => setActive(i)}
              >
                {route ? (
                  <>
                    <RouteBadge route={route} />
                    <span>
                      {isFavorite(routeId) && (
                        <span className="picker__fav" aria-label="Favorite">
                          ★{" "}
                        </span>
                      )}
                      {route.long_name ? tidyName(route.long_name) : routeLabel(route)}
                    </span>
                    <span className="picker__count">{busCount(activeByRoute.get(routeId))}</span>
                  </>
                ) : (
                  <span className="picker__all">All active routes · every bus running now</span>
                )}
              </li>,
            ];
          })}
        </ul>
      )}
    </div>
  );
}
