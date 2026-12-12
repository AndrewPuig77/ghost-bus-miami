import { formatAge } from "../freshness";
import type { Connection } from "../useLiveVehicles";
import type { ServiceStatus } from "../useServiceStatus";

const POSITIONS_FEED = "gtfs-rt-vehicle-positions";

interface Props {
  service: ServiceStatus;
  connection: Connection;
  serverNow: number;
  shown: number;
}

export function StatusBar({ service, connection, serverNow, shown }: Props) {
  const { status, unreachable, mode } = service;
  const lastOk = status?.feeds[POSITIONS_FEED]?.last_ok;
  const parsed = lastOk ? Date.parse(lastOk) : NaN;
  const feedAgeS = Number.isNaN(parsed) ? null : (serverNow - parsed) / 1000;
  const healthy = !unreachable && connection === "live" && mode === "live";

  let message: string;
  if (unreachable) message = "Can't reach the server";
  else if (connection === "connecting") message = "Connecting…";
  else if (connection === "reconnecting") message = "Connection lost, reconnecting…";
  else if (feedAgeS === null) message = "Waiting for the first live update";
  else if (!healthy) message = `Live data delayed: last update ${formatAge(feedAgeS)}`;
  else message = `Live · updated ${formatAge(feedAgeS)}`;

  return (
    <div className={`status-bar ${healthy ? "" : "status-bar--warn"}`} role="status">
      <span className={`pulse ${healthy ? "" : "pulse--off"}`} aria-hidden />
      <span>{message}</span>
      <span className="status-bar__count">
        {shown} {shown === 1 ? "bus" : "buses"}
      </span>
    </div>
  );
}
