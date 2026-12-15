from pathlib import Path
from ndev.common.constants import RUN_DIR

def get_major_minor(version: str) -> str:
    parts = str(version).split(".")
    if len(parts) >= 2:
        return f"{parts[0]}{parts[1]}"
    return str(version)

def get_legacy_socket_path(version: str) -> Path:
    """Return the shared major.minor UNIX socket symlink path for Nginx vhosts (e.g. php84.sock)."""
    mm = get_major_minor(version)
    return RUN_DIR / f"php{mm}.sock"

def get_socket_path(version: str) -> Path:
    """Return the version-specific UNIX socket path for a PHP version (e.g. php-8.4.27.sock)."""
    return RUN_DIR / f"php-{version}.sock"

def get_pid_path(version: str) -> Path:
    """Return the version-specific PID file path for a PHP-FPM daemon (e.g. php-fpm-8.4.27.pid)."""
    return RUN_DIR / f"php-fpm-{version}.pid"
