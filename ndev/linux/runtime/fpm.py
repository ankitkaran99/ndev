import os
import re
import time
import signal
from pathlib import Path
import subprocess
from ndev.common.constants import PHP_DIR
from ndev.common.logger import logger
from ndev.common.utils import resolve_installed_version
from ndev.linux.runtime.process import is_pid_running, read_pid_file, kill_process
from ndev.linux.runtime.sockets import get_pid_path, get_socket_path, get_legacy_socket_path

def get_fpm_binary(version: str) -> Path:
    """Get the path to php-fpm binary for a version."""
    version = resolve_installed_version(version) or version
    prefix = PHP_DIR / version
    return prefix / "sbin" / "php-fpm"

def _ensure_versioned_fpm_configs(version: str, prefix: Path, pid_file: Path, sock_file: Path) -> None:
    """Ensure php-fpm.conf and www.conf use version-specific pid and socket paths."""
    conf_file = prefix / "etc" / "php-fpm.conf"
    if conf_file.exists():
        content = conf_file.read_text(encoding="utf-8", errors="ignore")
        new_content = re.sub(r"^pid\s*=.*$", f"pid = {pid_file}", content, flags=re.MULTILINE)
        if new_content != content:
            conf_file.write_text(new_content, encoding="utf-8")

    www_conf = prefix / "etc" / "php-fpm.d" / "www.conf"
    if www_conf.exists():
        content = www_conf.read_text(encoding="utf-8", errors="ignore")
        new_content = re.sub(r"^listen\s*=.*$", f"listen = {sock_file}", content, flags=re.MULTILINE)
        if new_content != content:
            www_conf.write_text(new_content, encoding="utf-8")

def _update_legacy_socket_symlink(version: str, sock_file: Path) -> None:
    """Point shared major.minor socket symlink (e.g. php84.sock) to this version's socket."""
    legacy_sock = get_legacy_socket_path(version)
    if legacy_sock == sock_file:
        return
    try:
        legacy_sock.parent.mkdir(parents=True, exist_ok=True)
        if legacy_sock.is_symlink() or legacy_sock.exists():
            legacy_sock.unlink()
        legacy_sock.symlink_to(sock_file)
    except Exception as e:
        logger.debug(f"Could not update socket symlink {legacy_sock}: {e}")

def _cleanup_legacy_socket_symlink(version: str, sock_file: Path) -> None:
    """Remove shared major.minor socket symlink if it points to the stopped version's socket."""
    legacy_sock = get_legacy_socket_path(version)
    try:
        if legacy_sock.is_symlink() and legacy_sock.resolve() == sock_file.resolve():
            legacy_sock.unlink()
    except Exception:
        pass

def start_fpm(version: str):
    """Start PHP-FPM daemon for a version."""
    version = resolve_installed_version(version) or version
    pid_file = get_pid_path(version)
    sock_file = get_socket_path(version)
    pid = read_pid_file(pid_file)
    
    if pid and is_pid_running(pid):
        logger.info(f"PHP-FPM {version} is already running with PID {pid}.")
        _update_legacy_socket_symlink(version, sock_file)
        return
        
    fpm_bin = get_fpm_binary(version)
    if not fpm_bin.exists():
        raise FileNotFoundError(f"PHP-FPM binary not found at {fpm_bin} for version {version}")
        
    prefix = PHP_DIR / version
    _ensure_versioned_fpm_configs(version, prefix, pid_file, sock_file)
    conf_file = prefix / "etc" / "php-fpm.conf"
    ini_file = prefix / "etc" / "php.ini"
    
    cmd = [
        str(fpm_bin),
        "-g", str(pid_file),
        "-y", str(conf_file),
        "-c", str(ini_file)
    ]
    
    logger.info(f"Starting PHP-FPM {version}...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to start PHP-FPM {version}: {res.stderr or res.stdout}")
        
    for _ in range(10):
        time.sleep(0.2)
        pid = read_pid_file(pid_file)
        if pid and is_pid_running(pid):
            _update_legacy_socket_symlink(version, sock_file)
            logger.info(f"PHP-FPM {version} started successfully (PID {pid}).")
            return
            
    logger.warning(f"PHP-FPM {version} launched, but PID file could not be verified.")

def stop_fpm(version: str):
    """Stop PHP-FPM daemon for a version."""
    version = resolve_installed_version(version) or version
    pid_file = get_pid_path(version)
    sock_file = get_socket_path(version)
    pid = read_pid_file(pid_file)
    
    if not pid or not is_pid_running(pid):
        logger.info(f"PHP-FPM {version} is not running.")
        if pid_file.exists():
            pid_file.unlink()
        _cleanup_legacy_socket_symlink(version, sock_file)
        return
        
    logger.info(f"Stopping PHP-FPM {version} (PID {pid})...")
    kill_process(pid, signal.SIGTERM)
    
    for _ in range(20):
        time.sleep(0.2)
        if not is_pid_running(pid):
            logger.info(f"PHP-FPM {version} stopped.")
            if pid_file.exists():
                pid_file.unlink()
            if sock_file.exists():
                sock_file.unlink()
            _cleanup_legacy_socket_symlink(version, sock_file)
            return
            
    logger.warning("FPM process did not exit. Force killing...")
    kill_process(pid, signal.SIGKILL)
    if pid_file.exists():
        pid_file.unlink()
    if sock_file.exists():
        sock_file.unlink()
    _cleanup_legacy_socket_symlink(version, sock_file)

def reload_fpm(version: str):
    """Gracefully reload PHP-FPM daemon (SIGUSR2)."""
    version = resolve_installed_version(version) or version
    pid_file = get_pid_path(version)
    pid = read_pid_file(pid_file)
    
    if not pid or not is_pid_running(pid):
        logger.warning(f"PHP-FPM {version} is not running. Starting it instead...")
        start_fpm(version)
        return
        
    logger.info(f"Reloading PHP-FPM {version} (PID {pid})...")
    kill_process(pid, signal.SIGUSR2)
    logger.info("SIGUSR2 reload signal sent.")

def restart_fpm(version: str):
    """Restart PHP-FPM daemon."""
    stop_fpm(version)
    start_fpm(version)

def get_fpm_status(version: str) -> dict:
    """Get the status of PHP-FPM for a version."""
    pid_file = get_pid_path(version)
    pid = read_pid_file(pid_file)
    running = is_pid_running(pid) if pid else False
    socket_path = get_socket_path(version)
    
    return {
        "version": version,
        "pid": pid if running else None,
        "running": running,
        "socket": str(socket_path) if socket_path.exists() else str(socket_path),
        "socket_exists": socket_path.exists()
    }
