import os
import sys
import re
import subprocess
import shutil
import typer
from pathlib import Path
from rich.console import Console
from ndev.common.constants import PHP_DIR
from ndev.common.logger import logger
from ndev.common.utils import which_binary, resolve_installed_version
from typing import Optional

console = Console()


def chown_to_sudo_user(path: Path) -> None:
    """Change ownership of a path to the user who invoked sudo."""
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            import pwd
            pw = pwd.getpwnam(sudo_user)
            os.chown(str(path), pw.pw_uid, pw.pw_gid)
        except Exception:
            pass


def find_mkcert_binary() -> Optional[str]:
    """Find mkcert executable in system PATH or user local bin."""
    found = which_binary("mkcert") or shutil.which("mkcert")
    if found:
        return found

    candidates = [
        Path.home() / ".local" / "bin" / "mkcert",
        Path("/usr/local/bin/mkcert"),
        Path("/usr/bin/mkcert"),
    ]
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            import pwd
            user_home = Path(pwd.getpwnam(sudo_user).pw_dir)
            candidates.insert(0, user_home / ".local" / "bin" / "mkcert")
        except Exception:
            pass

    for c in candidates:
        if c.exists() and os.access(c, os.X_OK):
            return str(c)

    return None


def generate_local_cert(domain: str, certs_dir: Path) -> tuple[Path, Path]:
    """Generate SSL certificate and private key using mkcert."""
    cert_path = certs_dir / f"{domain}.crt"
    key_path = certs_dir / f"{domain}.key"

    if cert_path.exists() and key_path.exists():
        return cert_path, key_path

    certs_dir.mkdir(parents=True, exist_ok=True)
    chown_to_sudo_user(certs_dir)

    mkcert_bin = find_mkcert_binary()
    if not mkcert_bin:
        raise FileNotFoundError("mkcert binary not found in PATH or ~/.local/bin")

    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and os.geteuid() == 0:
        cmd = [
            "sudo", "-u", sudo_user,
            mkcert_bin,
            "-cert-file", str(cert_path),
            "-key-file", str(key_path),
            domain, f"*.{domain}"
        ]
    else:
        cmd = [
            mkcert_bin,
            "-cert-file", str(cert_path),
            "-key-file", str(key_path),
            domain, f"*.{domain}"
        ]

    subprocess.run(cmd, capture_output=True, text=True, check=True)
    chown_to_sudo_user(key_path)
    chown_to_sudo_user(cert_path)

    return cert_path, key_path


def get_user_ndev_dir() -> Path:
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            import pwd
            return Path(pwd.getpwnam(sudo_user).pw_dir) / ".ndev"
        except Exception:
            pass
    return Path(os.path.expanduser("~/.ndev"))


def get_installed_php_versions() -> list[dict]:
    installed = []
    ndev_dir = get_user_ndev_dir()
    php_dir = ndev_dir / "php"
    if php_dir.exists():
        for path in php_dir.iterdir():
            if path.is_dir():
                ver = path.name
                parts = ver.split(".")
                if len(parts) >= 2:
                    mm = f"{parts[0]}{parts[1]}"
                    label = f"{parts[0]}.{parts[1]}"
                else:
                    mm = ver
                    label = ver
                sock = ndev_dir / "run" / f"php{mm}.sock"

                pid_file = ndev_dir / "run" / f"php-fpm-{mm}.pid"
                from ndev.linux.runtime.process import is_pid_running, read_pid_file
                pid = read_pid_file(pid_file)
                is_running = is_pid_running(pid) if pid else False

                installed.append({
                    "version": ver,
                    "label": label,
                    "socket": sock,
                    "running": is_running
                })

    from packaging.version import parse as parse_version
    try:
        installed.sort(key=lambda x: parse_version(x["version"]))
    except Exception:
        installed.sort(key=lambda x: x["version"])
    return installed


