import os
import sys
import shutil
import subprocess
import typer
from pathlib import Path
from typing import Optional
from rich.console import Console
from ndev.common.logger import logger
from ndev.common.utils import which_binary

console = Console()

db_app = typer.Typer(help="Manage MySQL databases and users", invoke_without_command=True)

# Shared options for commands
def execute_sql_mysql(host: str, port: int, user: str, password: Optional[str], sql: str) -> subprocess.CompletedProcess:
    client = which_binary("mariadb") or which_binary("mysql") or "mysql"
    cmd = [client, "-h", host, "-P", str(port), "-u", user, "--batch", "--skip-column-names"]
    if password:
        cmd.append(f"--password={password}")
    return subprocess.run(cmd, input=sql, capture_output=True, text=True)

def confirm_destructive(force: bool, database: str, message: str):
    if force:
        return
    console.print(f"\n[bold yellow]WARNING: {message}[/bold yellow]")
    confirm = typer.prompt("Type the database/username to confirm")
    if confirm != database:
        logger.error("Confirmation failed. Aborting.")
        raise typer.Exit(code=1)

def run_wizard():
    console.print("\n========================================")
    console.print("      NDev MySQL Database Manager Wizard")
    console.print("========================================")
    
    # 1. Connection Details
    host = typer.prompt("Host", default="localhost")
    port = typer.prompt("Port", default=3306, type=int)
    
    admin_user = typer.prompt("Admin username", default="root")
    admin_password = typer.prompt("Admin password", default="", hide_input=True)
    
    # 2. Action
    console.print("\nOperation:")
    console.print("  1) Create Database")
    console.print("  2) Drop Database")
    console.print("  3) Export Database (mysqldump)")
    console.print("  4) Import Database (.sql file)")
    console.print("  5) Create User")
    console.print("  6) Drop User")
    op_choice = typer.prompt("Choice [1-6]", default=1, type=int)
    
    action_map = {1: "create-db", 2: "drop-db", 3: "export-db", 4: "import-db", 5: "create-user", 6: "drop-user"}
    action = action_map.get(op_choice, "create-db")
    
    if action == "import-db":
        sql_file = typer.prompt("Path to .sql file to import").strip()
        target_db = typer.prompt("Database name (optional, press Enter to skip)", default="")
        execute_import_db(host, port, admin_user, admin_password, sql_file, target_db or None)
        return

    target_name = typer.prompt("Database/Username")
    if not target_name:
        logger.error("Target name is required.")
        raise typer.Exit(code=1)
        
    # Execute actions
    if action == "create-db":
        owner = typer.prompt("User to grant privileges to (optional)", default="")
        user_host = typer.prompt("Host for mysql user (optional)", default="%") if owner else "%"
        execute_create_db(host, port, admin_user, admin_password, target_name, owner, user_host, "utf8mb4", "utf8mb4_unicode_ci")
    elif action == "drop-db":
        confirm_destructive(False, target_name, f"You are about to DROP database '{target_name}' permanently.")
        execute_drop_db(host, port, admin_user, admin_password, target_name)
    elif action == "export-db":
        output_path = typer.prompt("Output SQL file path (optional, press Enter for default stdout/filename)", default=f"{target_name}.sql")
        execute_export_db(host, port, admin_user, admin_password, target_name, output_path)
    elif action == "create-user":
        new_password = typer.prompt("New password for user", hide_input=True)
        grant_db = typer.prompt("Database to grant privileges to", default=target_name)
        user_host = typer.prompt("Host for mysql user (optional)", default="%")
        execute_create_user(host, port, admin_user, admin_password, target_name, new_password, grant_db, user_host)
    elif action == "drop-user":
        confirm_destructive(False, target_name, f"You are about to DROP user '{target_name}' permanently.")
        execute_drop_user(host, port, admin_user, admin_password, target_name, "%")

