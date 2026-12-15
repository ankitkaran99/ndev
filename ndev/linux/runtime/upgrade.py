"""
Component version check and upgrade management for Linux.
Manages updates for Nginx, Mailpit, MariaDB, phpMyAdmin, mkcert, and Composer on Linux.
"""
from __future__ import annotations

import os
import json
import re
import shutil
import platform
import subprocess
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ndev.common.constants import NDEV_DIR
from ndev.common.utils import which_binary
from ndev.linux.runtime import mailpit as mailpit_rt, pma as pma_rt

USER_AGENT = "ndev/0.1.0"


@dataclass
class ComponentInfo:
    name: str
    display_name: str
    current_version: Optional[str]
    latest_version: Optional[str]
    update_available: bool
    installed: bool
    status: str
    error: Optional[str] = None


def _http_get_json(url: str, timeout: int = 10) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _clean_ver(v: Optional[str]) -> str:
    if not v:
        return ""
    v = v.strip().lower()
    if v.startswith("v"):
        v = v[1:]
    v = v.split()[0]
    if "-" in v and not any(pre in v for pre in ["alpha", "beta", "rc", "preview"]):
        v = v.split("-")[0]
    return v



def _check_pkg_update(pkg_name: str, alt_pkg_names: Optional[list[str]] = None) -> tuple[bool, Optional[str]]:
    """Check if an update is available for a system package (zypper or apt)."""
    names = [pkg_name] + (alt_pkg_names or [])
    if shutil.which("zypper"):
        try:
            res = subprocess.run(["zypper", "--non-interactive", "list-updates"], capture_output=True, text=True, timeout=15)
            # zypper output table format: S | Repository | Name | Current Version | Available Version | Arch
            for line in res.stdout.splitlines():
                parts = [p.strip() for p in line.split("|")]
                if len(parts) >= 5 and any(parts[2].lower() == n.lower() for n in names):
                    avail_ver = parts[4]
                    return True, avail_ver
        except Exception:
            pass
    elif shutil.which("apt"):
        for n in names:
            try:
                res = subprocess.run(["apt", "list", "--upgradable", n], capture_output=True, text=True, timeout=10)
                if n in res.stdout and "upgradable from" in res.stdout:
                    m = re.search(rf"{re.escape(n)}/[\w\-]+\s+(\S+)", res.stdout)
                    return True, m.group(1) if m else None
            except Exception:
                pass
    return False, None


def _upgrade_system_packages(packages: list[str]) -> tuple[bool, str]:
    """Upgrade system packages using zypper or apt."""
    if shutil.which("zypper"):
        try:
            subprocess.run(["sudo", "zypper", "--non-interactive", "install", "-y"] + packages, check=True)
            return True, "Packages upgraded successfully via zypper."
        except Exception as e:
            return False, f"zypper upgrade failed: {e}"
    elif shutil.which("apt") or shutil.which("apt-get"):
        try:
            subprocess.run(["sudo", "apt-get", "update"], check=True)
            subprocess.run(["sudo", "apt-get", "install", "-y"] + packages, check=True)
            return True, "Packages upgraded successfully via apt."
        except Exception as e:
            return False, f"apt upgrade failed: {e}"
    return False, "No supported package manager found (zypper or apt)."


# 1. NGINX
def get_nginx_info() -> ComponentInfo:
    nginx_bin = which_binary("nginx")
    installed = bool(nginx_bin)
    curr_ver = None
    latest_ver = None
    err = None

    if installed:
        try:
            res = subprocess.run([nginx_bin, "-v"], capture_output=True, text=True, timeout=5)
            out = res.stderr or res.stdout
            m = re.search(r"nginx/(\d+\.\d+\.\d+)", out)
            if m:
                curr_ver = m.group(1)
        except Exception as e:
            err = str(e)

    # Check package update availability
    update_avail = False
    if installed:
        up_avail, up_ver = _check_pkg_update("nginx")
        if up_avail:
            update_avail = True
            if up_ver:
                latest_ver = up_ver

    if not latest_ver and curr_ver:
        latest_ver = curr_ver

    status = "Up-to-date"
    if not installed:
        status = "Not Installed"
    elif update_avail:
        status = f"Update Available ({curr_ver} -> {latest_ver})"

    return ComponentInfo("nginx", "Nginx Web Server", curr_ver, latest_ver, update_avail, installed, status, err)


