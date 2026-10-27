import shutil
import subprocess
from rich.console import Console
from rich.table import Table
from ndev.common.constants import NDEV_DIR, CONFIG_FILE
from ndev.common.distro import get_distro_summary, get_pkg_manager
from ndev.common.utils import which_binary

console = Console()

def doctor_cmd():
    """Run diagnostic checks on the host and sandbox environments."""
    table = Table(title="ndev Doctor Diagnostic Report")
    table.add_column("Check", style="bold cyan")
    table.add_column("Status")
    table.add_column("Details")
    
    # 1. Linux Distribution & Package Manager
    distro_str = get_distro_summary()
    pkg_mgr = get_pkg_manager()
    table.add_row("Operating System", "[green]OK[/green]", distro_str)
    
    # Package install hint depending on distro
    if pkg_mgr == "zypper":
        build_install_cmd = "sudo zypper install -y bubblewrap gcc gcc-c++ make pkg-config"
        stack_install_cmd = "sudo zypper install -y mariadb mariadb-client nginx curl"
    else:
        build_install_cmd = "sudo apt install -y bubblewrap build-essential pkg-config"
        stack_install_cmd = "sudo apt install -y mariadb-server nginx curl"

    bwrap_path = which_binary("bwrap")
    if bwrap_path:
        try:
            res = subprocess.run([bwrap_path, "--version"], capture_output=True, text=True)
            table.add_row("Bubblewrap (bwrap)", "[green]OK[/green]", f"Found at {bwrap_path} ({res.stdout.strip()})")
        except Exception as e:
            table.add_row("Bubblewrap (bwrap)", "[red]FAILED[/red]", f"Found at {bwrap_path} but failed to run: {e}")
    else:
        table.add_row("Bubblewrap (bwrap)", "[red]MISSING[/red]", f"Required for PHP sandbox. Install via: {build_install_cmd}")
        
    gcc_path = which_binary("gcc")
    if gcc_path:
        table.add_row("GCC Compiler", "[green]OK[/green]", f"Found at {gcc_path}")
    else:
        table.add_row("GCC Compiler", "[red]MISSING[/red]", f"gcc is required to compile PHP. Install via: {build_install_cmd}")
        
    make_path = which_binary("make")
    if make_path:
        table.add_row("Make Utility", "[green]OK[/green]", f"Found at {make_path}")
    else:
        table.add_row("Make Utility", "[red]MISSING[/red]", f"make is required to build PHP. Install via: {build_install_cmd}")
        
    pkgconfig_path = which_binary("pkg-config")
    if pkgconfig_path:
        table.add_row("Pkg-Config Utility", "[green]OK[/green]", f"Found at {pkgconfig_path}")
    else:
        table.add_row("Pkg-Config Utility", "[red]MISSING[/red]", f"pkg-config is required to find libraries. Install via: {build_install_cmd}")
        
    nginx_path = which_binary("nginx")
    if nginx_path:
        table.add_row("Nginx Web Server", "[green]OK[/green]", f"Found at {nginx_path}")
    else:
        table.add_row("Nginx Web Server", "[yellow]NOT INSTALLED[/yellow]", f"Run 'ndev setup' or: {stack_install_cmd}")

    db_path = which_binary("mariadb") or which_binary("mysql") or which_binary("mysqld")
    if db_path:
        db_details = f"Found at {db_path}"
        connected = False
        client_bin = which_binary("mariadb") or which_binary("mysql") or db_path
        for test_pwd in ["root", ""]:
            try:
                cmd = [client_bin, "-h", "127.0.0.1", "-P", "3306", "-u", "root", f"--password={test_pwd}", "-e", "SELECT 1;"]
                r = subprocess.run(cmd, capture_output=True, timeout=2)
                if r.returncode == 0:
                    connected = True
                    pwd_label = f"password: '{test_pwd}'" if test_pwd else "no password"
                    db_details += f" (127.0.0.1 root access: {pwd_label})"
                    break
            except Exception:
                pass
        if not connected:
            db_details += " (127.0.0.1 root access restricted: run 'ndev db set-root-password')"
            table.add_row("MariaDB / MySQL", "[yellow]RESTRICTED[/yellow]", db_details)
        else:
            table.add_row("MariaDB / MySQL", "[green]OK[/green]", db_details)
    else:
        table.add_row("MariaDB / MySQL", "[yellow]NOT INSTALLED[/yellow]", f"Run 'ndev setup' or: {stack_install_cmd}")

    mkcert_path = which_binary("mkcert")
    if mkcert_path:
        table.add_row("mkcert Local SSL", "[green]OK[/green]", f"Found at {mkcert_path}")
    else:
        table.add_row("mkcert Local SSL", "[yellow]NOT INSTALLED[/yellow]", "Optional for SSL. Run 'ndev upgrade mkcert' to install.")

    try:
        from ndev.linux.runtime.nginx_helper import is_selinux_enforcing, is_selinux_httpd_permissive
        if is_selinux_enforcing():
            if is_selinux_httpd_permissive():
                table.add_row("SELinux Web Server Access", "[green]OK[/green]", "Enforcing mode, httpd_t is permissive")
            else:
                table.add_row(
                    "SELinux Web Server Access",
                    "[yellow]RESTRICTED[/yellow]",
                    "Enforcing. Nginx cannot access ~/Sites or FastCGI sockets. Run: sudo /usr/sbin/semanage permissive -a httpd_t"
                )
        else:
            table.add_row("SELinux Web Server Access", "[green]OK[/green]", "SELinux is permissive or disabled")
    except Exception:
        pass

    if NDEV_DIR.exists():
        table.add_row("Layout Directory (~/.ndev)", "[green]OK[/green]", f"Exists at {NDEV_DIR}")
    else:
        table.add_row("Layout Directory (~/.ndev)", "[yellow]WARNING[/yellow]", "Not initialized yet.")
        
    if CONFIG_FILE.exists():
        table.add_row("Configuration File", "[green]OK[/green]", f"Found at {CONFIG_FILE}")
    else:
        table.add_row("Configuration File", "[yellow]WARNING[/yellow]", "Not initialized yet.")
        
    console.print(table)
