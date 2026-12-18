"""
Per-process application log files (audit 2026-12-18).

Why this exists: the server's and worker's module logs (trade decisions, vetoes, entry-rule
reverts, swallowed-error reports) only reached a file when server_watchdog.py happened to
be the one that launched the process and captured its console. Launched any other way,
everything went to a console window and was lost. The worker additionally only attached a
file handler to its own "worker" logger, so broadcaster messages never reached worker.log.

install_file_logging(name) attaches one rotating file handler to the ROOT logger of the
current process, writing <app>/logs/<name>.log. One file per process, because on Windows a
rotating handler cannot rename a file another process holds open -- that is how
server_watchdog.log.2 grew to 104 MB past its 5 MB cap. A rotation that still fails here is
skipped and retried later instead of breaking logging.
"""
import logging
import os
from logging.handlers import RotatingFileHandler

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG_DIR = os.path.join(APP_DIR, "logs")
_MARK = "_kalshi_app_file_log"


class SafeRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler that survives a failed rollover (Windows file locks)."""

    def doRollover(self):
        try:
            super().doRollover()
        except OSError:
            # Another process holds the file, or the rename was refused. Keep writing to
            # the current file and try again at the next size check.
            try:
                if self.stream is None:
                    self.stream = self._open()
            except OSError:
                pass


def install_file_logging(name: str, level: int = logging.INFO, log_dir: str = None,
                         max_bytes: int = 20 * 1024 * 1024, backup_count: int = 5) -> str:
    """Attach <log_dir>/<name>.log to the root logger once per process. Returns the path.
    Safe to call more than once; never raises."""
    log_dir = log_dir or LOG_DIR
    path = os.path.join(log_dir, f"{name}.log")
    try:
        root = logging.getLogger()
        for h in root.handlers:
            if getattr(h, _MARK, None) == path:
                return path
        os.makedirs(log_dir, exist_ok=True)
        handler = SafeRotatingFileHandler(path, maxBytes=max_bytes, backupCount=backup_count,
                                          encoding="utf-8", delay=True)
        setattr(handler, _MARK, path)
        handler.setLevel(level)
        handler.setFormatter(logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s"))
        root.addHandler(handler)
        if root.level == logging.NOTSET or root.level > level:
            root.setLevel(level)
    except Exception:
        pass
    return path