def upgrade_nginx() -> tuple[bool, str]:
    ok, msg = _upgrade_system_packages(["nginx"])
    if ok:
        info = get_nginx_info()
        return True, f"Nginx upgraded successfully ({info.current_version})."
    return False, f"Nginx upgrade failed: {msg}"


# 2. MAILPIT
def get_mailpit_info() -> ComponentInfo:
    installed = mailpit_rt.is_installed()
    curr_ver = None
    latest_ver = None
    err = None

    if installed:
        try:
            res = subprocess.run([str(mailpit_rt.BINARY_PATH), "version"], capture_output=True, text=True, timeout=5)
            out = res.stdout.strip() or res.stderr.strip()
            m = re.search(r"v?(\d+\.\d+\.\d+)", out)
            if m:
                curr_ver = f"v{m.group(1)}"
            else:
                curr_ver = out
        except Exception as e:
            err = str(e)

    try:
        data = _http_get_json("https://api.github.com/repos/axllent/mailpit/releases/latest")
        latest_ver = data.get("tag_name")
    except Exception as e:
        if not err:
            err = f"Could not query GitHub releases: {e}"

    update_avail = False
    if curr_ver and latest_ver and _clean_ver(curr_ver) != _clean_ver(latest_ver):
        update_avail = True

    status = "Up-to-date"
    if not installed:
        status = "Not Installed"
    elif update_avail:
        status = f"Update Available ({curr_ver} -> {latest_ver})"

    return ComponentInfo("mailpit", "Mailpit Email Sandbox", curr_ver, latest_ver, update_avail, installed, status, err)


def upgrade_mailpit() -> tuple[bool, str]:
    was_running = mailpit_rt.get_mailpit_status().get("running", False)
    if was_running:
        mailpit_rt.stop_mailpit()
    try:
        mailpit_rt.install_mailpit()
        if was_running:
            mailpit_rt.start_mailpit()
        info = get_mailpit_info()
        return True, f"Mailpit upgraded successfully to {info.current_version}."
    except Exception as e:
        if was_running:
            try:
                mailpit_rt.start_mailpit()
            except Exception:
                pass
        return False, f"Mailpit upgrade failed: {e}"


# 3. MARIADB
def get_mariadb_info() -> ComponentInfo:
    installed_exe = (
        which_binary("mariadb") or which_binary("mariadbd") or which_binary("mysql") or which_binary("mysqld")
    )
    installed = bool(installed_exe)
    curr_ver = None
    latest_ver = None
    err = None

    if installed:
        try:
            exe = installed_exe
            if exe:
                res = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5)
                m = re.search(r"(\d+\.\d+\.\d+)", res.stdout or res.stderr)
                if m:
                    curr_ver = m.group(1)
        except Exception as e:
            err = str(e)

    update_avail = False
    if installed:
        up_avail, up_ver = _check_pkg_update("mariadb", alt_pkg_names=["mariadb-server", "mariadb-client"])
        if up_avail:
            update_avail = True
            if up_ver:
                latest_ver = up_ver

    if not latest_ver and curr_ver:
        latest_ver = curr_ver

    status = "Up-to-date"
    if not installed:
        status = "Not Installed"
    elif update_avail:
        status = f"Update Available ({curr_ver} -> {latest_ver})"

    return ComponentInfo("mariadb", "MariaDB Server", curr_ver, latest_ver, update_avail, installed, status, err)


def upgrade_mariadb() -> tuple[bool, str]:
    pkgs = ["mariadb", "mariadb-client"] if shutil.which("zypper") else ["mariadb-server"]
    ok, msg = _upgrade_system_packages(pkgs)
    if ok:
        info = get_mariadb_info()
        return True, f"MariaDB upgraded successfully ({info.current_version})."
    return False, f"MariaDB upgrade failed: {msg}"