def execute_create_db(host: str, port: int, user: str, password: Optional[str], database: str, owner: str, user_host: str, charset: str, collation: str):
    logger.info(f"Creating MySQL database '{database}'...")
    if not shutil.which("mysql"):
        logger.error("mysql CLI tool not found.")
        raise typer.Exit(code=1)
    sql = f"CREATE DATABASE IF NOT EXISTS `{database}` CHARACTER SET {charset} COLLATE {collation};"
    res = execute_sql_mysql(host, port, user, password, sql)
    if res.returncode != 0:
        logger.error(f"MySQL Error:\n{res.stderr}")
        raise typer.Exit(code=1)
        
    if owner:
        logger.info(f"Granting all privileges on {database} to {owner}...")
        grant_sql = f"GRANT ALL PRIVILEGES ON `{database}`.* TO '{owner}'@'{user_host}'; FLUSH PRIVILEGES;"
        res = execute_sql_mysql(host, port, user, password, grant_sql)
        if res.returncode != 0:
            logger.error(f"MySQL Error:\n{res.stderr}")
            raise typer.Exit(code=1)
    console.print(f"[bold green]Database '{database}' created successfully.[/bold green]")

def execute_drop_db(host: str, port: int, user: str, password: Optional[str], database: str):
    logger.info(f"Dropping MySQL database '{database}'...")
    if not shutil.which("mysql"):
        logger.error("mysql CLI tool not found.")
        raise typer.Exit(code=1)
    sql = f"DROP DATABASE IF EXISTS `{database}`;"
    res = execute_sql_mysql(host, port, user, password, sql)
    if res.returncode != 0:
        logger.error(f"MySQL Error:\n{res.stderr}")
        raise typer.Exit(code=1)
    console.print(f"[bold green]Database '{database}' dropped successfully.[/bold green]")

def execute_export_db(
    host: str,
    port: int,
    user: str,
    password: Optional[str],
    database: str,
    output: Optional[str] = None,
    quick: bool = True,
    single_transaction: bool = True,
    routines: bool = True,
    triggers: bool = True
):
    logger.info(f"Exporting MySQL database '{database}'...")
    if not shutil.which("mysqldump"):
        logger.error("mysqldump CLI tool not found.")
        raise typer.Exit(code=1)

    cmd = ["mysqldump", "-h", host, "-P", str(port), "-u", user]
    if password:
        cmd.append(f"--password={password}")
    if quick:
        cmd.append("--quick")
    if single_transaction:
        cmd.append("--single-transaction")
    if routines:
        cmd.append("--routines")
    if triggers:
        cmd.append("--triggers")
    cmd.append(database)

    if output:
        out_path = os.path.abspath(output)
        out_dir = os.path.dirname(out_path)
        if out_dir and not os.path.exists(out_dir):
            os.makedirs(out_dir, exist_ok=True)
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                res = subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE, text=True)
        except Exception as e:
            logger.error(f"Failed to open output file '{out_path}': {e}")
            raise typer.Exit(code=1)
        if res.returncode != 0:
            logger.error(f"mysqldump Error:\n{res.stderr}")
            raise typer.Exit(code=1)
        console.print(f"[bold green]Database '{database}' exported successfully to '{out_path}'.[/bold green]")
    else:
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            logger.error(f"mysqldump Error:\n{res.stderr}")
            raise typer.Exit(code=1)
        sys.stdout.write(res.stdout)

