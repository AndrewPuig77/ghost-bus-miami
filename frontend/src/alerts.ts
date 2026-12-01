// Commute alerts: browser push subscription and the alerts API.
//
// A browser's push endpoint is its identity (there are no accounts), so it is only ever
// sent in request bodies.

import { useEffect, useState } from "react";

import type { Departure, Route } from "./api";

export interface SavedAlert {
  id: number;
  route_id: string;
  stop_id: string;
  direction_id: number | null;
  window_start: string; // "07:30"
  window_end: string;
  weekdays: number[]; // 1 = Monday ... 7 = Sunday
  short_name: string | null;
  long_name: string | null;
  color: string | null;
  text_color: string | null;
  stop_name: string | null;
}

export type BadgeRoute = Pick<Route, "route_id" | "short_name" | "color" | "text_color">;

const CHANGED = "ghostbus:alerts-changed";
const WINDOW_MIN = 15;

function supported(): boolean {
  return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}

// The server's public key, fetched once; null when alerts are off or unsupported here.
let keyRequest: Promise<string | null> | null = null;
function publicKey(): Promise<string | null> {
  keyRequest ??= supported()
    ? fetch("/api/alerts/key")
        .then((r) => (r.ok ? r.json() : null))
        .then((body: { public_key: string } | null) => body?.public_key ?? null)
        .catch(() => null)
    : Promise.resolve(null);
  return keyRequest;
}

/** Whether this browser and server can do alerts (hide the buttons otherwise). */
export function useAlertsAvailable(): boolean {
  const [available, setAvailable] = useState(false);
  useEffect(() => {
    let live = true;
    publicKey().then((key) => live && setAvailable(key !== null));
    return () => {
      live = false;
    };
  }, []);
  return available;
}

function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const base64 = (base64url + "=".repeat((4 - (base64url.length % 4)) % 4))
    .replace(/-/g, "+")
    .replace(/_/g, "/");
  const raw = atob(base64);
  const bytes = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

async function existingSubscription(): Promise<PushSubscription | null> {
  if (!supported()) return null;
  const registration = await navigator.serviceWorker.getRegistration();
  return registration ? registration.pushManager.getSubscription() : null;
}

async function subscribe(): Promise<PushSubscription> {
  const key = await publicKey();
  if (!key) throw new Error("Alerts aren't available here.");
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    throw new Error("Notifications are blocked. Allow them for this site, then try again.");
  }
  const registration = await navigator.serviceWorker.register("/sw.js");
  await navigator.serviceWorker.ready;
  return (
    (await registration.pushManager.getSubscription()) ??
    registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: keyBytes(key),
    })
  );
}

async function post(path: string, body: unknown): Promise<Response> {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = await response.json().then((b) => b?.detail).catch(() => null);
    throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status})`);
  }
  return response;
}

// Clock fields of a time in Miami, whatever the viewer's own time zone.
function miamiParts(date: Date): { weekday: number; minutes: number } {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  const weekday = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].indexOf(get("weekday")) + 1;
  return { weekday, minutes: Number(get("hour")) * 60 + Number(get("minute")) };
}

function hhmm(minutes: number): string {
  const m = Math.min(Math.max(minutes, 0), 23 * 60 + 59);
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
}

/** Save an alert for this bus: same stop, around the same time, on the same kind of day. */
export async function alertForDeparture(departure: Departure, stopId: string): Promise<void> {
  const subscription = (await subscribe()).toJSON();
  const { weekday, minutes } = miamiParts(new Date(departure.scheduled_at));
  const weekdays = weekday <= 5 ? [1, 2, 3, 4, 5] : [weekday];
  await post("/api/alerts", {
    subscription: { endpoint: subscription.endpoint, keys: subscription.keys },
    route_id: departure.route.route_id,
    stop_id: stopId,
    direction_id: departure.direction_id,
    window_start: hhmm(minutes - WINDOW_MIN),
    window_end: hhmm(minutes + WINDOW_MIN),
    weekdays,
  });
  window.dispatchEvent(new Event(CHANGED));
}

export async function listAlerts(): Promise<SavedAlert[]> {
  const subscription = await existingSubscription();
  if (!subscription) return [];
  return (await post("/api/alerts/list", { endpoint: subscription.endpoint })).json();
}

export async function deleteAlert(id: number): Promise<void> {
  const subscription = await existingSubscription();
  if (!subscription) return;
  await post(`/api/alerts/${id}/delete`, { endpoint: subscription.endpoint });
  window.dispatchEvent(new Event(CHANGED));
}

/** This browser's saved alerts, refreshed whenever one is added or removed. */
export function useSavedAlerts(enabled: boolean): SavedAlert[] {
  const [alerts, setAlerts] = useState<SavedAlert[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    const load = () =>
      listAlerts()
        .then((a) => live && setAlerts(a))
        .catch(console.warn);
    load();
    window.addEventListener(CHANGED, load);
    return () => {
      live = false;
      window.removeEventListener(CHANGED, load);
    };
  }, [enabled]);
  return alerts;
}

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function describeDays(weekdays: number[]): string {
  const key = weekdays.join(",");
  if (key === "1,2,3,4,5") return "Weekdays";
  if (key === "6,7") return "Weekends";
  if (key === "1,2,3,4,5,6,7") return "Every day";
  return weekdays.map((d) => DAY_NAMES[d - 1]).join(", ");
}
