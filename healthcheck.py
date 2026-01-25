from datetime import datetime, timezone
import os
from pathlib import Path
import sys

HEALTH_FILE = Path(os.getenv("HEALTHCHECK_FILE", "/tmp/last_success"))
MAX_AGE_SECONDS = int(os.getenv("HEALTHCHECK_MAX_AGE_SECONDS", "7200"))


def main() -> int:
    """Checks the age of the health check file.

    Returns:
        0 if the health check file exists and is younger than MAX_AGE_SECONDS.
        Otherwise, returns 1.
    """
    if not HEALTH_FILE.exists():
        return 1
    try:
        ts = datetime.fromisoformat(HEALTH_FILE.read_text().strip())
    except Exception:
        return 1

    age = (datetime.now(timezone.utc) - ts).total_seconds()
    return 0 if age <= MAX_AGE_SECONDS else 1


if __name__ == "__main__":
    sys.exit(main())
