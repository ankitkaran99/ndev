"""
Unified service management runtime for Linux ndev.
Provides cross-distro coordination for Nginx, MariaDB, phpMyAdmin,
PHP-FPM pool daemons, and dynamic modules.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple

from ndev.common.constants import PHP_DIR, CURRENT_LINK
from ndev.common.logger import logger
from ndev.common.modules import get_module_manager
from ndev.common.utils import which_binary


def resolve_system_service_name(service: str) -> str:
    """Resolve service name aliases across Linux distros (e.g. mariadb/mysql, redis/redis-server)."""
    s = service.lower().strip()
    if s in ["mariadb", "mysql"]:
        for name in ["mariadb", "mysql"]:
            if shutil.which("systemctl"):
                res = subprocess.run(["systemctl", "list-unit-files", f"{name}.service"], capture_output=True, text=True)
                if name in res.stdout:
                    return name
            elif Path(f"/etc/init.d/{name}").exists():
                return name
        return "mariadb"

    if s in ["redis", "redis-server"]:
        for name in ["redis", "redis-server"]:
            if shutil.which("systemctl"):
                res = subprocess.run(["systemctl", "list-unit-files", f"{name}.service"], capture_output=True, text=True)
                if name in res.stdout:
                    return name
            elif Path(f"/etc/init.d/{name}").exists():
                return name
        return "redis"

    return s


def is_system_service(service: str) -> bool:
    """Return True if the service is a recognized system daemon (nginx, mariadb, mysql)."""
    return service.lower().strip() in ["nginx", "mariadb", "mysql"]


def system_service_exists(service: str) -> bool:
    """Check if a system service is installed on the host."""
    resolved = resolve_system_service_name(service)
    if shutil.which("systemctl"):
        res = subprocess.run(["systemctl", "list-unit-files", f"{resolved}.service"], capture_output=True, text=True)
        if resolved in res.stdout:
            return True
    return (
        Path(f"/etc/init.d/{resolved}").exists()
        or bool(which_binary(resolved))
        or (resolved == "mariadb" and bool(which_binary("mariadbd") or which_binary("mysqld")))
    )


def system_service_status(service: str) -> Dict[str, Any]:
    """Get status of a system service."""
    resolved = resolve_system_service_name(service)
    exists = system_service_exists(resolved)
    if not exists:
        return {"service": resolved, "installed": False, "running": False, "status": "NOT INSTALLED"}

    if shutil.which("systemctl"):
        res = subprocess.run(["systemctl", "is-active", "--quiet", resolved])
        running = (res.returncode == 0)
    elif shutil.which("service"):
        res = subprocess.run(["service", resolved, "status"], capture_output=True)
        running = (res.returncode == 0)
    else:
        running = False

    return {
        "service": resolved,
        "installed": True,
        "running": running,
        "status": "RUNNING" if running else "STOPPED"
    }


def execute_system_service_action(service: str, action: str) -> Tuple[bool, str]:
    """Execute a systemctl/service action with sudo if unprivileged."""
    resolved = resolve_system_service_name(service)

    # For Nginx reload/restart, validate configuration first
    nginx_bin = which_binary("nginx")
    if resolved == "nginx" and action in ["reload", "restart"]:
        if nginx_bin:
            t_res = subprocess.run([nginx_bin, "-t"], capture_output=True, text=True)
            if t_res.returncode != 0:
                err = t_res.stderr.strip() or t_res.stdout.strip()
                return False, f"Nginx configuration test failed:\n{err}"

    cmd = []
    if os.geteuid() != 0 and shutil.which("sudo"):
        cmd.append("sudo")

    if shutil.which("systemctl"):
        cmd.extend(["systemctl", action, resolved])
    elif shutil.which("service"):
        cmd.extend(["service", resolved, action])
    else:
        return False, f"Neither systemctl nor service found to manage {resolved}"

    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0:
            return True, f"Successfully executed '{action}' on {resolved}"
        err = res.stderr.strip() or res.stdout.strip()
        return False, f"Failed to execute '{action}' on {resolved}: {err}"
    except Exception as e:
        return False, f"Error managing {resolved}: {e}"


def get_installed_php_versions() -> List[str]:
    """Return sorted list of installed PHP version numbers."""
    versions = []
    if PHP_DIR.exists():
        for d in PHP_DIR.iterdir():
            if d.is_dir() and (d / "bin" / "php").exists():
                versions.append(d.name)
    from packaging.version import parse as parse_version
    try:
        return sorted(versions, key=lambda v: parse_version(v))
    except Exception:
        return sorted(versions)


def get_active_php_version() -> Optional[str]:
    """Return the name of the currently active PHP version or None."""
    if CURRENT_LINK.exists() or CURRENT_LINK.is_symlink():
        try:
            return CURRENT_LINK.resolve().name
        except Exception:
            pass
    return None


def start_service(target: str) -> Tuple[bool, str]:
    """Start the specified service, module, PHP version, or 'all'."""
    t = target.lower().strip()

    if t in ["pma", "phpmyadmin"]:
        from ndev.linux.runtime.pma import start_pma
        start_pma()
        return True, "phpMyAdmin started"

    if is_system_service(t):
        return execute_system_service_action(t, "start")

    # Dynamic module
    mod = get_module_manager().get_module(t)
    if mod:
        if not mod.is_installed():
            mod.install()
        mod.start()
        st = mod.status()
        return True, f"{mod.display_name} started ({st.get('details', 'Running')})"

    # PHP-FPM
    from ndev.linux.runtime.fpm import start_fpm
    from ndev.common.utils import resolve_installed_version
    resolved = resolve_installed_version(target) or target
    start_fpm(resolved)
    return True, f"PHP-FPM {resolved} started"


def stop_service(target: str) -> Tuple[bool, str]:
    """Stop the specified service, module, PHP version, or 'all'."""
    t = target.lower().strip()

    if t in ["pma", "phpmyadmin"]:
        from ndev.linux.runtime.pma import stop_pma
        stop_pma()
        return True, "phpMyAdmin stopped"

    if is_system_service(t):
        return execute_system_service_action(t, "stop")

    # Dynamic module
    mod = get_module_manager().get_module(t)
    if mod:
        mod.stop()
        return True, f"{mod.display_name} stopped"

    # PHP-FPM
    from ndev.linux.runtime.fpm import stop_fpm
    from ndev.common.utils import resolve_installed_version
    resolved = resolve_installed_version(target) or target
    stop_fpm(resolved)
    return True, f"PHP-FPM {resolved} stopped"


def restart_service(target: str) -> Tuple[bool, str]:
    """Restart the specified service, module, PHP version, or 'all'."""
    t = target.lower().strip()

    if t in ["pma", "phpmyadmin"]:
        from ndev.linux.runtime.pma import restart_pma
        restart_pma()
        return True, "phpMyAdmin restarted"

    if is_system_service(t):
        return execute_system_service_action(t, "restart")

    # Dynamic module
    mod = get_module_manager().get_module(t)
    if mod:
        if not mod.is_installed():
            return False, f"{mod.display_name} is not installed"
        mod.restart()
        st = mod.status()
        return True, f"{mod.display_name} restarted ({st.get('details', 'Running')})"

    # PHP-FPM
    from ndev.linux.runtime.fpm import restart_fpm
    from ndev.common.utils import resolve_installed_version
    resolved = resolve_installed_version(target) or target
    restart_fpm(resolved)
    return True, f"PHP-FPM {resolved} restarted"


def reload_service(target: str) -> Tuple[bool, str]:
    """Reload the specified service or PHP version gracefully."""
    t = target.lower().strip()

    if t in ["pma", "phpmyadmin"]:
        from ndev.linux.runtime.pma import restart_pma
        restart_pma()
        return True, "phpMyAdmin restarted"

    if t == "nginx":
        return execute_system_service_action("nginx", "reload")

    if is_system_service(t):
        return execute_system_service_action(t, "reload")

    # PHP-FPM
    from ndev.linux.runtime.fpm import reload_fpm
    from ndev.common.utils import resolve_installed_version
    resolved = resolve_installed_version(target) or target
    reload_fpm(resolved)
    return True, f"PHP-FPM {resolved} reloaded"


def manage_all_services(action: str) -> List[Tuple[str, bool, str]]:
    """Execute start, stop, restart, or reload across all core services and active PHP versions."""
    results: List[Tuple[str, bool, str]] = []
    php_versions = get_installed_php_versions()
    active_php = get_active_php_version()
    # If active PHP is known, prefer starting that; otherwise start all installed
    target_phps = [active_php] if active_php else php_versions

    if action == "start":
        # 1. MariaDB
        ok, msg = execute_system_service_action("mariadb", "start")
        results.append(("mariadb", ok, msg))

        # 2. PHP-FPM pools
        for v in target_phps:
            try:
                ok, msg = start_service(v)
                results.append((f"php-{v}", ok, msg))
            except Exception as e:
                results.append((f"php-{v}", False, str(e)))

        # 3. Nginx
        ok, msg = execute_system_service_action("nginx", "start")
        results.append(("nginx", ok, msg))

        # 4. PMA
        try:
            ok, msg = start_service("pma")
            results.append(("pma", ok, msg))
        except Exception as e:
            results.append(("pma", False, str(e)))

    elif action == "stop":
        # 1. PMA
        try:
            ok, msg = stop_service("pma")
            results.append(("pma", ok, msg))
        except Exception as e:
            results.append(("pma", False, str(e)))

        # 2. PHP-FPM pools
        for v in php_versions:
            try:
                ok, msg = stop_service(v)
                results.append((f"php-{v}", ok, msg))
            except Exception as e:
                results.append((f"php-{v}", False, str(e)))

        # 3. Nginx
        ok, msg = execute_system_service_action("nginx", "stop")
        results.append(("nginx", ok, msg))

        # 4. MariaDB
        ok, msg = execute_system_service_action("mariadb", "stop")
        results.append(("mariadb", ok, msg))

    elif action in ["restart", "reload"]:
        # 1. MariaDB
        ok, msg = execute_system_service_action("mariadb", "restart")
        results.append(("mariadb", ok, msg))

        # 2. PHP-FPM pools
        for v in target_phps:
            try:
                ok, msg = restart_service(v) if action == "restart" else reload_service(v)
                results.append((f"php-{v}", ok, msg))
            except Exception as e:
                results.append((f"php-{v}", False, str(e)))

        # 3. Nginx
        ok, msg = execute_system_service_action("nginx", action)
        results.append(("nginx", ok, msg))

        # 4. PMA
        try:
            ok, msg = restart_service("pma")
            results.append(("pma", ok, msg))
        except Exception as e:
            results.append(("pma", False, str(e)))

    return results