def execute_import_db(
    host: str,
    port: int,
    user: str,
    password: Optional[str],
    sql_file: str,
    database: Optional[str] = None,
):
    sql_path = Path(sql_file).expanduser().resolve()
    if not sql_path.exists():
        logger.error(f"SQL file not found: {sql_path}")
        raise typer.Exit(code=1)

    client = which_binary("mariadb") or which_binary("mysql") or "mysql"
    if not shutil.which(client):
        logger.error(f"MySQL / MariaDB client ({client}) not found in PATH.")
        raise typer.Exit(code=1)

    # Resolve password if not provided
    if password is None and user == "root":
        res = subprocess.run([client, "-h", host, "-P", str(port), "-u", "root", "--password=root", "-e", "SELECT 1;"], capture_output=True)
        if res.returncode == 0:
            password = "root"
        else:
            res_blank = subprocess.run([client, "-h", host, "-P", str(port), "-u", "root", "-e", "SELECT 1;"], capture_output=True)
            if res_blank.returncode == 0:
                password = ""
            else:
                password = "root"

    # If target database specified, ensure it exists
    if database:
        create_sql = f"CREATE DATABASE IF NOT EXISTS `{database}`;"
        res_create = execute_sql_mysql(host, port, user, password, create_sql)
        if res_create.returncode != 0:
            logger.error(f"Failed to ensure database '{database}' exists: {res_create.stderr}")
            raise typer.Exit(code=1)

    cmd = [client, "-h", host, "-P", str(port), "-u", user]
    if password:
        cmd.append(f"--password={password}")
    if database:
        cmd.append(database)

    target_desc = f"database '{database}'" if database else "MariaDB / MySQL"
    console.print(f"[bold yellow]Importing '{sql_path.name}' ({sql_path.stat().st_size:,} bytes) into {target_desc}...[/bold yellow]")

    try:
        with open(sql_path, "r", encoding="utf-8", errors="ignore") as f:
            res = subprocess.run(cmd, stdin=f, capture_output=True, text=True)
    except Exception as e:
        logger.error(f"Failed to read SQL file '{sql_path}': {e}")
        raise typer.Exit(code=1)

    if res.returncode != 0:
        logger.error(f"MySQL Import Error:\n{res.stderr.strip()}")
        raise typer.Exit(code=1)

    console.print(f"[bold green]✓ Successfully imported '{sql_path.name}' into {target_desc}![/bold green]")

def execute_create_user(host: str, port: int, user: str, password: Optional[str], new_user: str, new_pass: str, grant_db: Optional[str], user_host: str):
    logger.info(f"Creating user '{new_user}' on MySQL...")
    if not shutil.which("mysql"):
        logger.error("mysql CLI tool not found.")
        raise typer.Exit(code=1)
    sql = f"CREATE USER IF NOT EXISTS '{new_user}'@'{user_host}' IDENTIFIED BY '{new_pass}';"
    res = execute_sql_mysql(host, port, user, password, sql)
    if res.returncode != 0:
        logger.error(f"MySQL Error:\n{res.stderr}")
        raise typer.Exit(code=1)
        
    if grant_db:
        logger.info(f"Granting all privileges on {grant_db}.* to {new_user}...")
        grant_sql = f"GRANT ALL PRIVILEGES ON `{grant_db}`.* TO '{new_user}'@'{user_host}'; FLUSH PRIVILEGES;"
        res = execute_sql_mysql(host, port, user, password, grant_sql)
        if res.returncode != 0:
            logger.error(f"MySQL Error:\n{res.stderr}")
            raise typer.Exit(code=1)
    console.print(f"[bold green]User '{new_user}' created successfully.[/bold green]")

def execute_drop_user(host: str, port: int, user: str, password: Optional[str], drop_user: str, user_host: str):
    logger.info(f"Dropping user '{drop_user}' on MySQL...")
    if not shutil.which("mysql"):
        logger.error("mysql CLI tool not found.")
        raise typer.Exit(code=1)
    sql = f"DROP USER IF EXISTS '{drop_user}'@'{user_host}'; FLUSH PRIVILEGES;"
    res = execute_sql_mysql(host, port, user, password, sql)
    if res.returncode != 0:
        logger.error(f"MySQL Error:\n{res.stderr}")
        raise typer.Exit(code=1)
    console.print(f"[bold green]User '{drop_user}' dropped successfully.[/bold green]")

# CLI command entry points
@db_app.callback(invoke_without_command=True)
def db_callback(ctx: typer.Context):
    """Wizard to manage databases & users if run without subcommands."""
    if ctx.invoked_subcommand is None:
        run_wizard()

@db_app.command("create")
@db_app.command("create-db")
def create_db_cmd(
    name: str = typer.Argument(None, help="Database name"),
    host: str = typer.Option("localhost", "--host", "-h", help="Database host"),
    port: int = typer.Option(3306, "--port", "-P", help="Database port"),
    user: str = typer.Option("root", "--user", "-u", help="Admin username"),
    password: Optional[str] = typer.Option(None, "--password", "-p", help="Admin password"),
    owner: Optional[str] = typer.Option(None, "--owner", help="MySQL user to grant privileges on"),
    user_host: str = typer.Option("%", "--user-host", help="MySQL user host (default: %)"),
    charset: str = typer.Option("utf8mb4", "--charset", help="MySQL charset"),
    collation: str = typer.Option("utf8mb4_unicode_ci", "--collation", help="MySQL collation")
):
    """Create a MySQL database."""
    if not name:
        name = typer.prompt("Database name").strip()
    if not name:
        logger.error("Database name is required.")
        raise typer.Exit(code=1)
    execute_create_db(host, port, user, password, name, owner or "", user_host, charset, collation)

