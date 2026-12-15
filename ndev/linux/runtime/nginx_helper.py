"""
Nginx virtual host helper for Linux (openSUSE Leap/Tumbleweed, Debian, Ubuntu, Fedora, Arch).
Handles distro-specific vhost directories (/etc/nginx/vhosts.d vs /etc/nginx/sites-available)
and FastCGI parameter configuration snippets.
"""
from __future__ import annotations

import os
import re
import sys
import socket
import shutil
import subprocess
from pathlib import Path
from typing import Optional, Tuple, List, Dict, Any
from ndev.common.constants import NDEV_DIR
from ndev.common.logger import logger
from ndev.common.distro import is_suse, is_debian
from ndev.common.utils import which_binary


def is_ipv6_supported() -> bool:
    """
    Check if the host kernel and network stack support IPv6 socket binding.
    Prevents 'socket() [::]:80 failed (97: Address family not supported)' errors in Nginx.
    """
    try:
        s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        s.bind(("::1", 0))
        s.close()
        return True
    except Exception:
        return False


def validate_sudo_password(password: str) -> bool:
    """
    Validate sudo password using 'sudo -v -S' and refresh sudo credential timestamp.
    Returns True if password is valid, False otherwise.
    """
    if not password:
        return False
    try:
        proc = subprocess.run(
            ["sudo", "-v", "-S"],
            input=f"{password}\n",
            text=True,
            capture_output=True,
            timeout=5
        )
        return proc.returncode == 0
    except Exception:
        return False


def check_sudo_needs_password() -> bool:
    """
    Check if sudo commands currently require a password prompt.
    Returns True if sudo requires password, False if root or timestamp is active.
    """
    if os.geteuid() == 0:
        return False
    try:
        res = subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=3)
        return res.returncode != 0
    except Exception:
        return True


def run_privileged_command(
    cmd: list[str],
    password: Optional[str] = None,
    check: bool = True,
    timeout: int = 60,
    capture_output: bool = True
) -> subprocess.CompletedProcess:
    """
    Run a command with elevated privileges using sudo if non-root.
    Validates sudo password first if provided to refresh the sudo credential timestamp.
    If no password provided:
      - Uses sudo -n if not in an interactive terminal or if sudo timestamp is active.
      - Falls back to interactive sudo if in an interactive terminal.
    """
    full_cmd = list(cmd)
    if os.geteuid() != 0:
        if password:
            validate_sudo_password(password)
            full_cmd = ["sudo", "-n"] + full_cmd
        else:
            if not check_sudo_needs_password():
                full_cmd = ["sudo", "-n"] + full_cmd
            elif sys.stdin.isatty():
                full_cmd = ["sudo"] + full_cmd
                capture_output = False
            else:
                full_cmd = ["sudo", "-n"] + full_cmd

    return subprocess.run(
        full_cmd,
        check=check,
        timeout=timeout,
        capture_output=capture_output,
        text=True
    )


def is_selinux_enforcing() -> bool:
    """Check if SELinux is present and in Enforcing mode."""
    enforce_file = Path("/sys/fs/selinux/enforce")
    if enforce_file.exists():
        try:
            return enforce_file.read_text().strip() == "1"
        except Exception:
            pass
    getenforce = shutil.which("getenforce") or "/usr/sbin/getenforce"
    if Path(getenforce).exists():
        try:
            res = subprocess.run([getenforce], capture_output=True, text=True, timeout=2)
            return res.stdout.strip().lower() == "enforcing"
        except Exception:
            pass
    return False


def is_selinux_httpd_permissive() -> bool:
    """Check if httpd_t is in SELinux permissive types."""
    if not is_selinux_enforcing():
        return True
    seinfo = shutil.which("seinfo") or "/usr/bin/seinfo"
    if Path(seinfo).exists():
        try:
            res = subprocess.run([seinfo, "--permissive"], capture_output=True, text=True, timeout=3)
            return "httpd_t" in res.stdout
        except Exception:
            pass
    return False