def vhost_cmd(
    domain: str = typer.Option(None, "--domain", "-d", help="Domain (e.g. project.local)"),
    root: str = typer.Option(None, "--root", "-r", help="Project Root Directory"),
    php: str = typer.Option(None, "--php", "-p", help="PHP socket alias, version, or index"),
    ssl: Optional[bool] = typer.Option(None, "--ssl/--no-ssl", help="Enable SSL/HTTPS with local certificate generation"),
    cert: Optional[str] = typer.Option(None, "--cert", help="Path to existing SSL certificate file"),
    key: Optional[str] = typer.Option(None, "--key", help="Path to existing SSL private key file"),
):
    """Create Nginx Virtual Host config, map to hosts file, and reload Nginx."""
    if not domain:
        domain = typer.prompt("Domain (e.g. project.local)").strip()
    if not domain:
        logger.error("Domain is required.")
        raise typer.Exit(code=1)

    if not root:
        sudo_user = os.environ.get("SUDO_USER")
        if sudo_user:
            try:
                import pwd
                home_dir = Path(pwd.getpwnam(sudo_user).pw_dir)
            except Exception:
                home_dir = Path.home()
        else:
            home_dir = Path.home()
        default_root = str(home_dir / "Sites" / domain)
        root = typer.prompt("Project Root", default=default_root).strip()
    if not root:
        logger.error("Project Root is required.")
        raise typer.Exit(code=1)

    root_path = Path(root).resolve()
    if not root_path.exists():
        root_path.mkdir(parents=True, exist_ok=True)
        chown_to_sudo_user(root_path)
    if not any(root_path.iterdir()):
        index_php = root_path / "index.php"
        index_php.write_text(
            f"<?php\n// Virtual host: {domain}\necho '<h1>Welcome to {domain}</h1>';\necho '<p>Served by Nginx & PHP via ndev</p>';\nphpinfo();\n",
            encoding="utf-8"
        )
        chown_to_sudo_user(index_php)

    installed_phps = get_installed_php_versions()
    if not installed_phps:
        logger.error("No installed PHP versions found. Please install PHP using 'ndev install <version>' first.")
        raise typer.Exit(code=1)

    selected_sock = None
    selected_ver = None
    if php:
        php_path = Path(php)
        if php_path.suffix == ".sock":
            selected_sock = php_path
            # Find matching version from socket name
            for item in installed_phps:
                if item["socket"].name == php_path.name or item["socket"] == php_path:
                    selected_ver = item["version"]
                    break
            if not selected_ver:
                m = re.search(r"\d+", php_path.stem)
                if m:
                    digits = m.group(0)
                    for item in installed_phps:
                        item_mm = item["version"].replace(".", "")[:len(digits)]
                        if item_mm == digits:
                            selected_ver = item["version"]
                            break
        else:
            clean_php = php.lower()
            if clean_php.startswith("ndev "):
                clean_php = clean_php[len("ndev "):]

            for item in installed_phps:
                if clean_php == item["label"].lower() or clean_php == item["version"].lower():
                    selected_sock = item["socket"]
                    selected_ver = item["version"]
                    break

            if not selected_sock:
                resolved = resolve_installed_version(clean_php)
                if resolved:
                    for item in installed_phps:
                        if item["version"] == resolved or item["label"] == resolved:
                            selected_sock = item["socket"]
                            selected_ver = item["version"]
                            break

            if not selected_sock:
                try:
                    idx = int(php)
                    if 1 <= idx <= len(installed_phps):
                        selected_sock = installed_phps[idx - 1]["socket"]
                        selected_ver = installed_phps[idx - 1]["version"]
                except ValueError:
                    pass

            if not selected_sock:
                logger.error(f"Invalid PHP selection: {php}")
                raise typer.Exit(code=1)
    else:
        console.print("\n[bold]Available PHP Versions[/bold]")
        console.print("----------------------")
        for i, item in enumerate(installed_phps):
            status = "[green]Running[/green]" if item["running"] else "[yellow]Stopped[/yellow]"
            console.print(f" {i + 1}) PHP {item['version']} ({item['label']}) - {status}")
        console.print("")
        choice = typer.prompt("Select PHP version index", type=int)
        if choice < 1 or choice > len(installed_phps):
            logger.error("Invalid selection.")
            raise typer.Exit(code=1)
        selected_sock = installed_phps[choice - 1]["socket"]
        selected_ver = installed_phps[choice - 1]["version"]

    if ssl is None:
        ssl = typer.confirm("Enable SSL/HTTPS?", default=False)

    # If selected PHP version is stopped, start it
    if selected_ver:
        selected_item = next((item for item in installed_phps if item["version"] == selected_ver), None)
        if selected_item and not selected_item["running"]:
            console.print(f"[yellow]PHP-FPM {selected_ver} is stopped. Starting it...[/yellow]")
            try:
                from ndev.linux.runtime.fpm import start_fpm
                start_fpm(selected_ver)
            except Exception as e:
                logger.warning(f"Could not automatically start PHP-FPM: {e}")

    cert_path, key_path = None, None
    if ssl:
        if cert and key and Path(cert).exists() and Path(key).exists():
            cert_path = Path(cert)
            key_path = Path(key)
        else:
            mkcert_bin = find_mkcert_binary()
            if not mkcert_bin:
                logger.error("mkcert binary not found. Please install mkcert to generate local certificates ('ndev upgrade mkcert').")
                raise typer.Exit(code=1)
            certs_dir = get_user_ndev_dir() / "certs"
            try:
                cert_path, key_path = generate_local_cert(domain, certs_dir)
                console.print("Generated SSL Certificates:")
                console.print(f"  Cert: {cert_path}")
                console.print(f"  Key : {key_path}")
            except Exception as e:
                logger.error(f"Failed to generate SSL certificate: {e}")
                raise typer.Exit(code=1)

    if os.geteuid() != 0:
        console.print("\n[bold yellow]Privileged operations required. Elevating via sudo...[/bold yellow]")
        cmd = [
            "sudo",
            sys.executable,
            "-m",
            "ndev",
            "vhost",
            "--domain",
            domain,
            "--root",
            root,
            "--php",
            str(selected_sock),
        ]
        if ssl:
            cmd.append("--ssl")
            if cert_path and key_path:
                cmd.extend(["--cert", str(cert_path), "--key", str(key_path)])
        else:
            cmd.append("--no-ssl")

        try:
            res = subprocess.run(cmd)
            raise typer.Exit(code=res.returncode)
        except KeyboardInterrupt:
            raise typer.Exit(code=1)

    from ndev.linux.runtime.nginx_helper import (
        get_nginx_vhost_dirs,
        generate_vhost_config,
        ensure_nginx_sites_enabled_included,
        install_nginx_ssl_cert,
        ensure_docroot_accessible,
        ensure_selinux_httpd_permissions,
        add_to_hosts_privileged,
        reload_nginx,
    )

    vhost_dir, enabled_dir = get_nginx_vhost_dirs()

    # Ensure target configuration directories exist
    try:
        vhost_dir.mkdir(parents=True, exist_ok=True)
        if enabled_dir:
            enabled_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        logger.error(f"Failed to create Nginx configuration directories: {e}")
        raise typer.Exit(code=1)

    # Ensure sites-enabled is bridged into nginx.conf if used
    if enabled_dir:
        ensure_nginx_sites_enabled_included()

    # Install SSL certificates into /etc/nginx/ssl for systemd / SELinux compatibility
    final_cert_path = cert_path
    final_key_path = key_path
    if ssl and cert_path and key_path:
        try:
            final_cert_path, final_key_path = install_nginx_ssl_cert(domain, cert_path, key_path)
        except Exception as e:
            logger.warning(f"Could not install SSL certificate to /etc/nginx/ssl: {e}")

    ensure_docroot_accessible(root_path)
    ensure_selinux_httpd_permissions()

    conf_file = vhost_dir / f"{domain}.conf"
    config_template = generate_vhost_config(
        domain=domain,
        root=str(root_path),
        selected_sock=selected_sock,
        ssl=bool(ssl),
        cert_path=final_cert_path,
        key_path=final_key_path,
    )

    enabled_link = None
    try:
        conf_file.write_text(config_template, encoding="utf-8")

        if enabled_dir and enabled_dir != vhost_dir:
            enabled_link = enabled_dir / f"{domain}.conf"
            enabled_link.unlink(missing_ok=True)
            enabled_link.symlink_to(conf_file.resolve())

        # Update /etc/hosts
        add_to_hosts_privileged(domain)

        # Test Nginx configuration before reloading
        nginx_bin = which_binary("nginx") or shutil.which("nginx") or "nginx"
        res = subprocess.run([nginx_bin, "-t"], capture_output=True, text=True)
        if res.returncode != 0:
            logger.error(f"Nginx config test failed:\n{res.stderr}")
            if enabled_link:
                enabled_link.unlink(missing_ok=True)
            conf_file.unlink(missing_ok=True)
            raise typer.Exit(code=1)

        # Reload Nginx service
        reload_nginx()

        console.print("\n[bold green]VHost Created Successfully[/bold green]")
        console.print("--------------------------")
        console.print(f"Domain      : {domain}")
        console.print(f"Root        : {root}")
        console.print(f"PHP Socket  : {selected_sock}")
        console.print(f"Config      : {conf_file}")
        if enabled_link:
            console.print(f"Symlink     : {enabled_link}")
        if ssl:
            console.print(f"SSL Cert    : {final_cert_path}")
            console.print(f"SSL Key     : {final_key_path}")
            console.print(f"\nOpen: https://{domain}")
        else:
            console.print(f"\nOpen: http://{domain}")
    except Exception as e:
        if enabled_link:
            enabled_link.unlink(missing_ok=True)
        conf_file.unlink(missing_ok=True)
        logger.error(f"Failed to create virtual host: {e}")
        raise typer.Exit(code=1)