@db_app.command("drop")
@db_app.command("drop-db")
def drop_db_cmd(
    name: str = typer.Argument(None, help="Database name"),
    host: str = typer.Option("localhost", "--host", "-h", help="Database host"),
    port: int = typer.Option(3306, "--port", "-P", help="Database port"),
    user: str = typer.Option("root", "--user", "-u", help="Admin username"),
    password: Optional[str] = typer.Option(None, "--password", "-p", help="Admin password"),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation prompt")
):
    """Drop a MySQL database."""
    if not name:
        name = typer.prompt("Database name").strip()
    if not name:
        logger.error("Database name is required.")
        raise typer.Exit(code=1)
    confirm_destructive(force, name, f"You are about to DROP database '{name}' permanently.")
    execute_drop_db(host, port, user, password, name)

@db_app.command("export")
@db_app.command("export-db")
@db_app.command("dump")
def export_db_cmd(
    name: str = typer.Argument(None, help="Database name"),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Output SQL file path (prints to stdout if omitted)"),
    host: str = typer.Option("localhost", "--host", "-h", help="Database host"),
    port: int = typer.Option(3306, "--port", "-P", help="Database port"),
    user: str = typer.Option("root", "--user", "-u", help="Admin username"),
    password: Optional[str] = typer.Option(None, "--password", "-p", help="Admin password"),
    quick: bool = typer.Option(True, "--quick/--no-quick", help="Retrieve rows for a table from the server a row at a time"),
    single_transaction: bool = typer.Option(True, "--single-transaction/--no-single-transaction", help="Dump transactional tables in consistent state"),
    routines: bool = typer.Option(True, "--routines/--no-routines", help="Dump stored routines (procedures and functions)"),
    triggers: bool = typer.Option(True, "--triggers/--no-triggers", help="Dump triggers")
):
    """Export/dump a MySQL database using mysqldump."""
    if not name:
        name = typer.prompt("Database name").strip()
    if not name:
        logger.error("Database name is required.")
        raise typer.Exit(code=1)
    execute_export_db(
        host=host,
        port=port,
        user=user,
        password=password,
        database=name,
        output=output,
        quick=quick,
        single_transaction=single_transaction,
        routines=routines,
        triggers=triggers
    )

@db_app.command("import")
@db_app.command("import-db")
def import_db_cmd(
    target: Optional[str] = typer.Argument(None, help="Path to .sql file OR database name"),
    file_or_db: Optional[str] = typer.Argument(None, help="Path to .sql file if database name was specified first, or database name"),
    database: Optional[str] = typer.Option(None, "--database", "-d", "--name", "-n", help="Target database name (optional if SQL dump contains CREATE DATABASE / USE)"),
    host: str = typer.Option("localhost", "--host", "-h", help="Database host"),
    port: int = typer.Option(3306, "--port", "-P", help="Database port"),
    user: str = typer.Option("root", "--user", "-u", help="Admin username"),
    password: Optional[str] = typer.Option(None, "--password", "-p", help="Admin password (default: root)"),
):
    """Import a SQL dump file into MariaDB/MySQL."""
    sql_file = None
    target_db = database

    if target:
        p_target = Path(target).expanduser()
        if p_target.exists() or target.endswith(".sql"):
            sql_file = str(p_target)
            if file_or_db and not target_db:
                target_db = file_or_db
        else:
            target_db = target
            if file_or_db:
                sql_file = str(Path(file_or_db).expanduser())
    elif file_or_db:
        sql_file = str(Path(file_or_db).expanduser())

    if not sql_file:
        sql_file = typer.prompt("Path to .sql file").strip()
    if not sql_file:
        logger.error("SQL file path is required.")
        raise typer.Exit(code=1)

    execute_import_db(
        host=host,
        port=port,
        user=user,
        password=password,
        sql_file=sql_file,
        database=target_db,
    )

