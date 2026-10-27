import typer
from rich.console import Console
from rich.table import Table
from ndev.linux.runtime.fpm import get_fpm_status
from ndev.linux.runtime.services import is_system_service, system_service_status
from ndev.common.logger import logger
from ndev.common.modules import get_module_manager
from ndev.common.constants import PHP_DIR

console = Console()

def status_cmd(target: str = typer.Argument(None, help="PHP version, core service (e.g. pma, nginx, mariadb), or module (e.g. mailpit, redis, postgres) to check status for")):
    """Check status of all services/modules or a specific target."""
    if target:
        t = target.lower().strip()

        # 1. phpMyAdmin
        if t in ["pma", "phpmyadmin"]:
            from ndev.linux.runtime.pma import get_pma_status
            status = get_pma_status()
            table = Table(title="phpMyAdmin Service Status")
            table.add_column("Property", style="bold cyan")
            table.add_column("Value")

            status_text = "[bold green]Running[/bold green]" if status.get("running") else ("[yellow]Not Installed[/yellow]" if not status.get("installed") else "[bold red]Stopped[/bold red]")
            table.add_row("Service", "phpMyAdmin (pma)")
            table.add_row("Status", status_text)
            table.add_row("PID", str(status.get("pid") or "N/A"))
            table.add_row("Port", str(status.get("port") or "N/A"))
            table.add_row("URL", status.get("url") or "N/A")
            console.print(table)
            return

        # 2. System service (nginx, mariadb, mysql)
        if is_system_service(t):
            st = system_service_status(t)
            table = Table(title=f"System Service Status: {st['service']}")
            table.add_column("Property", style="bold cyan")
            table.add_column("Value")

            if st["running"]:
                status_text = "[bold green]Running[/bold green]"
            elif not st["installed"]:
                status_text = "[yellow]Not Installed[/yellow]"
            else:
                status_text = "[bold red]Stopped[/bold red]"

            table.add_row("Service", st["service"])
            table.add_row("Type", "System Daemon")
            table.add_row("Status", status_text)
            console.print(table)
            return

        # 3. Dynamic module
        mod = get_module_manager().get_module(t)
        if mod:
            st = mod.status()
            table = Table(title=f"Module Status: {mod.display_name}")
            table.add_column("Property", style="bold cyan")
            table.add_column("Value")
            table.add_row("Name", mod.name)
            table.add_row("Category", mod.category.title())
            table.add_row("Status", "[bold green]RUNNING[/bold green]" if st.get("running") else ("[yellow]NOT INSTALLED[/yellow]" if not st.get("installed") else "[bold red]STOPPED[/bold red]"))
            table.add_row("PID", str(st.get("pid") or "N/A"))
            table.add_row("Details", st.get("details", "-"))
            console.print(table)
            return

        # 4. PHP version check
        from ndev.common.utils import resolve_installed_version
        v = resolve_installed_version(target)
        php_dir = PHP_DIR / (v or target)
        if php_dir.exists():
            target = v or target
            status = get_fpm_status(target)
            table = Table(title=f"PHP-FPM {target} Status")
            table.add_column("Property", style="bold cyan")
            table.add_column("Value")
            status_text = "[bold green]Running[/bold green]" if status["running"] else "[bold red]Stopped[/bold red]"
            table.add_row("Version", status["version"])
            table.add_row("Status", status_text)
            table.add_row("PID", str(status["pid"]) if status["pid"] else "N/A")
            table.add_row("Socket Path", status["socket"])
            table.add_row("Socket Active", "[green]Yes[/green]" if status["socket_exists"] else "[yellow]No[/yellow]")
            console.print(table)
            return

        logger.error(f"Unknown service, module, or PHP version: '{target}'")
        raise typer.Exit(code=1)

    # Overall Core Services & Modules Dashboard
    table = Table(title="ndev Core Services Dashboard")
    table.add_column("Service", style="bold cyan")
    table.add_column("Type", style="magenta")
    table.add_column("Status")
    table.add_column("Details")

    # Nginx
    nginx_st = system_service_status("nginx")
    nginx_color = "bold green" if nginx_st["running"] else ("yellow" if not nginx_st["installed"] else "bold red")
    table.add_row(
        "Nginx",
        "Web Server (System)",
        f"[{nginx_color}]{nginx_st['status']}[/{nginx_color}]",
        "Port 80 / 443" if nginx_st["running"] else "-"
    )

    # MariaDB
    mariadb_st = system_service_status("mariadb")
    mariadb_color = "bold green" if mariadb_st["running"] else ("yellow" if not mariadb_st["installed"] else "bold red")
    table.add_row(
        mariadb_st["service"].capitalize(),
        "Database (System)",
        f"[{mariadb_color}]{mariadb_st['status']}[/{mariadb_color}]",
        "Port 3306" if mariadb_st["running"] else "-"
    )

    # phpMyAdmin
    from ndev.linux.runtime.pma import get_pma_status
    pma_st = get_pma_status()
    pma_status_label = "RUNNING" if pma_st.get("running") else ("NOT INSTALLED" if not pma_st.get("installed") else "STOPPED")
    pma_color = "bold green" if pma_st.get("running") else ("yellow" if not pma_st.get("installed") else "bold red")
    table.add_row(
        "phpMyAdmin",
        "Admin Tool (Core)",
        f"[{pma_color}]{pma_status_label}[/{pma_color}]",
        pma_st.get("url", "http://127.0.0.1:8080") if pma_st.get("running") else "-"
    )

    # PHP-FPM Pools
    if PHP_DIR.exists():
        for d in sorted(PHP_DIR.iterdir()):
            if d.is_dir() and (d / "bin" / "php").exists():
                st = get_fpm_status(d.name)
                table.add_row(
                    f"PHP {d.name}",
                    "PHP-FPM (Core)",
                    "[bold green]RUNNING[/bold green]" if st.get("running") else "[bold red]STOPPED[/bold red]",
                    f"Socket: {st.get('socket')}"
                )

    console.print(table)

    # Modules
    modules = get_module_manager().list_modules()
    if modules:
        mod_table = Table(title="ndev Dynamic Modules (~/.ndev/modules/)")
        mod_table.add_column("Module", style="bold cyan")
        mod_table.add_column("Category", style="magenta")
        mod_table.add_column("Status")
        mod_table.add_column("Ports / Details")
        for m in modules:
            st = m.status()
            mod_table.add_row(
                m.display_name,
                m.category.title(),
                "[bold green]RUNNING[/bold green]" if st.get("running") else ("[yellow]NOT INSTALLED[/yellow]" if not st.get("installed") else "[bold red]STOPPED[/bold red]"),
                st.get("details", "-")
            )
        console.print(mod_table)