def vhost_list_cmd():
    """List all configured Nginx virtual hosts."""
    from ndev.linux.runtime.nginx_helper import list_vhosts
    from rich.table import Table

    vhosts = list_vhosts()
    if not vhosts:
        console.print("[yellow]No virtual hosts configured yet. Run `ndev vhost` to create one.[/yellow]")
        return

    table = Table(title="Configured Virtual Hosts")
    table.add_column("Domain", style="bold cyan")
    table.add_column("URL", style="bold green")
    table.add_column("Document Root")
    table.add_column("PHP Target", style="magenta")
    table.add_column("SSL")

    for v in vhosts:
        proto = "https" if v.get("ssl") else "http"
        url = f"{proto}://{v['domain']}"
        ssl_tag = "[green]Enabled[/green]" if v.get("ssl") else "[dim]Disabled[/dim]"
        table.add_row(v["domain"], url, v["root"], str(v["php"]), ssl_tag)

    console.print(table)


def vhost_remove_cmd(
    domain: Optional[str] = typer.Option(None, "--domain", "-d", help="Domain name to remove"),
):
    """Remove a virtual host configuration and /etc/hosts mapping."""
    from ndev.linux.runtime.nginx_helper import list_vhosts, remove_vhost

    if not domain:
        vhosts = list_vhosts()
        if not vhosts:
            console.print("[yellow]No virtual hosts configured.[/yellow]")
            return
        console.print("\n[bold]Select Virtual Host to Remove:[/bold]")
        for idx, v in enumerate(vhosts, 1):
            console.print(f"  {idx}) {v['domain']} (Root: {v['root']})")
        choice = typer.prompt("Enter choice", default=1, type=int)
        if 1 <= choice <= len(vhosts):
            domain = vhosts[choice - 1]["domain"]
        else:
            return

    clean_domain = re.sub(r"^https?://", "", domain.strip().lower()).rstrip("/")

    # Check privileges
    if os.geteuid() != 0:
        console.print(f"\n[bold yellow]Privileged operations required to remove '{clean_domain}'. Elevating via sudo...[/bold yellow]")
        cmd = ["sudo", sys.executable, "-m", "ndev", "vhost-remove", "--domain", clean_domain]
        try:
            res = subprocess.run(cmd)
            raise typer.Exit(code=res.returncode)
        except KeyboardInterrupt:
            raise typer.Exit(code=1)

    removed = remove_vhost(clean_domain)
    if removed:
        console.print(f"[bold green]✓ Removed virtual host '{clean_domain}'.[/bold green]")
    else:
        console.print(f"[yellow]Virtual host '{clean_domain}' not found or could not be removed.[/yellow]")