@db_app.command("create-user")
def create_user_cmd(
    username: str = typer.Argument(None, help="Username"),
    new_password: str = typer.Option(None, "--new-password", help="Password for the user"),
    host: str = typer.Option("localhost", "--host", "-h", help="Database host"),
    port: int = typer.Option(3306, "--port", "-P", help="Database port"),
    user: str = typer.Option("root", "--user", "-u", help="Admin username"),
    password: Optional[str] = typer.Option(None, "--password", "-p", help="Admin password"),
    grant_db: Optional[str] = typer.Option(None, "--grant-db", help="Database to grant privileges to"),
    user_host: str = typer.Option("%", "--user-host", help="MySQL user host (default: %)")
):
    """Create a database user."""
    if not username:
        username = typer.prompt("Username").strip()
    if not username:
        logger.error("Username is required.")
        raise typer.Exit(code=1)
    if not new_password:
        new_password = typer.prompt("Password for the user", hide_input=True).strip()
    if not new_password:
        logger.error("Password is required.")
        raise typer.Exit(code=1)
    db_to_grant = grant_db if grant_db else username
    execute_create_user(host, port, user, password, username, new_password, db_to_grant, user_host)

@db_app.command("drop-user")
def drop_user_cmd(
    username: str = typer.Argument(None, help="Username"),
    host: str = typer.Option("localhost", "--host", "-h", help="Database host"),
    port: int = typer.Option(3306, "--port", "-P", help="Database port"),
    user: str = typer.Option("root", "--user", "-u", help="Admin username"),
    password: Optional[str] = typer.Option(None, "--password", "-p", help="Admin password"),
    user_host: str = typer.Option("%", "--user-host", help="MySQL user host (default: %)"),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation prompt")
):
    """Drop a database user."""
    if not username:
        username = typer.prompt("Username").strip()
    if not username:
        logger.error("Username is required.")
        raise typer.Exit(code=1)
    confirm_destructive(force, username, f"You are about to DROP user '{username}' permanently.")
    execute_drop_user(host, port, user, password, username, user_host)