def ensure_selinux_httpd_permissions(password: Optional[str] = None) -> bool:
    """
    Ensure SELinux allows Nginx (httpd_t) to access user document roots and FastCGI sockets.
    If SELinux is enforcing and httpd_t is not permissive, add httpd_t to permissive types
    via semanage and enable relevant SELinux booleans.
    """
    if not is_selinux_enforcing() or is_selinux_httpd_permissive():
        return True

    success = False
    semanage = shutil.which("semanage") or "/usr/sbin/semanage"
    if Path(semanage).exists():
        try:
            run_privileged_command([semanage, "permissive", "-a", "httpd_t"], password=password, check=False)
            success = is_selinux_httpd_permissive()
        except Exception as e:
            logger.warning(f"Failed to set httpd_t permissive via semanage: {e}")

    # Also enable booleans as supplementary fallback
    setsebool = shutil.which("setsebool") or "/usr/sbin/setsebool"
    if Path(setsebool).exists():
        try:
            run_privileged_command(
                [setsebool, "-P", "httpd_read_user_content=1", "httpd_enable_homedirs=1", "httpd_can_network_connect=1"],
                password=password,
                check=False
            )
        except Exception:
            pass

    return success or is_selinux_httpd_permissive()


def ensure_nginx_ssl_dir(password: Optional[str] = None) -> Path:
    """
    Ensure /etc/nginx/ssl directory exists with 0755 permissions and proper SELinux context.
    """
    ssl_dir = Path("/etc/nginx/ssl")
    if os.geteuid() == 0:
        ssl_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(ssl_dir), 0o755)
        except Exception:
            pass
    else:
        run_privileged_command(["mkdir", "-p", str(ssl_dir)], password=password, check=False)
        run_privileged_command(["chmod", "755", str(ssl_dir)], password=password, check=False)

    if shutil.which("restorecon"):
        run_privileged_command(["restorecon", "-Rv", str(ssl_dir)], password=password, check=False)

    return ssl_dir


def ensure_development_directories(password: Optional[str] = None) -> None:
    """
    Ensure the user home directory has +x traversal permissions,
    ~/Sites directory exists with 0755 permissions, and any configured vhost docroots are accessible.
    """
    home = Path.home()
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            import pwd
            home = Path(pwd.getpwnam(sudo_user).pw_dir)
        except Exception:
            pass

    # Ensure home has traversal (+x)
    try:
        st = home.stat()
        if not (st.st_mode & 0o001):
            os.chmod(str(home), st.st_mode | 0o001)
    except Exception:
        pass

    # Ensure ~/Sites exists
    sites_dir = home / "Sites"
    try:
        sites_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(str(sites_dir), 0o755)
    except Exception:
        pass

    # Ensure all configured vhost docroots are accessible
    try:
        for vhost in list_vhosts():
            docroot = vhost.get("root")
            if docroot and Path(docroot).exists():
                ensure_docroot_accessible(Path(docroot))
    except Exception:
        pass


def write_privileged_file(target: Path, content: str, password: Optional[str] = None) -> None:
    """
    Write content to a file, using sudo tee if current process lacks permissions.
    Ensures parent directories exist.
    """
    if os.geteuid() == 0:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return

    # Try direct unprivileged write first
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return
    except (PermissionError, OSError):
        pass

    # If password supplied, ensure sudo credential timestamp is active
    if password:
        validate_sudo_password(password)

    # Fallback to non-interactive sudo
    subprocess.run(["sudo", "-n", "mkdir", "-p", str(target.parent)], check=True)
    subprocess.run(
        ["sudo", "-n", "tee", str(target)],
        input=content,
        text=True,
        capture_output=True,
        check=True
    )


def symlink_privileged(target: Path, link: Path, password: Optional[str] = None) -> None:
    """
    Create a symbolic link, using sudo if current process lacks permissions.
    Ensures parent directory exists and removes any existing destination link/file.
    """
    target_resolved = target.resolve()
    if os.geteuid() == 0:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.unlink(missing_ok=True)
        link.symlink_to(target_resolved)
        return

    try:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.unlink(missing_ok=True)
        link.symlink_to(target_resolved)
        return
    except (PermissionError, OSError):
        pass

    if password:
        validate_sudo_password(password)

    subprocess.run(["sudo", "-n", "mkdir", "-p", str(link.parent)], check=True)
    subprocess.run(["sudo", "-n", "ln", "-sf", str(target_resolved), str(link)], check=True)


def unlink_privileged(path: Path, password: Optional[str] = None) -> None:
    """
    Unlink a file or symlink, falling back to sudo if needed.
    """
    if not path.exists() and not path.is_symlink():
        return

    if os.geteuid() == 0:
        path.unlink(missing_ok=True)
        return

    try:
        path.unlink(missing_ok=True)
        return
    except (PermissionError, OSError):
        pass

    if password:
        validate_sudo_password(password)

    subprocess.run(["sudo", "-n", "rm", "-f", str(path)], check=True)