# 4. PHPMYADMIN
def get_pma_info() -> ComponentInfo:
    pma_st = pma_rt.get_pma_status()
    installed = pma_st.get("installed", False)
    curr_ver = None
    err = None
    pma_dir = pma_rt.PMA_DIR
    if installed and pma_dir.exists():
        for f in pma_dir.glob("RELEASE-DATE-*"):
            curr_ver = f.name.replace("RELEASE-DATE-", "")
            break
        if not curr_ver:
            curr_ver = pma_rt.DEFAULT_PMA_VERSION

    try:
        data = _http_get_json("https://www.phpmyadmin.net/home_page/version.json")
        latest_ver = data.get("version", pma_rt.DEFAULT_PMA_VERSION)
    except Exception as e:
        latest_ver = pma_rt.DEFAULT_PMA_VERSION
        err = f"Could not query PMA version API: {e}"

    update_avail = False
    if curr_ver and latest_ver and _clean_ver(curr_ver) != _clean_ver(latest_ver):
        update_avail = True

    status = "Up-to-date"
    if not installed:
        status = "Not Installed"
    elif update_avail:
        status = f"Update Available ({curr_ver} -> {latest_ver})"

    return ComponentInfo("pma", "PMA (phpMyAdmin)", curr_ver, latest_ver, update_avail, installed, status, err)


def upgrade_pma() -> tuple[bool, str]:
    was_running = pma_rt.get_pma_status().get("running", False)
    if was_running:
        pma_rt.stop_pma()

    info = get_pma_info()
    target_ver = info.latest_version or pma_rt.DEFAULT_PMA_VERSION

    # Preserve config.inc.php
    pma_dir = pma_rt.PMA_DIR
    config_inc = pma_dir / "config.inc.php"
    config_backup = None
    if config_inc.exists():
        config_backup = NDEV_DIR / "cache" / "_pma_config.inc.php.bak"
        config_backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(config_inc, config_backup)

    try:
        pma_rt.install_pma(version=target_ver)
        if config_backup and config_backup.exists():
            shutil.copy(config_backup, pma_dir / "config.inc.php")
            config_backup.unlink(missing_ok=True)

        if was_running:
            pma_rt.start_pma()

        return True, f"phpMyAdmin upgraded successfully to {target_ver}."
    except Exception as e:
        if was_running:
            try:
                pma_rt.start_pma()
            except Exception:
                pass
        return False, f"phpMyAdmin upgrade failed: {e}"


# 5. MKCERT
def get_mkcert_info() -> ComponentInfo:
    mkcert_bin = which_binary("mkcert")
    installed = bool(mkcert_bin)
    curr_ver = None
    latest_ver = None
    err = None

    if installed:
        try:
            res = subprocess.run([mkcert_bin, "-version"], capture_output=True, text=True, timeout=5)
            curr_ver = res.stdout.strip() or res.stderr.strip()
        except Exception as e:
            err = str(e)

    try:
        data = _http_get_json("https://api.github.com/repos/FiloSottile/mkcert/releases/latest")
        latest_ver = data.get("tag_name")
    except Exception as e:
        latest_ver = "v1.4.4"
        if not err:
            err = f"Could not query GitHub releases: {e}"

    update_avail = False
    if curr_ver and latest_ver and _clean_ver(curr_ver) != _clean_ver(latest_ver):
        update_avail = True

    status = "Up-to-date"
    if not installed:
        status = "Not Installed"
    elif update_avail:
        status = f"Update Available ({curr_ver} -> {latest_ver})"

    return ComponentInfo("mkcert", "mkcert Local SSL", curr_ver, latest_ver, update_avail, installed, status, err)


