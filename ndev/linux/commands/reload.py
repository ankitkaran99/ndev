import typer
from rich.console import Console
from ndev.common.logger import logger
from ndev.linux.runtime.services import reload_service, manage_all_services

console = Console()

def reload_cmd(target: str = typer.Argument(None, help="PHP version, core service (e.g. nginx, pma), or 'all' to reload")):
    """Gracefully reload service configuration (e.g. Nginx after vhost changes or PHP-FPM pools)."""
    if not target:
        from ndev.common.utils import get_version_or_prompt
        try:
            target = get_version_or_prompt(None, "PHP version, service, or 'all' to reload")
        except Exception:
            pass

    if not target:
        logger.error("No version or service specified.")
        raise typer.Exit(code=1)

    t = target.lower().strip()
    if t == "all":
        console.print("[bold blue]Reloading all local services...[/bold blue]")
        results = manage_all_services("reload")
        for svc, ok, msg in results:
            if ok:
                console.print(f"[bold green]✓ {svc}: {msg}[/bold green]")
            else:
                console.print(f"[bold red]✗ {svc}: {msg}[/bold red]")
        return

    try:
        ok, msg = reload_service(target)
        if ok:
            console.print(f"[bold green]✓ {msg}[/bold green]")
        else:
            logger.error(msg)
            raise typer.Exit(code=1)
    except Exception as e:
        logger.error(f"Failed to reload service: {e}")
        raise typer.Exit(code=1)