def add_to_hosts_privileged(domain: str, ip: str = "127.0.0.1", password: Optional[str] = None) -> None:
    """
    Safely append a domain mapping to /etc/hosts if not already present.
    """
    hosts_file = Path("/etc/hosts")
    if not hosts_file.exists():
        return

    pattern = rf"^\s*{re.escape(ip)}\s+.*\b{re.escape(domain)}\b"
    try:
        content = hosts_file.read_text(encoding="utf-8", errors="ignore")
        for line in content.splitlines():
            if re.match(pattern, line):
                return
    except Exception:
        pass

    line_to_add = f"\n{ip} {domain}\n"
    if os.geteuid() == 0:
        try:
            with hosts_file.open("a", encoding="utf-8") as f:
                f.write(line_to_add)
            return
        except Exception as e:
            logger.warning(f"Could not write to /etc/hosts: {e}")
            return

    try:
        with hosts_file.open("a", encoding="utf-8") as f:
            f.write(line_to_add)
        return
    except (PermissionError, OSError):
        pass

    if password:
        validate_sudo_password(password)

    try:
        subprocess.run(
            ["sudo", "-n", "tee", "-a", str(hosts_file)],
            input=line_to_add,
            text=True,
            capture_output=True,
            check=True
        )
    except Exception as e:
        logger.warning(f"Could not update /etc/hosts via sudo: {e}")


def remove_from_hosts_privileged(domain: str, password: Optional[str] = None) -> None:
    """
    Remove domain entry from /etc/hosts safely.
    """
    hosts_file = Path("/etc/hosts")
    if not hosts_file.exists():
        return

    try:
        content = hosts_file.read_text(encoding="utf-8", errors="ignore")
        lines = content.splitlines()
        new_lines = []
        modified = False
        for line in lines:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[0] in ["127.0.0.1", "::1"]:
                hosts = [h for h in parts[1:] if h.lower() != domain.lower()]
                if len(hosts) != len(parts[1:]):
                    modified = True
                    if hosts:
                        new_lines.append(f"{parts[0]} {' '.join(hosts)}")
                    continue
            new_lines.append(line)

        if modified:
            new_content = "\n".join(new_lines) + "\n"
            write_privileged_file(hosts_file, new_content, password=password)
    except Exception as e:
        logger.warning(f"Could not remove {domain} from /etc/hosts: {e}")


def get_nginx_vhost_dirs() -> Tuple[Path, Optional[Path]]:
    """
    Determine the primary vhost configuration directory and optional symlink directory.
    Returns (conf_dir, symlink_dir).
    If symlink_dir is not None, configs are saved in conf_dir and symlinked into symlink_dir.
    """
    vhosts_d = Path("/etc/nginx/vhosts.d")
    sites_available = Path("/etc/nginx/sites-available")
    sites_enabled = Path("/etc/nginx/sites-enabled")
    conf_d = Path("/etc/nginx/conf.d")

    # 1. Debian/Ubuntu standard is always sites-available + sites-enabled
    if is_debian():
        return sites_available, sites_enabled

    # 2. If sites-available or sites-enabled already exists on host
    if sites_available.exists() or sites_enabled.exists():
        return sites_available, sites_enabled

    # 3. openSUSE Leap/Tumbleweed vhosts.d if existing
    if vhosts_d.exists():
        return vhosts_d, None

    # 4. openSUSE default when directory not yet created
    if is_suse():
        return vhosts_d, None

    # 5. RedHat/Fedora/CentOS/Arch/Alpine conf.d if existing
    if conf_d.exists():
        return conf_d, None

    # 6. General /etc/nginx fallback
    if Path("/etc/nginx").exists():
        return sites_available, sites_enabled

    # 7. Fallback to ~/.ndev/nginx/conf/ndev-vhosts
    fallback = NDEV_DIR / "nginx" / "conf" / "ndev-vhosts"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback, None