def _download_latest_mkcert() -> tuple[bool, str]:
    info = get_mkcert_info()
    target_ver = info.latest_version or "v1.4.4"
    if not target_ver.startswith("v"):
        target_ver = f"v{target_ver}"
    dest = Path.home() / ".local" / "bin" / "mkcert"
    dest.parent.mkdir(parents=True, exist_ok=True)

    m_arch = platform.machine().lower()
    if m_arch in ["x86_64", "amd64"]:
        arch_suffix = "amd64"
    elif m_arch in ["aarch64", "arm64"]:
        arch_suffix = "arm64"
    elif "arm" in m_arch:
        arch_suffix = "arm"
    else:
        arch_suffix = "amd64"

    url = f"https://github.com/FiloSottile/mkcert/releases/download/{target_ver}/mkcert-{target_ver}-linux-{arch_suffix}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as f:
            f.write(resp.read())
        dest.chmod(0o755)

        # Also link to ~/.ndev/bin/mkcert
        ndev_bin = NDEV_DIR / "bin" / "mkcert"
        try:
            ndev_bin.parent.mkdir(parents=True, exist_ok=True)
            if ndev_bin.exists() or ndev_bin.is_symlink():
                ndev_bin.unlink()
            ndev_bin.symlink_to(dest)
        except Exception:
            pass

        # Attempt -install if passwordless sudo or root is available; don't block on password prompt
        try:
            can_elevate = (os.geteuid() == 0)
            if not can_elevate and shutil.which("sudo"):
                res = subprocess.run(["sudo", "-n", "true"], capture_output=True)
                can_elevate = (res.returncode == 0)
            if can_elevate:
                subprocess.run([str(dest), "-install"], check=False, capture_output=True)
        except Exception:
            pass

        info = get_mkcert_info()
        return True, f"mkcert installed/upgraded successfully ({info.current_version or target_ver})."
    except Exception as e:
        return False, f"mkcert binary download failed: {e}"


def upgrade_mkcert() -> tuple[bool, str]:
    """Download and set up latest standalone mkcert binary (unprivileged, zero sudo required)."""
    return _download_latest_mkcert()


# 6. COMPOSER
def get_composer_info() -> ComponentInfo:
    composer_bin = which_binary("composer")
    installed = bool(composer_bin)
    curr_ver = None
    latest_ver = None
    err = None

    if installed:
        try:
            res = subprocess.run([composer_bin, "--version"], capture_output=True, text=True, timeout=10)
            m = re.search(r"Composer (?:version )?(\d+\.\d+\.\d+)", res.stdout or res.stderr)
            if m:
                curr_ver = m.group(1)
        except Exception as e:
            err = str(e)

    try:
        data = _http_get_json("https://getcomposer.org/versions")
        stables = data.get("stable", [])
        if stables:
            latest_ver = stables[0].get("version")
    except Exception as e:
        if not err:
            err = f"Could not query Composer versions API: {e}"

    update_avail = False
    if curr_ver and latest_ver and _clean_ver(curr_ver) != _clean_ver(latest_ver):
        update_avail = True

    status = "Up-to-date"
    if not installed:
        status = "Not Installed"
    elif update_avail:
        status = f"Update Available ({curr_ver} -> {latest_ver})"

    return ComponentInfo("composer", "Composer PHP Package Manager", curr_ver, latest_ver, update_avail, installed, status, err)


