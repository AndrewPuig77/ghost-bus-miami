import { useEffect, useState } from "react";

import { fetchStatus, type LiveMode, type StatusResponse } from "./api";

const POLL_MS = 30_000;

export interface ServiceStatus {
  status: StatusResponse | null;
  unreachable: boolean; // the API itself didn't answer
  mode: LiveMode | null; // null until the first answer
}

/** Polls /api/status: feed health and whether the site should be in fallback mode. */
export function useServiceStatus(): ServiceStatus {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [unreachable, setUnreachable] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const load = () =>
      fetchStatus(controller.signal)
        .then((s) => {
          setStatus(s);
          setUnreachable(false);
        })
        .catch((err: unknown) => {
          if (!controller.signal.aborted) setUnreachable(true);
          if (!(err instanceof DOMException)) console.warn(err);
        });
    load();
    const id = window.setInterval(load, POLL_MS);
    return () => {
      controller.abort();
      window.clearInterval(id);
    };
  }, []);

  const mode = unreachable ? "down" : (status?.mode ?? null);
  return { status, unreachable, mode };
}