def ensure_nginx_sites_enabled_included(password: Optional[str] = None) -> None:
    """
    Ensure Nginx includes virtual hosts from /etc/nginx/sites-enabled.
    If /etc/nginx/nginx.conf already includes sites-enabled, no change is made.
    Otherwise, a bridge config is placed in /etc/nginx/conf.d/ndev_sites_enabled.conf.
    """
    nginx_conf = Path("/etc/nginx/nginx.conf")
    if nginx_conf.exists():
        try:
            content = nginx_conf.read_text(encoding="utf-8", errors="ignore")
            if "sites-enabled" in content:
                return
        except Exception:
            pass

    bridge_conf = Path("/etc/nginx/conf.d/ndev_sites_enabled.conf")
    bridge_content = (
        "# Managed by ndev: bridge to load Debian-style sites-enabled virtual hosts\n"
        "include /etc/nginx/sites-enabled/*;\n"
    )
    try:
        if not bridge_conf.exists() or bridge_conf.read_text(encoding="utf-8", errors="ignore") != bridge_content:
            write_privileged_file(bridge_conf, bridge_content, password=password)
    except Exception as e:
        logger.debug(f"Could not create sites-enabled bridge configuration: {e}")


def get_vhost_search_dirs() -> List[Path]:
    """
    Return all directories that may contain Nginx virtual host configurations on Linux.
    """
    candidates = [
        Path("/etc/nginx/vhosts.d"),
        Path("/etc/nginx/sites-available"),
        Path("/etc/nginx/sites-enabled"),
        Path("/etc/nginx/conf.d"),
        NDEV_DIR / "vhosts",
        NDEV_DIR / "nginx" / "conf" / "ndev-vhosts",
    ]
    return [d for d in candidates if d.exists()]


def get_fastcgi_snippet(selected_sock: Path | str) -> str:
    """
    Generate FastCGI block for PHP handling.
    Uses Debian's snippets/fastcgi-php.conf if present, otherwise uses
    openSUSE/standard fastcgi.conf (or fastcgi_params with SCRIPT_FILENAME).
    """
    sock_str = str(selected_sock)

    if Path("/etc/nginx/snippets/fastcgi-php.conf").exists():
        return f"""    location ~ \\.php$ {{
        include snippets/fastcgi-php.conf;
        fastcgi_pass unix:{sock_str};
    }}"""

    if Path("/etc/nginx/fastcgi.conf").exists():
        return f"""    location ~ \\.php$ {{
        fastcgi_split_path_info ^(.+?\\.php)(/.*)$;
        try_files $fastcgi_script_name =404;
        set $path_info $fastcgi_path_info;
        fastcgi_param PATH_INFO $path_info;
        fastcgi_index index.php;
        include fastcgi.conf;
        fastcgi_pass unix:{sock_str};
    }}"""

    return f"""    location ~ \\.php$ {{
        fastcgi_split_path_info ^(.+?\\.php)(/.*)$;
        try_files $fastcgi_script_name =404;
        set $path_info $fastcgi_path_info;
        fastcgi_param PATH_INFO $path_info;
        fastcgi_index index.php;
        include fastcgi_params;
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_pass unix:{sock_str};
    }}"""


def generate_vhost_config(
    domain: str,
    root: str,
    selected_sock: Path | str,
    ssl: bool = False,
    cert_path: Optional[Path | str] = None,
    key_path: Optional[Path | str] = None,
) -> str:
    """
    Generate complete Nginx server block configuration string.
    Only includes IPv6 listen directives if IPv6 is supported on the host.
    """
    fcgi_block = get_fastcgi_snippet(selected_sock)
    ipv6 = is_ipv6_supported()

    listen_http = "    listen 80;\n    listen [::]:80;\n" if ipv6 else "    listen 80;\n"
    listen_https = "    listen 443 ssl;\n    listen [::]:443 ssl;\n" if ipv6 else "    listen 443 ssl;\n"

    if ssl:
        return f"""server {{
{listen_http.rstrip()}
    server_name {domain};
    return 301 https://$host$request_uri;
}}

server {{
{listen_https.rstrip()}

    server_name {domain};

    ssl_certificate {cert_path};
    ssl_certificate_key {key_path};

    root {root};
    index index.php index.html index.htm;

    access_log /var/log/nginx/{domain}.access.log;
    error_log  /var/log/nginx/{domain}.error.log;

    location / {{
        try_files $uri $uri/ /index.php?$query_string;
    }}

{fcgi_block}

    location ~ /\\.ht {{
        deny all;
    }}
}}
"""

    return f"""server {{
{listen_http.rstrip()}

    server_name {domain};

    root {root};
    index index.php index.html index.htm;

    access_log /var/log/nginx/{domain}.access.log;
    error_log  /var/log/nginx/{domain}.error.log;

    location / {{
        try_files $uri $uri/ /index.php?$query_string;
    }}

{fcgi_block}

    location ~ /\\.ht {{
        deny all;
    }}
}}
"""


