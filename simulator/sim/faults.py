import time

# type -> (default intensity, minimum, maximum, unit)
CATALOG = {
    "latency": (800, 50, 5000, "ms added per request"),
    "unavailable": (1, 1, 1, "on"),
    "error_rate": (50, 1, 100, "% of requests failing"),
    "memory_pressure": (3, 1, 10, "MB leaked per second"),
    "traffic_spike": (6, 2, 20, "x normal load"),
    "suspicious_logins": (8, 1, 30, "failed logins per second"),
}


class Faults:
    def __init__(self) -> None:
        self._active: dict[str, tuple[float, float]] = {}  # type -> (intensity, expires)

    def set(self, kind: str, intensity: float, duration_s: float) -> None:
        self._active[kind] = (intensity, time.monotonic() + duration_s)

    def clear(self) -> None:
        self._active.clear()

    def get(self, kind: str) -> float | None:
        entry = self._active.get(kind)
        if not entry:
            return None
        if time.monotonic() >= entry[1]:
            del self._active[kind]
            return None
        return entry[0]

    def view(self) -> list[dict]:
        return [{"type": k, "intensity": v, "remaining_s": round(expires - time.monotonic())}
                for k, (v, expires) in list(self._active.items()) if self.get(k) is not None]
