// Small preferences kept in this browser. Storage can be unavailable (private mode,
// blocked cookies), so every access is allowed to fail quietly.

import { useEffect, useState } from "react";

const PREFIX = "ghostbus:";

export function load<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(PREFIX + key);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}

export function save(key: string, value: unknown): void {
  try {
    localStorage.setItem(PREFIX + key, JSON.stringify(value));
  } catch {
    // Not saved; the app still works for this visit.
  }
}

// Favorite routes, shared by every component that shows them.
const FAVORITES = "favorites";
const listeners = new Set<(ids: string[]) => void>();

export function useFavorites(): [string[], (routeId: string) => void] {
  const [ids, setIds] = useState<string[]>(() => load<string[]>(FAVORITES, []));
  useEffect(() => {
    listeners.add(setIds);
    return () => {
      listeners.delete(setIds);
    };
  }, []);
  const toggle = (routeId: string) => {
    const current = load<string[]>(FAVORITES, []);
    const next = current.includes(routeId)
      ? current.filter((id) => id !== routeId)
      : [...current, routeId];
    save(FAVORITES, next);
    listeners.forEach((l) => l(next));
  };
  return [ids, toggle];
}
