import os
import typer
from pathlib import Path
from ndev.common.constants import LOGS_DIR, PHP_DIR, CURRENT_LINK
from ndev.common.logger import logger
from ndev.linux.runtime.sockets import get_major_minor


def resolve_log_path(target: str) -> Path:
    t = target.lower().strip()

    # 1. phpMyAdmin
    if t in ["pma", "phpmyadmin"]:
        return LOGS_DIR / "phpmyadmin.log"

    # 2. Mailpit
    if t == "mailpit":
        return LOGS_DIR / "mailpit.log"

    # 3. Nginx
    if t.startswith("nginx"):
        if ":" in t:
            sub = t.split(":", 1)[1]
            return Path(f"/var/log/nginx/{sub}.log")
        for c in [Path("/var/log/nginx/error.log"), Path("/var/log/nginx/access.log"), LOGS_DIR / "nginx.log"]:
            if c.exists():
                return c
        return Path("/var/log/nginx/error.log")

    # 4. MariaDB / MySQL
    if t in ["mariadb", "mysql"]:
        for c in [Path("/var/log/mariadb/mariadb.log"), Path("/var/log/mysql/error.log"), Path("/var/log/mysql.log"), LOGS_DIR / "mariadb.log"]:
            if c.exists():
                return c
        return Path("/var/log/mariadb/mariadb.log")

    # 5. Dynamic Module
    mod_log = LOGS_DIR / f"{t}.log"
    if mod_log.exists():
        return mod_log

    # 6. PHP-FPM version
    mm = get_major_minor(target)
    fpm_candidates = [
        LOGS_DIR / f"php-fpm-{mm}.log",
        PHP_DIR / target / "var" / "log" / "php-fpm.log",
        LOGS_DIR / f"php-{target}.log",
    ]
    for c in fpm_candidates:
        if c.exists():
            return c

    return fpm_candidates[0]


def logs_cmd(
    target: str = typer.Argument(None, help="Service or PHP version to view logs for (e.g. 8.4, nginx, pma, mailpit)"),
    lines: int = typer.Option(50, "--lines", "-n", help="Number of lines to display")
):
    """View service or PHP-FPM logs."""
    if not target:
        if CURRENT_LINK.exists() or CURRENT_LINK.is_symlink():
            try:
                target = CURRENT_LINK.resolve().name
            except Exception:
                pass

    if not target:
        from ndev.common.utils import get_version_or_prompt
        try:
            target = get_version_or_prompt(None, "Service or PHP version to view logs")
        except Exception:
            pass

    if not target:
        logger.error("No service or PHP version specified.")
        raise typer.Exit(code=1)

    log_file = resolve_log_path(target)
    if not log_file or not log_file.exists():
        logger.error(f"No log file found for '{target}' (checked {log_file}).")
        raise typer.Exit(code=1)

    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as f:
            content = f.readlines()

        last_lines = content[-lines:] if lines > 0 else content
        logger.info(f"Showing last {len(last_lines)} lines of {log_file}:")
        for line in last_lines:
            print(line, end="")
    except Exception as e:
        logger.error(f"Failed to read log file: {e}")
        raise typer.Exit(code=1)
