import os
import sys
import shutil
import subprocess
import typer
import httpx
from pathlib import Path
from rich.console import Console
from ndev.common.constants import CURRENT_LINK
from ndev.common.logger import logger
from ndev.common.utils import which_binary

console = Console()

def chown_to_sudo_user(path: Path):
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            import pwd
            pw = pwd.getpwnam(sudo_user)
            os.chown(str(path), pw.pw_uid, pw.pw_gid)
        except Exception:
            pass

def get_user_local_bin_dir() -> Path:
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            import pwd
            return Path(pwd.getpwnam(sudo_user).pw_dir) / ".local" / "bin"
        except Exception:
            pass
    return Path(os.path.expanduser("~/.local/bin"))

def setup_cmd():
    """Install MariaDB, Nginx, and Composer on the system (elevates with sudo for system packages)."""
    from ndev.common.distro import get_pkg_manager, get_distro_summary

    pkg_mgr = get_pkg_manager()
    if pkg_mgr not in ["apt", "zypper"]:
        logger.error(f"Setup is supported on Debian/Ubuntu (apt) and openSUSE Leap/Tumbleweed (zypper). Detected: {get_distro_summary()}")
        raise typer.Exit(code=1)
        
    if not shutil.which("sudo"):
        logger.error("sudo command not found. This command requires sudo to install system packages.")
        raise typer.Exit(code=1)
        
    try:
        if pkg_mgr == "zypper":
            # 1. Refresh Package Lists
            console.print("[bold yellow]Refreshing openSUSE repositories (sudo zypper refresh)...[/bold yellow]")
            subprocess.run(["sudo", "zypper", "--non-interactive", "refresh"], check=True)
            
            # 2. Install MariaDB, Nginx, curl, Bubblewrap, and SELinux tools
            console.print("\n[bold yellow]Installing MariaDB, Nginx, curl, Bubblewrap, and system tools (sudo zypper install)...[/bold yellow]")
            packages = ["mariadb", "mariadb-client", "nginx", "curl", "bubblewrap", "policycoreutils-python-utils"]
            subprocess.run(["sudo", "zypper", "--non-interactive", "install", "-y"] + packages, check=True)

            # Optional mkcert package
            try:
                subprocess.run(["sudo", "zypper", "--non-interactive", "install", "-y", "mkcert"], check=False, capture_output=True)
                mkcert_bin = which_binary("mkcert")
                if mkcert_bin:
                    subprocess.run([mkcert_bin, "-install"], check=False, capture_output=True)
            except Exception:
                pass

            console.print("[bold green]System packages installed successfully![/bold green]\n")
        else:
            # 1. Update Package Lists
            console.print("[bold yellow]Updating package lists (sudo apt-get update)...[/bold yellow]")
            subprocess.run(["sudo", "apt-get", "update"], check=True)
            
            # 2. Install MariaDB and Nginx
            console.print("\n[bold yellow]Installing MariaDB, Nginx, curl, Bubblewrap, and system tools (sudo apt-get install)...[/bold yellow]")
            packages = ["mariadb-server", "nginx", "curl", "bubblewrap", "policycoreutils-python-utils"]
            subprocess.run(["sudo", "apt-get", "install", "-y"] + packages, check=True)

            # Optional mkcert package
            try:
                subprocess.run(["sudo", "apt-get", "install", "-y", "mkcert"], check=False, capture_output=True)
                mkcert_bin = which_binary("mkcert")
                if mkcert_bin:
                    subprocess.run([mkcert_bin, "-install"], check=False, capture_output=True)
            except Exception:
                pass

            console.print("[bold green]System packages installed successfully![/bold green]\n")

        # 3. Auto-configure Stack Services, Permissions, SSL, and SELinux
        console.print("[bold yellow]Auto-configuring stack services, directories, SSL, and SELinux...[/bold yellow]")
        from ndev.linux.runtime.nginx_helper import (
            ensure_selinux_httpd_permissions,
            ensure_nginx_ssl_dir,
            ensure_nginx_sites_enabled_included,
            ensure_development_directories,
            reload_nginx,
        )

        # Enable & start system services
        try:
            subprocess.run(["sudo", "systemctl", "enable", "--now", "mariadb"], check=False, capture_output=True)
            subprocess.run(["sudo", "systemctl", "enable", "--now", "nginx"], check=False, capture_output=True)
            console.print("  [bold green]✓[/bold green] Enabled and started MariaDB and Nginx system services.")
        except Exception:
            pass

        # SELinux Permissions
        try:
            ok = ensure_selinux_httpd_permissions()
            if ok:
                console.print("  [bold green]✓[/bold green] Configured SELinux permissions for Nginx (httpd_t set to permissive).")
        except Exception as e:
            logger.warning(f"SELinux configuration notice: {e}")

        # Nginx SSL Directory (/etc/nginx/ssl)
        try:
            ensure_nginx_ssl_dir()
            console.print("  [bold green]✓[/bold green] Configured Nginx SSL certificate directory (/etc/nginx/ssl).")
        except Exception as e:
            logger.warning(f"SSL directory configuration notice: {e}")

        # Nginx Sites-Enabled / Vhosts Bridge
        try:
            ensure_nginx_sites_enabled_included()
            console.print("  [bold green]✓[/bold green] Configured Nginx sites-available/sites-enabled directory bridge.")
        except Exception as e:
            logger.warning(f"Nginx bridge configuration notice: {e}")

        # Web development root permissions and docroot traversal
        try:
            ensure_development_directories()
            console.print("  [bold green]✓[/bold green] Configured web development root permissions (~/Sites).")
        except Exception as e:
            logger.warning(f"Docroot permission notice: {e}")

        # Reload Nginx
        try:
            reload_nginx()
            console.print("  [bold green]✓[/bold green] Nginx web server configuration reloaded.")
        except Exception:
            pass

        # MariaDB Root User Authentication (root / root)
        try:
            from ndev.linux.commands.db import configure_mariadb_root_password
            if configure_mariadb_root_password(new_password="root"):
                console.print("  [bold green]✓[/bold green] Configured MariaDB root access (user: root, password: root).")
            else:
                console.print("  [yellow]Notice: MariaDB root access could not be automatically set to root/root.[/yellow]")
        except Exception as e:
            logger.warning(f"MariaDB root configuration notice: {e}")

        # 4. Install Composer
        local_bin = get_user_local_bin_dir()
        composer_bin = local_bin / "composer"
        if composer_bin.exists():
            console.print(f"[bold green]Composer is already installed at {composer_bin}[/bold green]")
        else:
            # Find PHP binary
            php_bin = None
            if CURRENT_LINK.exists() or CURRENT_LINK.is_symlink():
                potential_php = CURRENT_LINK / "bin" / "php"
                if potential_php.exists():
                    php_bin = potential_php
            if not php_bin:
                system_php = shutil.which("php")
                if system_php:
                    php_bin = Path(system_php)
                    
            if not php_bin:
                console.print("[bold yellow]PHP is not installed on the system (neither active ndev PHP nor system php).[/bold yellow]")
                console.print("[bold yellow]Skipping Composer installation. Please install a PHP version first using 'ndev install <version>' and run setup again.[/bold yellow]")
            else:
                console.print("[bold yellow]Installing Composer...[/bold yellow]")
                installer_url = "https://getcomposer.org/installer"
                res = httpx.get(installer_url, follow_redirects=True)
                if res.status_code != 200:
                    raise RuntimeError(f"Failed to fetch Composer installer (HTTP status {res.status_code})")
                    
                setup_php = Path("/tmp/composer-setup.php")
                setup_php.write_text(res.text)
                
                local_bin.mkdir(parents=True, exist_ok=True)
                chown_to_sudo_user(local_bin)
                
                subprocess.run([str(php_bin), str(setup_php), f"--install-dir={local_bin}", "--filename=composer"], check=True)
                if setup_php.exists():
                    setup_php.unlink()
                
                chown_to_sudo_user(composer_bin)
                console.print(f"[bold green]Composer installed successfully under {composer_bin}[/bold green]")
                
        # 4. Create ndev symlink in ~/.local/bin/ndev pointing to the virtualenv ndev executable
        ndev_venv_path = Path(sys.executable).parent / "ndev"
        if ndev_venv_path.exists():
            ndev_link = local_bin / "ndev"
            if ndev_link.exists() or ndev_link.is_symlink():
                ndev_link.unlink()
            local_bin.mkdir(parents=True, exist_ok=True)
            chown_to_sudo_user(local_bin)
            ndev_link.symlink_to(ndev_venv_path)
            chown_to_sudo_user(ndev_link)
            console.print(f"[bold green]Created symlink {ndev_link} -> {ndev_venv_path}[/bold green]")
            
        console.print("\n[bold green]System setup completed successfully![/bold green]\n")
        try:
            from ndev.linux.commands.doctor import doctor_cmd
            doctor_cmd()
        except Exception:
            pass
        
    except subprocess.CalledProcessError as e:
        logger.error(f"Command execution failed: {e}")
        raise typer.Exit(code=1)
    except Exception as e:
        logger.error(f"Setup failed: {e}")
        raise typer.Exit(code=1)
