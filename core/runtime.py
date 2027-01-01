"""Shared runtime helpers: rotating logging, safe daemon supervisor, cache, boost log, SHA-256."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import logging.handlers
import threading
import time
from pathlib import Path
from typing import Any, Callable


def setup_logger(log_path: Path, name: str = "bonjohr", max_bytes: int = 1_048_576, backup_count: int = 2) -> logging.Logger:
    """Create a thread-safe rotating file logger capped near max_bytes * (backup_count + 1)."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            log_path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(threadName)s: %(message)s")
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())
    return logger


def start_safe_daemon(
    name: str,
    fn: Callable[[], None],
    logger: logging.Logger | None = None,
    restart_delay: float = 5.0,
) -> threading.Thread:
    """Run a daemon function inside a restarting supervisor so one exception never kills it silently."""
    def _runner() -> None:
        while True:
            try:
                fn()
                return
            except Exception:
                if logger is not None:
                    logger.exception("Daemon %s crashed; restarting in %.1fs", name, restart_delay)
                time.sleep(max(1.0, restart_delay))

    t = threading.Thread(target=_runner, name=name, daemon=True)
    t.start()
    return t


class TTLCache:
    """Thread-safe key/value TTL cache."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict[str, tuple[float, Any]] = {}

    def get(self, key: str, ttl: float, loader: Callable[[], Any]) -> Any:
        now = time.time()
        with self._lock:
            entry = self._data.get(key)
            if entry and now - entry[0] < ttl:
                return entry[1]
        val = loader()
        with self._lock:
            self._data[key] = (now, val)
        return val

    def pop(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)


class BoostLog:
    """Shared JSONL log for Auto Game Mode, boosts, and benchmark snapshots."""

    def __init__(self, path: Path, max_entries: int = 200) -> None:
        self._path = path
        self._max_entries = max(20, max_entries)
        self._lock = threading.Lock()

    def append(self, kind: str, details: dict[str, Any]) -> dict[str, Any]:
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "kind": kind,
            **details,
        }
        try:
            with self._lock:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                lines: list[str] = []
                if self._path.exists():
                    lines = self._path.read_text(encoding="utf-8", errors="ignore").splitlines()[-(self._max_entries - 1):]
                lines.append(json.dumps(rec))
                self._path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:
            pass
        return rec

    def read(self, limit: int = 40) -> list[dict[str, Any]]:
        try:
            if not self._path.exists():
                return []
            lines = self._path.read_text(encoding="utf-8", errors="ignore").splitlines()[-max(1, limit):]
            out: list[dict[str, Any]] = []
            for ln in reversed(lines):
                try:
                    out.append(json.loads(ln))
                except Exception:
                    continue
            return out
        except Exception:
            return []


def verify_sha256(file_path: Path, expected_hex: str) -> bool:
    """Verify a file's SHA-256 digest in constant time."""
    expected = (expected_hex or "").strip().lower()
    if len(expected) != 64:
        return False
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return hmac.compare_digest(h.hexdigest().lower(), expected)


def extract_checksum_for_asset(sums_text: str, asset_name: str) -> str:
    """Find the SHA-256 hex digest for asset_name inside a SHA256SUMS file."""
    target = (asset_name or "").strip()
    if not target or not sums_text:
        return ""
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and len(parts[0]) == 64:
            fname = parts[-1].lstrip("*")
            if fname == target:
                return parts[0].lower()
    return ""
