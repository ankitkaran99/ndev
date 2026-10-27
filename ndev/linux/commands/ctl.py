import os
import sys
import subprocess
import shutil
import typer
from pathlib import Path
from rich.console import Console
from rich.table import Table
from ndev.common.logger import logger

console = Console()

def get_user_ndev_dir() -> Path:
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user:
        try:
            import pwd
            return Path(pwd.getpwnam(sudo_user).pw_dir) / ".ndev"
        except Exception:
            pass
    return Path(os.path.expanduser("~/.ndev"))

def resolve_service_name(service: str) -> str:
    """Resolve service name aliases across Linux distros (e.g. mariadb/mysql, redis/redis-server)."""
    if service in ["mariadb", "mysql"]:
        for name in ["mariadb", "mysql"]:
            if shutil.which("systemctl"):
                res = subprocess.run(["systemctl", "list-unit-files", f"{name}.service"], capture_output=True, text=True)
                if name in res.stdout:
                    return name
            elif Path(f"/etc/init.d/{name}").exists():
                return name
        return "mariadb"
    if service in ["redis", "redis-server"]:
        for name in ["redis", "redis-server"]:
            if shutil.which("systemctl"):
                res = subprocess.run(["systemctl", "list-unit-files", f"{name}.service"], capture_output=True, text=True)
                if name in res.stdout:
                    return name
            elif Path(f"/etc/init.d/{name}").exists():
                return name
        return "redis"
    return service

from ndev.common.utils import resolve_installed_version

def service_exists(service: str) -> bool:
    if service == "pma":
        return True
    if service.startswith("ndev-"):
        version = service[5:]
        v = resolve_installed_version(version)
        return (get_user_ndev_dir() / "php" / (v or version)).exists()
        
    resolved = resolve_service_name(service)
    if shutil.which("systemctl"):
        res = subprocess.run(["systemctl", "list-unit-files", f"{resolved}.service"], capture_output=True, text=True)
        return resolved in res.stdout
    else:
        return Path(f"/etc/init.d/{resolved}").exists()

def service_status(service: str) -> str:
    if not service_exists(service):
        return "NOT INSTALLED"
        
    if service == "pma":
        from ndev.linux.runtime.pma import get_pma_status
        st = get_pma_status()
        if st["running"]:
            return "RUNNING"
        elif not st["installed"]:
            return "NOT INSTALLED"
        else:
            return "STOPPED"

    if service.startswith("ndev-"):
        version = resolve_installed_version(service[5:]) or service[5:]
        script_path = sys.argv[0]
        res = subprocess.run([sys.executable, script_path, "status", version], capture_output=True, text=True)
        if "Running" in res.stdout:
            return "RUNNING"
        else:
            return "STOPPED"
            
    if shutil.which("systemctl"):
        resolved = resolve_service_name(service)
        res = subprocess.run(["systemctl", "is-active", "--quiet", resolved])
        return "RUNNING" if res.returncode == 0 else "STOPPED"
    return "UNKNOWN"

def get_php_versions() -> list[str]:
    versions = []
    ndev_dir = get_user_ndev_dir() / "php"
    if ndev_dir.exists():
        for d in ndev_dir.iterdir():
            if d.is_dir():
                versions.append(d.name)
    return sorted(versions)

def manage_service(service: str, action: str):
    console.print(f"\n[yellow]{action.upper()} -> {service}[/yellow]")
    if service == "pma":
        from ndev.linux.runtime.pma import start_pma, stop_pma, restart_pma
        if action == "start":
            start_pma()
        elif action == "stop":
            stop_pma()
        elif action == "restart":
            restart_pma()
    elif service.startswith("ndev-"):
        version = resolve_installed_version(service[5:]) or service[5:]
        script_path = sys.argv[0]
        subprocess.run([sys.executable, script_path, action, version])
    else:
        resolved = resolve_service_name(service)
        cmd = ["sudo"]
        if shutil.which("systemctl"):
            cmd.extend(["systemctl", action, resolved])
        else:
            cmd.extend(["service", resolved, action])
        subprocess.run(cmd)
    console.print("[green]Done[/green]")

