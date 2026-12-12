import { useRef } from "react";
import { useMapEvents } from "react-leaflet";

interface Props {
  /** A tap on empty map while a popup was open: that popup just closed. */
  onClosePopup: () => void;
  /** A tap on empty map otherwise. */
  onEmptyTap: () => void;
}

// Leaflet closes an open popup just before it reports the click that caused it.
const SAME_TAP_MS = 300;

/**
 * Taps on the empty map. Leaflet only reports a click when the pointer didn't move, so
 * dragging and swiping still pan the map. Bus and stop dots don't pass their clicks on.
 */
export function MapTap({ onClosePopup, onEmptyTap }: Props) {
  const popupClosedAt = useRef(0);
  useMapEvents({
    popupclose: () => {
      popupClosedAt.current = performance.now();
    },
    click: () => {
      if (performance.now() - popupClosedAt.current < SAME_TAP_MS) onClosePopup();
      else onEmptyTap();
    },
  });
  return null;
}