def configure_mariadb_root_password(new_password: str = "root", sudo_password: Optional[str] = None) -> bool:
    """
    Configure MariaDB root account to allow password authentication (e.g. root/root)
    across localhost, 127.0.0.1, and %.
    Fixes ERROR 1698 (28000): Access denied for user 'root'@'localhost'
    caused by default unix_socket authentication on Linux.
    """
    from ndev.linux.runtime.nginx_helper import run_privileged_command
    from ndev.common.utils import which_binary

    client_bin = which_binary("mariadb") or which_binary("mysql") or "mariadb"

    # 1. Ensure MariaDB service is active
    try:
        run_privileged_command(["systemctl", "start", "mariadb"], password=sudo_password, check=False)
    except Exception:
        pass

    # 2. Detect MariaDB unix socket path
    socket_candidates = [
        Path("/run/mysql/mysql.sock"),
        Path("/run/mysqld/mysqld.sock"),
        Path("/var/run/mysqld/mysqld.sock"),
        Path("/var/lib/mysql/mysql.sock"),
    ]
    socket_args: list[str] = []
    for s in socket_candidates:
        try:
            if s.exists():
                socket_args = ["-S", str(s)]
                break
        except OSError:
            continue

    # 3. Dual auth (unix_socket + password) attempt for localhost
    dual_auth_sql = (
        f"ALTER USER 'root'@'localhost' IDENTIFIED VIA mysql_native_password USING PASSWORD('{new_password}') OR unix_socket; "
        "FLUSH PRIVILEGES;"
    )
    try:
        run_privileged_command([client_bin] + socket_args + ["-u", "root", "-e", dual_auth_sql], password=sudo_password, check=False)
    except Exception as e:
        logger.debug(f"Dual auth attempt: {e}")

    # 4. Standard root password & network user creation
    batch_sql = (
        f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{new_password}'; "
        f"CREATE USER IF NOT EXISTS 'root'@'127.0.0.1' IDENTIFIED BY '{new_password}'; "
        f"ALTER USER 'root'@'127.0.0.1' IDENTIFIED BY '{new_password}'; "
        f"CREATE USER IF NOT EXISTS 'root'@'%' IDENTIFIED BY '{new_password}'; "
        f"ALTER USER 'root'@'%' IDENTIFIED BY '{new_password}'; "
        "GRANT ALL PRIVILEGES ON *.* TO 'root'@'localhost' WITH GRANT OPTION; "
        "GRANT ALL PRIVILEGES ON *.* TO 'root'@'127.0.0.1' WITH GRANT OPTION; "
        "GRANT ALL PRIVILEGES ON *.* TO 'root'@'%' WITH GRANT OPTION; "
        "FLUSH PRIVILEGES;"
    )

    try:
        run_privileged_command([client_bin] + socket_args + ["-u", "root", "-f", "-e", batch_sql], password=sudo_password, check=False)
    except Exception as e:
        logger.debug(f"Batch SQL config: {e}")

    # Also try if root already has password set
    try:
        run_privileged_command([client_bin] + socket_args + ["-u", "root", f"--password={new_password}", "-f", "-e", batch_sql], password=sudo_password, check=False)
    except Exception:
        pass

    # 5. Fallback individual statements
    sql_statements = [
        f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{new_password}';",
        f"SET PASSWORD FOR 'root'@'localhost' = PASSWORD('{new_password}');",
        f"CREATE USER IF NOT EXISTS 'root'@'127.0.0.1' IDENTIFIED BY '{new_password}';",
        f"ALTER USER 'root'@'127.0.0.1' IDENTIFIED BY '{new_password}';",
        f"CREATE USER IF NOT EXISTS 'root'@'%' IDENTIFIED BY '{new_password}';",
        f"ALTER USER 'root'@'%' IDENTIFIED BY '{new_password}';",
        "GRANT ALL PRIVILEGES ON *.* TO 'root'@'localhost' WITH GRANT OPTION;",
        "GRANT ALL PRIVILEGES ON *.* TO 'root'@'127.0.0.1' WITH GRANT OPTION;",
        "GRANT ALL PRIVILEGES ON *.* TO 'root'@'%' WITH GRANT OPTION;",
        "FLUSH PRIVILEGES;",
    ]

    for sql in sql_statements:
        try:
            cmd = [client_bin] + socket_args + ["-u", "root", "-e", sql]
            run_privileged_command(cmd, password=sudo_password, check=False)
        except Exception:
            pass

    # 6. Verify if connection succeeds via TCP
    for h in ["127.0.0.1", "localhost"]:
        try:
            test_cmd = [client_bin, "-h", h, "-P", "3306", "-u", "root", f"--password={new_password}", "-e", "SELECT 1;"]
            res = subprocess.run(test_cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                return True
        except Exception:
            pass

    return False


@db_app.command("set-root-password")
@db_app.command("reset-root")
def set_root_password_cmd(
    password: str = typer.Option("root", "--password", "-p", help="New root password (default: root)"),
):
    """Set or reset MariaDB root password and enable password login across localhost and 127.0.0.1."""
    if os.geteuid() != 0:
        console.print("[bold yellow]MariaDB root configuration requires administrator privileges. Elevating via sudo...[/bold yellow]")
        cmd = [
            "sudo",
            sys.executable,
            "-m",
            "ndev",
            "db",
            "set-root-password",
            "--password",
            password,
        ]
        try:
            res = subprocess.run(cmd)
            raise typer.Exit(code=res.returncode)
        except KeyboardInterrupt:
            console.print("\n[red]Cancelled by user.[/red]")
            raise typer.Exit(code=130)

    console.print(f"[bold yellow]Configuring MariaDB root access with password '{password}'...[/bold yellow]")
    ok = configure_mariadb_root_password(new_password=password)
    if ok:
        console.print(f"[bold green]✓ MariaDB root password configured successfully! (user: root, password: {password})[/bold green]")
        console.print(f"[dim]You can now connect via phpMyAdmin, Laravel, or CLI using user 'root' and password '{password}'.[/dim]")
    else:
        logger.error("Failed to configure MariaDB root password. Ensure MariaDB is running and you have administrator privileges.")
        raise typer.Exit(code=1)