def vhost_php_cmd(
    domain: Optional[str] = typer.Argument(None, help="Domain name (e.g. app.local)"),
    php: Optional[str] = typer.Argument(None, help="PHP version or socket path (e.g. 8.5, 8.4.27)"),
):
    """Switch the PHP version for an existing Nginx virtual host."""
    from ndev.linux.runtime.nginx_helper import list_vhosts, switch_vhost_php

    if not domain:
        vhosts = list_vhosts()
        if not vhosts:
            console.print("[yellow]No virtual hosts found.[/yellow]")
            return
        console.print("\n[bold]Select Virtual Host:[/bold]")
        for idx, v in enumerate(vhosts, 1):
            console.print(f"  {idx}) {v['domain']} (PHP: {v['php']})")
        choice = typer.prompt("Enter choice", default=1, type=int)
        if 1 <= choice <= len(vhosts):
            domain = vhosts[choice - 1]["domain"]
        else:
            return

    if not php:
        installed = []
        if PHP_DIR.exists():
            installed = sorted([d.name for d in PHP_DIR.iterdir() if d.is_dir()])
        if installed:
            console.print("\n[bold]Installed PHP Versions:[/bold]")
            for idx, v in enumerate(installed, 1):
                console.print(f"  {idx}) {v}")
            choice = typer.prompt("Select PHP version index", type=int)
            if 1 <= choice <= len(installed):
                php = installed[choice - 1]
            else:
                logger.error("Invalid PHP selection.")
                raise typer.Exit(code=1)
        else:
            php = typer.prompt("PHP version (e.g. 8.5, 8.4.27)").strip()

    clean_domain = re.sub(r"^https?://", "", domain.strip().lower()).rstrip("/")

    if os.geteuid() != 0:
        console.print(f"\n[bold yellow]Privileged operations required to update '{clean_domain}'. Elevating via sudo...[/bold yellow]")
        cmd = ["sudo", sys.executable, "-m", "ndev", "vhost-php", clean_domain, php]
        try:
            res = subprocess.run(cmd)
            raise typer.Exit(code=res.returncode)
        except KeyboardInterrupt:
            raise typer.Exit(code=1)

    try:
        new_sock = switch_vhost_php(clean_domain, php)
        console.print(f"[bold green]✓ Switched '{clean_domain}' to PHP ({new_sock}) and reloaded Nginx.[/bold green]")
    except Exception as e:
        logger.error(f"Failed to switch PHP for '{clean_domain}': {e}")
        raise typer.Exit(code=1)