def upgrade_composer() -> tuple[bool, str]:
    try:
        composer_bin = which_binary("composer")
        if composer_bin:
            res = subprocess.run([composer_bin, "self-update"], capture_output=True, text=True, timeout=60)
            if res.returncode == 0:
                info = get_composer_info()
                return True, f"Composer upgraded successfully ({info.current_version})."

        # Fallback to direct download
        dest = Path.home() / ".local" / "bin" / "composer"
        dest.parent.mkdir(parents=True, exist_ok=True)
        phar_url = "https://getcomposer.org/composer-stable.phar"
        req = urllib.request.Request(phar_url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as f:
            f.write(resp.read())
        dest.chmod(0o755)
        info = get_composer_info()
        return True, f"Composer upgraded successfully ({info.current_version})."
    except Exception as e:
        return False, f"Composer upgrade failed: {e}"


def get_dynamic_module_info(mod) -> ComponentInfo:
    """Query version information for a dynamic ndev module on Linux."""
    installed = mod.is_installed()
    curr_ver = mod.version
    latest_ver = mod.version
    err = None

    if mod.name == "mailpit":
        return get_mailpit_info()
    elif mod.name == "postgres":
        if installed:
            psql = shutil.which("psql") or (mod.module_dir / "bin" / "psql")
            if psql and Path(psql).exists():
                try:
                    res = subprocess.run([str(psql), "--version"], capture_output=True, text=True, timeout=5)
                    m = re.search(r"(\d+\.\d+)", res.stdout or res.stderr)
                    if m:
                        curr_ver = m.group(1)
                except Exception as e:
                    err = str(e)
        latest_ver = "17.2"

    elif mod.name == "mongodb":
        if installed:
            mongod = shutil.which("mongod") or (mod.module_dir / "bin" / "mongod")
            if mongod and Path(mongod).exists():
                try:
                    res = subprocess.run([str(mongod), "--version"], capture_output=True, text=True, timeout=5)
                    m = re.search(r"v?(\d+\.\d+\.\d+)", res.stdout or res.stderr)
                    if m:
                        curr_ver = m.group(1)
                except Exception as e:
                    err = str(e)
        latest_ver = "7.0.14"

    elif mod.name == "redis":
        if installed:
            redis_srv = shutil.which("redis-server") or (mod.module_dir / "bin" / "redis-server")
            if redis_srv and Path(redis_srv).exists():
                try:
                    res = subprocess.run([str(redis_srv), "--version"], capture_output=True, text=True, timeout=5)
                    m = re.search(r"v=(\d+\.\d+\.\d+)", res.stdout or res.stderr)
                    if m:
                        curr_ver = m.group(1)
                except Exception as e:
                    err = str(e)
        latest_ver = "7.2.5"

    update_avail = False
    if curr_ver and latest_ver and _clean_ver(curr_ver) != _clean_ver(latest_ver):
        update_avail = True

    status = "Up-to-date"
    if not installed:
        status = "Not Installed"
    elif update_avail:
        status = f"Update Available ({curr_ver} -> {latest_ver})"

    return ComponentInfo(
        name=mod.name,
        display_name=f"{mod.display_name} (Module)",
        current_version=curr_ver,
        latest_version=latest_ver,
        update_available=update_avail,
        installed=installed,
        status=status,
        error=err
    )


# ── UNIFIED API ─────────────────────────────────────────────────────────────

CORE_COMPONENTS = ["nginx", "mariadb", "pma", "mkcert", "composer"]


def get_available_components() -> list[str]:
    comps = list(CORE_COMPONENTS)
    try:
        from ndev.common.modules import get_module_manager
        for m in get_module_manager().list_modules():
            if m.name not in comps:
                comps.append(m.name)
    except Exception:
        comps.extend(["mailpit", "redis", "postgres", "mongodb"])
    return comps


# Compatibility alias
COMPONENTS = ["nginx", "mariadb", "pma", "mailpit", "redis", "postgres", "mongodb", "mkcert", "composer"]


def check_all() -> list[ComponentInfo]:
    """Inspect installed versions and query latest upstream releases for all stack components and dynamic modules."""
    results = [
        get_nginx_info(),
        get_mariadb_info(),
        get_pma_info(),
        get_mkcert_info(),
        get_composer_info(),
    ]

    try:
        from ndev.common.modules import get_module_manager
        mgr = get_module_manager()
        for mod in mgr.list_modules():
            results.append(get_dynamic_module_info(mod))
    except Exception:
        results.append(get_mailpit_info())

    return results


def upgrade_component(name: str) -> tuple[bool, str]:
    name = name.lower()
    if name == "nginx":
        return upgrade_nginx()
    elif name in ["mariadb", "mysql"]:
        return upgrade_mariadb()
    elif name in ["pma", "phpmyadmin"]:
        return upgrade_pma()
    elif name == "mkcert":
        return upgrade_mkcert()
    elif name == "composer":
        return upgrade_composer()

    # Try dynamic module manager
    try:
        from ndev.common.modules import get_module_manager
        mgr = get_module_manager()
        mod = mgr.get_module(name)
        if mod:
            return mod.upgrade()
    except Exception:
        pass

    if name in ["mailpit", "mail"]:
        return upgrade_mailpit()

    return False, f"Unknown component '{name}'. Available: {', '.join(get_available_components())}"


def upgrade_all() -> dict[str, tuple[bool, str]]:
    results = {}
    for comp in check_all():
        if comp.installed:
            results[comp.name] = upgrade_component(comp.name)
    return results

