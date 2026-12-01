# -*- coding: utf-8 -*-
"""Atomic file replacement with a bounded Windows sharing-violation retry.

On Windows ``os.replace`` can briefly fail with ``PermissionError`` when an
external process (indexer, antivirus, editor watcher) has the destination open
without delete sharing.  The write itself is already complete in the temporary
file, so retrying the replace is safe and preserves the atomic contract.  The
retry is deliberately bounded and the final error is re-raised unchanged.
"""
from __future__ import annotations

import os
import time

DEFAULT_ATTEMPTS = 5
DEFAULT_DELAY_SECONDS = 0.05


def replace_with_retry(source, destination, *,
                       attempts: int = DEFAULT_ATTEMPTS,
                       delay: float = DEFAULT_DELAY_SECONDS) -> None:
    """Replace ``destination`` atomically, retrying only transient PermissionError."""
    attempts = max(1, int(attempts))
    delay = max(0.0, float(delay))
    for attempt in range(attempts):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt + 1 >= attempts:
                raise
            time.sleep(delay)
