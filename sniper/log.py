"""轻量日志：同时输出到控制台和文件，带毫秒级时间戳。"""
from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

_ANSI = {
    "dim": "\033[2m",
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "cyan": "\033[36m",
    "bold": "\033[1m",
    "reset": "\033[0m",
}


def setup_console() -> None:
    """Windows 控制台默认可能是 GBK，统一成 UTF-8，避免中文/符号报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


class Logger:
    def __init__(self, file_path: str | Path | None = None, color: bool | None = None):
        self._fh = None
        if file_path is not None:
            p = Path(file_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(p, "a", encoding="utf-8")
        if color is None:
            color = bool(getattr(sys.stdout, "isatty", lambda: False)())
        self.color = color

    def close(self) -> None:
        if self._fh:
            try:
                self._fh.close()
            finally:
                self._fh = None

    def _emit(self, level: str, tag: str, msg: str, c: str) -> None:
        now = datetime.now()
        ts = now.strftime("%H:%M:%S.") + f"{now.microsecond // 1000:03d}"
        plain = f"[{ts}] {tag} {msg}"
        if self._fh:
            self._fh.write(f"[{now.strftime('%Y-%m-%d')} {ts}] [{level}] {msg}\n")
            self._fh.flush()
        if self.color:
            print(f"{_ANSI['dim']}[{ts}]{_ANSI['reset']} {_ANSI[c]}{tag}{_ANSI['reset']} {msg}", flush=True)
        else:
            print(f"{plain}", flush=True)

    def info(self, msg: str) -> None:
        self._emit("INFO", "·", msg, "cyan")

    def ok(self, msg: str) -> None:
        self._emit("OK", "✔", msg, "green")

    def warn(self, msg: str) -> None:
        self._emit("WARN", "!", msg, "yellow")

    def error(self, msg: str) -> None:
        self._emit("ERROR", "✘", msg, "red")

    def stage(self, msg: str) -> None:
        self._emit("STAGE", "»", msg, "bold")


def fmt_s(ms: float) -> str:
    return f"{ms / 1000.0:.2f}s"


def stopwatch() -> float:
    return time.perf_counter()
