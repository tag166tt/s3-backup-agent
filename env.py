import os


def env(name: str, default: str | None = None) -> str | None:
    """Gets an environment variable or returns a default value.

    Args:
        name: The name of the environment variable.
        default: The default value to return if the environment variable is not set or empty.

    Returns:
        The value of the environment variable, or the default value if it's not set or empty.
    """
    v = os.getenv(name)
    return v if v is not None and v != "" else default


def env_bool(name: str, default: bool = False) -> bool:
    """Gets an environment variable as a boolean.

    Args:
        name: The name of the environment variable.
        default: The default value to return if the environment variable is not set.

    Returns:
        True if the environment variable is '1', 'true', 'yes', 'y', or 'on' (case-insensitive).
        Otherwise, returns False.
    """
    v = env(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "y", "on"}


def env_int(name: str, default: int) -> int:
    """Gets an environment variable as an integer.

    Args:
        name: The name of the environment variable.
        default: The default value to return if the environment variable is not set.

    Returns:
        The environment variable value as an integer.

    Raises:
        SystemExit: If the environment variable exists but is not a valid integer.
    """
    v = env(name)
    if v is None:
        return default
    try:
        return int(v)
    except ValueError:
        raise SystemExit(f"Invalid int for {name}: {v!r}")
