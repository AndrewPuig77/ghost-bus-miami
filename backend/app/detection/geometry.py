"""Linear referencing: where a point sits along a route's path, in metres from its start.

Coordinates are projected onto a flat local plane (accurate to well under 1% across a
county), so everything here is plain Python arithmetic.
"""

import bisect
import math
from collections.abc import Sequence

M_PER_DEG_LAT = 110_574.0
M_PER_DEG_LON_EQUATOR = 111_320.0

# Among candidate positions this much farther from the point than the closest one, the
# earliest along the path wins. Paths that loop back past the same corner otherwise match
# the wrong pass.
TIE_M = 20.0


class Path:
    """A polyline in metres, with each vertex's distance from the start."""

    def __init__(self, coords: Sequence[tuple[float, float]]) -> None:
        if len(coords) < 2:
            raise ValueError("a path needs at least two points")
        lat0 = sum(lat for _, lat in coords) / len(coords)
        self.lon0 = coords[0][0]
        self.lat0 = coords[0][1]
        self.kx = M_PER_DEG_LON_EQUATOR * math.cos(math.radians(lat0))
        self.points = [self.project(lon, lat) for lon, lat in coords]
        self.cumulative = [0.0]
        for (x1, y1), (x2, y2) in zip(self.points, self.points[1:], strict=False):
            self.cumulative.append(self.cumulative[-1] + math.hypot(x2 - x1, y2 - y1))

    @property
    def length(self) -> float:
        return self.cumulative[-1]

    def project(self, lon: float, lat: float) -> tuple[float, float]:
        return ((lon - self.lon0) * self.kx, (lat - self.lat0) * M_PER_DEG_LAT)

    def locate(
        self, lon: float, lat: float, lo: float = 0.0, hi: float = math.inf
    ) -> tuple[float, float]:
        """The point's position along the path within [lo, hi].

        Returns (metres along the path, metres between the point and the path).
        """
        lo = max(0.0, lo)
        hi = min(self.length, hi)
        if hi < lo:
            lo = hi
        px, py = self.project(lon, lat)
        first = max(0, bisect.bisect_right(self.cumulative, lo) - 1)
        last = min(len(self.points) - 2, bisect.bisect_left(self.cumulative, hi))

        candidates: list[tuple[float, float]] = []
        for i in range(first, last + 1):
            (x1, y1), (x2, y2) = self.points[i], self.points[i + 1]
            seg_start, seg_len = self.cumulative[i], self.cumulative[i + 1] - self.cumulative[i]
            if seg_len == 0:
                t = 0.0
            else:
                t = ((px - x1) * (x2 - x1) + (py - y1) * (y2 - y1)) / (seg_len * seg_len)
            # Clamp to the part of this segment inside the window.
            along = min(max(seg_start + max(0.0, min(1.0, t)) * seg_len, lo), hi)
            frac = 0.0 if seg_len == 0 else (along - seg_start) / seg_len
            x, y = x1 + frac * (x2 - x1), y1 + frac * (y2 - y1)
            candidates.append((along, math.hypot(px - x, py - y)))

        best = min(offset for _, offset in candidates)
        return min(c for c in candidates if c[1] <= best + TIE_M)

    def straight_distance(self, a: tuple[float, float], b: tuple[float, float]) -> float:
        """Metres between two (lon, lat) points."""
        (x1, y1), (x2, y2) = self.project(*a), self.project(*b)
        return math.hypot(x2 - x1, y2 - y1)