def ctl_cmd():
    """Interactive dashboard to start, stop, or restart local web services."""
    console.print("[bold blue]==================================================================[/bold blue]")
    console.print("[bold blue]                 Web Service Management Tool                      [/bold blue]")
    console.print("[bold blue]==================================================================[/bold blue]\n")
    
    # 1. Detect base services status
    base_services = [("nginx", "Base Service"), ("mariadb", "Base Service"), ("pma", "phpMyAdmin")]
    php_versions = get_php_versions()
    
    table = Table(title="Detected Services")
    table.add_column("Service", style="cyan")
    table.add_column("Type", style="magenta")
    table.add_column("Status", style="bold")
    
    for svc, svc_type in base_services:
        if service_exists(svc):
            status = service_status(svc)
            color = "green" if status == "RUNNING" else ("yellow" if status == "NOT INSTALLED" else "red")
            table.add_row(svc, svc_type, f"[{color}]{status}[/{color}]")
            
    for version in php_versions:
        svc = f"ndev-{version}"
        status = service_status(svc)
        color = "green" if status == "RUNNING" else "red"
        table.add_row(svc, "PHP-FPM", f"[{color}]{status}[/{color}]")
            
    console.print(table)
    console.print("")
    
    # 2. Select Action
    console.print("[bold]Select Action:[/bold]")
    console.print("  1) Restart (Default)")
    console.print("  2) Start")
    console.print("  3) Stop")
    choice = typer.prompt("Enter choice [1-3]", default=1)
    
    action_map = {1: "restart", 2: "start", 3: "stop"}
    action = action_map.get(choice, "restart")
    
    # 3. Select Service
    console.print("\n[bold]Select Service:[/bold]")
    console.print("  1) Nginx")
    console.print("  2) MariaDB")
    console.print("  3) phpMyAdmin (pma)")
    console.print("  4) PHP-FPM")
    console.print("  5) All Services")
    svc_choice = typer.prompt("Enter choice [1-5]", default=5)
    
    php_ver = None
    if svc_choice in [4, 5]:
        if php_versions:
            console.print("\n[bold]Available PHP Versions[/bold]")
            console.print("----------------------")
            for i, version in enumerate(php_versions):
                status = service_status(f"ndev-{version}")
                console.print(f"  {i + 1}) PHP {version:<12} {status}")
            console.print(f"  {len(php_versions) + 1}) All PHP-FPM Instances")
                    
            console.print("")
            php_idx = typer.prompt("Select PHP version index", type=int)
            if php_idx < 1 or php_idx > len(php_versions) + 1:
                logger.error("Invalid selection.")
                raise typer.Exit(code=1)
                
            if php_idx == len(php_versions) + 1:
                php_ver = "all"
            else:
                php_ver = php_versions[php_idx - 1]
        
    services_to_manage = []
    if svc_choice == 1:
        services_to_manage = ["nginx"]
    elif svc_choice == 2:
        services_to_manage = ["mariadb"]
    elif svc_choice == 3:
        services_to_manage = ["pma"]
    elif svc_choice == 4:
        if php_ver == "all":
            services_to_manage = [f"ndev-{v}" for v in php_versions]
        elif php_ver:
            services_to_manage = [f"ndev-{php_ver}"]
    elif svc_choice == 5:
        services_to_manage = ["nginx", "mariadb", "pma"]
        if php_ver:
            if php_ver == "all":
                services_to_manage.extend([f"ndev-{v}" for v in php_versions])
            else:
                services_to_manage.append(f"ndev-{php_ver}")
                
    console.print("\n[bold blue]Executing requested actions...[/bold blue]")
    for svc in services_to_manage:
        manage_service(svc, action)
        
    console.print("\n[bold green]Completed successfully.[/bold green]")
    console.print("[bold blue]==================================================================[/bold blue]")
