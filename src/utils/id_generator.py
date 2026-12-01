"""ID generator for unique Requirement and Test Case IDs."""

import threading


class IDGenerator:
    """Thread-safe sequential ID generator.

    Produces IDs in the format ``REQ-001``, ``SCN-001``, ``TC-001``.
    """

    _instance: "IDGenerator | None" = None
    _lock = threading.Lock()

    def __new__(cls) -> "IDGenerator":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._counters = {}
        return cls._instance

    def _next(self, prefix: str) -> str:
        if prefix not in self._counters:
            self._counters[prefix] = 0
        self._counters[prefix] += 1
        return f"{prefix}-{self._counters[prefix]:03d}"

    def next_requirement_id(self) -> str:
        return self._next("REQ")

    def next_scenario_id(self) -> str:
        return self._next("SCN")

    def next_case_id(self) -> str:
        return self._next("TC")

    def reset(self) -> None:
        """Reset all counters (useful for testing)."""
        self._counters = {}
