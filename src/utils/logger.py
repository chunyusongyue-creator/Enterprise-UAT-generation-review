"""Structured logger with file and console output."""

import logging
import os
from datetime import datetime
from typing import Any


class StructuredLogger:
    """Structured logger that writes to both file and console.

    Each node logs its start/end with context data for traceability.
    """

    _instances: dict[str, "StructuredLogger"] = {}

    def __new__(cls, name: str = "agent", log_file: str | None = None,
                level: str = "INFO") -> "StructuredLogger":
        if name not in cls._instances:
            instance = super().__new__(cls)
            instance._init_logger(name, log_file, level)
            cls._instances[name] = instance
        return cls._instances[name]

    def _init_logger(self, name: str, log_file: str | None, level: str) -> None:
        self.logger = logging.getLogger(name)
        self.logger.setLevel(getattr(logging, level.upper(), logging.INFO))
        # avoid duplicate handlers on re-init
        if self.logger.handlers:
            return

        fmt = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        # console handler
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        self.logger.addHandler(ch)

        # file handler
        if log_file:
            os.makedirs(os.path.dirname(log_file) or ".", exist_ok=True)
            fh = logging.FileHandler(log_file, encoding="utf-8")
            fh.setFormatter(fmt)
            self.logger.addHandler(fh)

    # ------------------------------------------------------------------ #
    #  convenience methods                                               #
    # ------------------------------------------------------------------ #
    def log_node_start(self, node_name: str, context: dict[str, Any] | None = None) -> None:
        self.info(">> Node START: %s | %s", node_name, context or {})

    def log_node_end(self, node_name: str, result: dict[str, Any] | None = None) -> None:
        self.info("<< Node END: %s | %s", node_name, result or {})

    def debug(self, msg: str, *args: Any) -> None:
        self.logger.debug(msg, *args)

    def info(self, msg: str, *args: Any) -> None:
        self.logger.info(msg, *args)

    def warning(self, msg: str, *args: Any) -> None:
        self.logger.warning(msg, *args)

    def error(self, msg: str, *args: Any) -> None:
        self.logger.error(msg, *args)

    def exception(self, msg: str, *args: Any) -> None:
        self.logger.exception(msg, *args)


def get_logger(name: str = "agent", log_file: str | None = None,
               level: str = "INFO") -> StructuredLogger:
    """Get or create a singleton logger instance."""
    return StructuredLogger(name, log_file, level)
