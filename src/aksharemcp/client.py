from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class RateLimiter:
    min_interval_seconds: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _last_ts: float = 0.0

    def wait(self) -> None:
        if self.min_interval_seconds <= 0:
            return
        with self._lock:
            now = time.time()
            sleep_s = self.min_interval_seconds - (now - self._last_ts)
            if sleep_s > 0:
                time.sleep(sleep_s)
            self._last_ts = time.time()


class AkshareClient:
    def __init__(self, *, min_interval_seconds: float = 0.0):
        self._rate_limiter = RateLimiter(min_interval_seconds=min_interval_seconds)
        self._ak = None

    def _get_ak(self):
        if self._ak is not None:
            return self._ak
        try:
            import akshare as ak
        except Exception as e:  # pragma: no cover
            raise RuntimeError(f"Failed to import `akshare`: {e}") from e
        self._ak = ak
        return self._ak

    def get_api(self, api_name: str) -> Callable[..., Any]:
        ak = self._get_ak()
        fn = getattr(ak, api_name, None)
        if fn is None or not callable(fn):
            raise AttributeError(f"Unknown AKShare API: {api_name}")
        return fn

    def call(self, api_name: str, params: dict[str, Any]) -> Any:
        self._rate_limiter.wait()
        fn = self.get_api(api_name)
        return fn(**params)