def reload_nginx(password: Optional[str] = None) -> bool:
    """
    Reload Nginx configuration if active, or start Nginx if stopped.
    """
    if os.geteuid() != 0 and password:
        validate_sudo_password(password)

    cmd = None
    if shutil.which("systemctl"):
        res = subprocess.run(["systemctl", "is-active", "--quiet", "nginx"])
        if res.returncode == 0:
            cmd = ["systemctl", "reload", "nginx"]
        else:
            cmd = ["systemctl", "start", "nginx"]
    elif shutil.which("service"):
        res = subprocess.run(["service", "nginx", "status"], capture_output=True)
        if res.returncode == 0:
            cmd = ["service", "nginx", "reload"]
        else:
            cmd = ["service", "nginx", "start"]
    else:
        nginx_bin = which_binary("nginx") or shutil.which("nginx")
        if nginx_bin:
            cmd = [nginx_bin, "-s", "reload"]

    if not cmd:
        return False

    if os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd

    try:
        res = subprocess.run(cmd, capture_output=True, timeout=10)
        return res.returncode == 0
    except Exception as e:
        logger.warning(f"Could not reload/start Nginx: {e}")
        return False


def install_nginx_ssl_cert(
    domain: str,
    src_cert: Path | str,
    src_key: Path | str,
    password: Optional[str] = None
) -> Tuple[Path, Path]:
    """
    Install SSL certificate and key into /etc/nginx/ssl/{domain}.* with proper permissions and SELinux label.
    Fixes 'BIO_new_file() failed (SSL: error:8000000d:system library:BIO_new_file:Permission denied)'
    caused by systemd ProtectHome and SELinux restricting access to ~/.ndev/certs.
    Returns (installed_cert_path, installed_key_path).
    """
    ssl_dir = Path("/etc/nginx/ssl")
    dest_cert = ssl_dir / f"{domain}.crt"
    dest_key = ssl_dir / f"{domain}.key"

    cert_content = Path(src_cert).read_text(encoding="utf-8")
    key_content = Path(src_key).read_text(encoding="utf-8")

    write_privileged_file(dest_cert, cert_content, password=password)
    write_privileged_file(dest_key, key_content, password=password)

    if os.geteuid() == 0:
        try:
            os.chmod(str(dest_cert), 0o644)
            os.chmod(str(dest_key), 0o644)
        except Exception:
            pass
    else:
        try:
            os.chmod(str(dest_cert), 0o644)
            os.chmod(str(dest_key), 0o644)
        except (PermissionError, OSError):
            subprocess.run(["sudo", "-n", "chmod", "644", str(dest_cert), str(dest_key)], check=False)

    if shutil.which("restorecon"):
        cmd = ["restorecon", "-Rv", str(ssl_dir)]
        if os.geteuid() != 0:
            cmd = ["sudo", "-n"] + cmd
        try:
            subprocess.run(cmd, capture_output=True)
        except Exception:
            pass

    return dest_cert, dest_key


def ensure_docroot_accessible(root_path: Path) -> None:
    """
    Ensure the parent directories up to root_path have execute permission (+x)
    so the nginx worker process (e.g. user nginx) can traverse into document root.
    """
    home = Path.home()
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            import pwd
            home = Path(pwd.getpwnam(sudo_user).pw_dir)
        except Exception:
            pass

    try:
        resolved_root = root_path.resolve()
        resolved_home = home.resolve()

        # Traverse every directory from root_path up to home and ensure +x (0o001)
        curr = resolved_root
        while curr != curr.parent:
            try:
                st = curr.stat()
                if not (st.st_mode & 0o001):
                    os.chmod(str(curr), st.st_mode | 0o001)
            except Exception:
                pass
            if curr == resolved_home:
                break
            curr = curr.parent

        # Also ensure home directory itself has +x
        st = resolved_home.stat()
        if not (st.st_mode & 0o001):
            os.chmod(str(resolved_home), st.st_mode | 0o001)
    except Exception:
        pass


