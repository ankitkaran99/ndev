import subprocess
import shlex
import sys
from rich.console import Console
from ndev.common.logger import logger

console = Console()

def run_command(cmd, cwd=None, env=None, check=True, capture_output=False, show_logs=True):
    """Run a shell command, printing output in real-time or capturing it."""
    if isinstance(cmd, str):
        cmd_args = shlex.split(cmd)
    else:
        cmd_args = cmd
        
    logger.debug(f"Running command: {' '.join(shlex.quote(arg) for arg in cmd_args)} in cwd={cwd}")
    
    if capture_output:
        res = subprocess.run(cmd_args, cwd=cwd, env=env, capture_output=True, text=True)
        if check and res.returncode != 0:
            logger.error(f"Command failed with exit code {res.returncode}")
            logger.error(f"Stdout: {res.stdout}")
            logger.error(f"Stderr: {res.stderr}")
            raise subprocess.CalledProcessError(res.returncode, cmd_args, res.stdout, res.stderr)
        return res
        
    p = subprocess.Popen(
        cmd_args,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1
    )
    
    output_lines = []
    if p.stdout:
        for line in p.stdout:
            if show_logs:
                sys.stdout.write(line)
                sys.stdout.flush()
            output_lines.append(line)
            
    p.wait()
    if check and p.returncode != 0:
        output_str = "".join(output_lines)
        if not show_logs:
            logger.error(f"Command failed with exit code {p.returncode}")
            logger.error("Command output:\n" + output_str)
        raise subprocess.CalledProcessError(p.returncode, cmd_args, output_str)
    return p.returncode

def get_version_or_prompt(version: str = None, prompt_message: str = "PHP version") -> str:
    """Return the provided version, the active version if set, or prompt the user."""
    import typer
    from ndev.common.constants import CURRENT_LINK, PHP_DIR
    
    if version:
        return version
        
    if CURRENT_LINK.exists() and CURRENT_LINK.is_symlink():
        return CURRENT_LINK.resolve().name
        
    installed_versions = []
    if PHP_DIR.exists():
        for path in PHP_DIR.iterdir():
            if path.is_dir():
                installed_versions.append(path.name)
                
    if installed_versions:
        from packaging.version import parse as parse_version
        try:
            installed_versions = sorted(installed_versions, key=parse_version)
        except Exception:
            installed_versions = sorted(installed_versions)
            
        console.print("\n[bold]Installed PHP Versions[/bold]")
        console.print("----------------------")
        for i, v in enumerate(installed_versions):
            console.print(f" {i + 1}) {v}")
        console.print("")
        
        try:
            choice = typer.prompt("Select PHP version index or enter version directly", default="1")
            try:
                idx = int(choice)
                if 1 <= idx <= len(installed_versions):
                    return installed_versions[idx - 1]
            except ValueError:
                return choice.strip()
        except Exception:
            pass
            
    return typer.prompt(prompt_message).strip()

def resolve_installed_version(version: str | None) -> str | None:
    """Resolve an installed PHP version, matching exact name or major.minor prefix."""
    if not version:
        return version
    from ndev.common.constants import PHP_DIR
    if not PHP_DIR.exists():
        return version
    direct_path = PHP_DIR / version
    if direct_path.exists() and direct_path.is_dir():
        return version
    # Try prefix matching (e.g. '8.4' -> '8.4.27')
    matches = [
        d.name for d in PHP_DIR.iterdir()
        if d.is_dir() and (d.name == version or d.name.startswith(f"{version}."))
    ]
    if matches:
        from packaging.version import parse as parse_version
        try:
            matches.sort(key=parse_version, reverse=True)
        except Exception:
            matches.sort(reverse=True)
        return matches[0]
    return version

def which_binary(cmd: str) -> str | None:
    """
    Find executable in PATH plus standard system admin/daemon directories
    (/usr/sbin, /sbin, /usr/local/sbin, ~/.local/bin, ~/.ndev/bin).
    Essential on Linux where daemons (e.g. nginx, mysqld) are in /usr/sbin,
    which is not in standard non-root user PATH.
    """
    if not cmd:
        return None
    import shutil
    import os
    from pathlib import Path
    from ndev.common.constants import NDEV_DIR

    found = shutil.which(cmd)
    if found:
        return found

    p = Path(cmd)
    if p.is_file() and os.access(p, os.X_OK):
        return str(p.resolve())

    extra_dirs = [
        "/usr/sbin",
        "/sbin",
        "/usr/local/sbin",
        "/usr/bin",
        "/bin",
        "/usr/local/bin",
        str(Path.home() / ".local" / "bin"),
        str(NDEV_DIR / "bin"),
    ]
    path_env = os.environ.get("PATH", "")
    extended_path = ":".join([path_env] + extra_dirs) if path_env else ":".join(extra_dirs)
    return shutil.which(cmd, path=extended_path)
