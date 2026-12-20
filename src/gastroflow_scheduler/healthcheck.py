"""Container health check: the heartbeat file must exist and be fresh. No Redis call."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from gastroflow_scheduler.config import Settings

_DEFAULTS = Settings.model_fields


def main() -> int:
    """Check the heartbeat file.

    Returns:
        0 when the file exists and is younger than the maximum age, otherwise 1.
    """
    path = Path(os.environ.get("HEARTBEAT_FILE", _DEFAULTS["heartbeat_file"].default))
    try:
        max_age = float(
            os.environ.get(
                "HEARTBEAT_MAX_AGE_SECONDS", _DEFAULTS["heartbeat_max_age_seconds"].default
            )
        )
        age = time.time() - path.stat().st_mtime
    except (OSError, ValueError):
        return 1
    return 0 if age <= max_age else 1


if __name__ == "__main__":
    sys.exit(main())