def list_vhosts() -> List[Dict[str, Any]]:
    """List all configured virtual hosts across all searched Nginx config directories."""
    vhosts = []
    seen_domains = set()
    for sdir in get_vhost_search_dirs():
        for conf in sorted(sdir.glob("*.conf")):
            if conf.name.startswith("_") or conf.name == "ndev_sites_enabled.conf":
                continue
            try:
                content = conf.read_text(encoding="utf-8", errors="ignore")
                sn_match = re.search(r"server_name\s+([^;]+);", content)
                if not sn_match:
                    continue
                domain = sn_match.group(1).split()[0]
                if domain == "_" or domain in seen_domains:
                    continue
                seen_domains.add(domain)

                root_match = re.search(r"root\s+([^;]+);", content)
                docroot = root_match.group(1).strip().strip('"').strip("'") if root_match else "-"

                fcgi_match = re.search(r"fastcgi_pass\s+unix:([^;]+);", content)
                if not fcgi_match:
                    fcgi_match = re.search(r"fastcgi_pass\s+([^;]+);", content)
                php_target = fcgi_match.group(1) if fcgi_match else "Default"

                has_ssl = "ssl_certificate" in content or "listen 443" in content or "listen [::]:443" in content
                vhosts.append({
                    "domain": domain,
                    "root": docroot,
                    "php": php_target,
                    "ssl": has_ssl,
                    "conf": str(conf),
                })
            except Exception:
                pass
    return sorted(vhosts, key=lambda x: x["domain"])


def get_vhost(domain: str) -> Optional[Dict[str, Any]]:
    """Get metadata for a specific virtual host domain."""
    clean_domain = re.sub(r"^https?://", "", domain.strip().lower()).rstrip("/")
    for v in list_vhosts():
        if v["domain"].lower() == clean_domain:
            return v
    return None


def remove_vhost(domain: str, password: Optional[str] = None) -> bool:
    """Remove vhost configuration file(s), symlinks, and /etc/hosts entry."""
    clean_domain = re.sub(r"^https?://", "", domain.strip().lower()).rstrip("/")
    removed = False
    for sdir in get_vhost_search_dirs():
        conf_file = sdir / f"{clean_domain}.conf"
        if conf_file.exists() or conf_file.is_symlink():
            try:
                unlink_privileged(conf_file, password=password)
                removed = True
            except Exception as e:
                logger.warning(f"Could not remove {conf_file}: {e}")

    # Remove system and optional certificates
    for cert_ext in [".crt", ".key"]:
        sys_cert = Path(f"/etc/nginx/ssl/{clean_domain}{cert_ext}")
        unlink_privileged(sys_cert, password=password)

        cfile = NDEV_DIR / "certs" / f"{clean_domain}{cert_ext}"
        if cfile.exists():
            try:
                cfile.unlink()
            except Exception:
                pass

    # Remove from /etc/hosts
    remove_from_hosts_privileged(clean_domain, password=password)

    # Reload nginx
    reload_nginx(password=password)

    return removed


def switch_vhost_php(domain: str, php_version: str, password: Optional[str] = None) -> str:
    """
    Switch the PHP-FPM FastCGI target in an existing Nginx virtual host configuration
    and reload Nginx. Returns the new fastcgi_pass socket/target string.
    """
    from ndev.common.utils import resolve_installed_version
    from ndev.linux.runtime.sockets import get_socket_path, get_legacy_socket_path

    vh = get_vhost(domain)
    if not vh:
        raise FileNotFoundError(f"Virtual host '{domain}' not found.")

    conf_path = Path(vh["conf"])
    content = conf_path.read_text(encoding="utf-8", errors="ignore")

    target = php_version.strip()
    if target.startswith("/") or ":" in target:
        fcgi_pass_val = f"unix:{target}" if target.startswith("/") else target
        display_target = target
    else:
        resolved = resolve_installed_version(target)
        if resolved:
            sock_path = get_socket_path(resolved)
        else:
            sock_path = get_legacy_socket_path(target)
        fcgi_pass_val = f"unix:{sock_path}"
        display_target = str(sock_path)

    if re.search(r"fastcgi_pass\s+[^;]+;", content):
        new_content = re.sub(
            r"fastcgi_pass\s+[^;]+;",
            f"fastcgi_pass {fcgi_pass_val};",
            content,
        )
    else:
        raise ValueError(f"No fastcgi_pass directive found in {conf_path}")

    write_privileged_file(conf_path, new_content, password=password)

    # If sites-enabled has a regular file copy (not a symlink), update it too
    clean_domain = re.sub(r"^https?://", "", domain.strip().lower()).rstrip("/")
    for sdir in get_vhost_search_dirs():
        other_conf = sdir / f"{clean_domain}.conf"
        if other_conf != conf_path and other_conf.exists() and not other_conf.is_symlink():
            write_privileged_file(other_conf, new_content, password=password)

    reload_nginx(password=password)
    return display_target
