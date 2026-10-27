"""
Linux distribution and package manager detection utility for ndev.
Provides unified detection for Debian, Ubuntu, openSUSE Tumbleweed, openSUSE Leap,
and other Linux distributions.
"""
from __future__ import annotations

import functools
import os
import shutil
from pathlib import Path
from typing import Dict, Any


@functools.lru_cache(maxsize=1)
def get_distro_info() -> Dict[str, Any]:
    """
    Parse /etc/os-release (or /usr/lib/os-release) and return structured distro information.
    Cached for performance; call clear_distro_cache() to invalidate.
    """
    info: Dict[str, Any] = {
        "id": "",
        "id_like": [],
        "name": "",
        "version_id": "",
        "pretty_name": "",
        "family": "unknown",
        "pkg_manager": "",
    }

    os_release_paths = [Path("/etc/os-release"), Path("/usr/lib/os-release")]
    for path in os_release_paths:
        if path.exists():
            try:
                for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k == "ID":
                        info["id"] = v.lower()
                    elif k == "ID_LIKE":
                        info["id_like"] = [x.lower() for x in v.split()]
                    elif k == "NAME":
                        info["name"] = v
                    elif k == "VERSION_ID":
                        info["version_id"] = v
                    elif k == "PRETTY_NAME":
                        info["pretty_name"] = v
                break
            except Exception:
                pass

    all_ids = [info["id"]] + info["id_like"]
    all_names = (info["name"] + " " + info["pretty_name"]).lower()

    # Determine distribution family
    if any(s in all_ids for s in ["opensuse", "suse", "opensuse-tumbleweed", "opensuse-leap"]) or "suse" in all_names:
        info["family"] = "suse"
    elif any(d in all_ids for d in ["debian", "ubuntu", "linuxmint", "pop"]) or "debian" in all_names or "ubuntu" in all_names:
        info["family"] = "debian"
    elif any(r in all_ids for r in ["fedora", "rhel", "centos", "rocky", "alma"]):
        info["family"] = "redhat"
    elif any(a in all_ids for a in ["arch", "manjaro"]):
        info["family"] = "arch"

    # Determine default package manager
    if shutil.which("zypper"):
        info["pkg_manager"] = "zypper"
    elif shutil.which("apt-get") or shutil.which("apt"):
        info["pkg_manager"] = "apt"
    elif shutil.which("dnf"):
        info["pkg_manager"] = "dnf"
    elif shutil.which("pacman"):
        info["pkg_manager"] = "pacman"
    else:
        # Fallback by family
        if info["family"] == "suse":
            info["pkg_manager"] = "zypper"
        elif info["family"] == "debian":
            info["pkg_manager"] = "apt"

    return info


def is_suse() -> bool:
    """Return True if running on a SUSE / openSUSE distribution."""
    info = get_distro_info()
    return info["family"] == "suse" or info["pkg_manager"] == "zypper"


def is_opensuse() -> bool:
    """Return True if running on openSUSE (Tumbleweed, Leap, MicroOS)."""
    info = get_distro_info()
    ids = [info["id"]] + info["id_like"]
    return any("opensuse" in i for i in ids) or "opensuse" in info["name"].lower()


def is_tumbleweed() -> bool:
    """Return True if running specifically on openSUSE Tumbleweed."""
    info = get_distro_info()
    return "tumbleweed" in info["id"] or "tumbleweed" in info["pretty_name"].lower()


def is_leap() -> bool:
    """Return True if running specifically on openSUSE Leap."""
    info = get_distro_info()
    return "leap" in info["id"] or "leap" in info["pretty_name"].lower()


def is_debian() -> bool:
    """Return True if running on Debian or an Ubuntu/Debian derivative."""
    info = get_distro_info()
    return info["family"] == "debian" or (info["pkg_manager"] == "apt" and not is_suse())


def get_pkg_manager() -> str:
    """Return the detected package manager ('zypper', 'apt', etc.)."""
    return get_distro_info()["pkg_manager"]


def get_distro_summary() -> str:
    """Return human-readable summary of the distribution and package manager."""
    info = get_distro_info()
    name = info["pretty_name"] or info["name"] or info["id"] or "Linux"
    pkg = info["pkg_manager"]
    if pkg:
        return f"{name} ({pkg})"
    return name


def clear_distro_cache() -> None:
    """Clear cached distro info (useful during tests or system configuration changes)."""
    get_distro_info.cache_clear()

