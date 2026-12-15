"""
Textual TUI dashboard for ndev (Linux PHP-FPM/Nginx/MariaDB stack manager).
"""
from __future__ import annotations

import asyncio
import datetime
import os
import re
import shutil
import subprocess
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    RichLog,
    Select,
    TabbedContent,
    TabPane,
)

from ndev.common.constants import NDEV_DIR, PHP_DIR, CURRENT_LINK, LOGS_DIR
from ndev.common.utils import which_binary
from ndev.linux.runtime.fpm import get_fpm_status, start_fpm, stop_fpm, restart_fpm
from ndev.linux.runtime.pma import get_pma_status, start_pma, stop_pma, restart_pma, setup_pma
from ndev.linux.runtime.mailpit import get_mailpit_status, start_mailpit, stop_mailpit, restart_mailpit, is_installed as is_mailpit_installed, setup_mailpit
from ndev.linux.runtime import upgrade as upgrade_core


# ── CSS STYLESHEET ────────────────────────────────────────────────────────────

TUI_CSS = """
Screen {
    background: $surface;
    color: $text;
}

ModalScreen {
    align: center middle;
    background: rgba(0, 0, 0, 0.75);
}

#modal-dialog {
    width: 65;
    height: auto;
    max-height: 90%;
    background: $surface;
    border: thick $primary;
    padding: 1 2;
}

.modal-input-row {
    height: auto;
    margin-bottom: 1;
}

.modal-input-row Input {
    width: 1fr;
}

.modal-input-row Button {
    width: auto;
    min-width: 14;
    margin-left: 1;
}

#modal-title {
    text-style: bold;
    color: $accent;
    margin-bottom: 1;
    text-align: center;
}

.modal-label {
    text-style: bold;
    margin-top: 1;
    margin-bottom: 0;
}

.modal-input {
    margin-bottom: 1;
}

#modal-buttons {
    layout: horizontal;
    height: auto;
    margin-top: 1;
    align: right middle;
}

#modal-buttons Button {
    margin-left: 1;
}

#app-grid {
    layout: horizontal;
    height: 1fr;
    width: 1fr;
}

#sidebar {
    width: 36;
    min-width: 32;
    max-width: 40;
    height: 1fr;
    background: $panel;
    border-right: vkey $primary-background;
    padding: 1;
}

.sidebar-section {
    height: auto;
    margin-bottom: 1;
    background: $surface;
    border: round $primary-background;
    padding: 0 1 1 1;
}

.section-title {
    text-style: bold;
    color: $accent;
    margin: 1 0;
    text-align: center;
}

.sidebar-btn {
    width: 100%;
    height: 3;
    margin-bottom: 1;
}

#main-content {
    width: 1fr;
    height: 1fr;
    padding: 1;
}

TabbedContent {
    height: 1fr;
}

TabPane {
    padding: 1;
    height: 1fr;
}

DataTable {
    height: 1fr;
    border: round $primary;
}

.tab-action-bar {
    layout: horizontal;
    height: auto;
    margin-top: 1;
    align: right middle;
}

.tab-action-bar Button {
    margin-left: 1;
}

#console-log {
    height: 1fr;
    border: round $accent;
    background: $background;
    color: $text;
    padding: 1;
}

#status-summary-box {
    height: auto;
    color: $text-muted;
    margin-top: 1;
    padding: 0 1 1 1;
    border: round $primary-background;
    background: $surface;
}

#status-summary-box Label {
    height: auto;
    width: 100%;
}
"""


def _pick_directory_os(initial_path: Optional[str] = None) -> Optional[str]:
    """Open native OS folder dialog via tkinter, zenity, or kdialog."""
    start_dir = Path(initial_path).resolve() if initial_path and Path(initial_path).exists() else Path.cwd()
    while not start_dir.exists() and start_dir.parent != start_dir:
        start_dir = start_dir.parent

    # Try tkinter first
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(
            title="Select Document Root Directory",
            initialdir=str(start_dir)
        )
        root.destroy()
        if selected:
            return str(Path(selected).resolve())
        elif selected == "":
            return None
    except Exception:
        pass

    # Try zenity (GNOME / GTK)
    try:
        import shutil, subprocess
        if shutil.which("zenity"):
            res = subprocess.run(
                ["zenity", "--file-selection", "--directory", f"--filename={start_dir}/", "--title=Select Document Root Directory"],
                capture_output=True,
                text=True
            )
            if res.returncode == 0 and res.stdout.strip():
                return str(Path(res.stdout.strip()).resolve())
    except Exception:
        pass

    # Try kdialog (KDE / Qt)
    try:
        import shutil, subprocess
        if shutil.which("kdialog"):
            res = subprocess.run(
                ["kdialog", "--getexistingdirectory", str(start_dir), "--title", "Select Document Root Directory"],
                capture_output=True,
                text=True
            )
            if res.returncode == 0 and res.stdout.strip():
                return str(Path(res.stdout.strip()).resolve())
    except Exception:
        pass

    return None


class SudoPasswordModal(ModalScreen[Optional[str]]):
    """Modal dialog to prompt for administrator (sudo) password when needed."""

    def __init__(self, action_name: str = "This operation") -> None:
        super().__init__()
        self.action_name = action_name

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label("🔐 Administrator Authentication", id="modal-title")
            yield Label(f"{self.action_name} requires administrator privileges.", classes="modal-label")
            yield Label("Enter your sudo password:", classes="modal-label")
            yield Input(password=True, placeholder="Password", id="input-sudo-pass", classes="modal-input")
            with Horizontal(id="modal-buttons"):
                yield Button("Authenticate", variant="primary", id="btn-auth-confirm")
                yield Button("Cancel", variant="default", id="btn-auth-cancel")

    def on_mount(self) -> None:
        try:
            self.query_one("#input-sudo-pass", Input).focus()
        except Exception:
            pass

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.query_one("#btn-auth-confirm", Button).press()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-auth-confirm":
            pwd_input = self.query_one("#input-sudo-pass", Input)
            pwd = pwd_input.value
            if not pwd:
                self.notify("Password is required.", severity="error")
                pwd_input.focus()
                return
            from ndev.linux.runtime.nginx_helper import validate_sudo_password
            if not validate_sudo_password(pwd):
                self.notify("Incorrect administrator password. Please try again.", severity="error")
                pwd_input.value = ""
                pwd_input.focus()
                return
            self.dismiss(pwd)
        else:
            self.dismiss(None)


class CreateVhostModal(ModalScreen[Optional[dict]]):
    """Modal dialog to create a new virtual host with local SSL on Linux."""

    def __init__(self, installed_phps: list[str], default_php: Optional[str] = None, needs_sudo: bool = False) -> None:
        super().__init__()
        self.installed_phps = installed_phps
        self.default_php = default_php or (installed_phps[0] if installed_phps else "8.4")
        self.needs_sudo = needs_sudo
        self._user_edited_root = False

    def compose(self) -> ComposeResult:
        php_options = [(v, v) for v in self.installed_phps] if self.installed_phps else [(self.default_php, self.default_php)]
        initial_php = self.default_php if self.default_php in [o[1] for o in php_options] else (php_options[0][1] if php_options else "8.4")
        default_root_placeholder = str(Path.home() / "Sites" / "app.test")

        with Vertical(id="modal-dialog"):
            yield Label("🌐 Create New Virtual Host", id="modal-title")
            yield Label("Domain Name (e.g. app.test):", classes="modal-label")
            yield Input(placeholder="app.test", id="input-vhost-domain", classes="modal-input")
            yield Label("Document Root Directory:", classes="modal-label")
            with Horizontal(classes="modal-input-row"):
                yield Input(placeholder=default_root_placeholder, id="input-vhost-root")
                yield Button("📁 Browse...", id="btn-vhost-browse", variant="primary")
            yield Label("PHP Version:", classes="modal-label")
            yield Select(php_options, value=initial_php, id="select-vhost-php", classes="modal-input")
            yield Checkbox("Enable Local SSL (HTTPS with mkcert)", value=True, id="chk-vhost-ssl")

            if self.needs_sudo:
                yield Label("🔐 Administrator (sudo) Password:", classes="modal-label")
                yield Input(
                    placeholder="Enter sudo password for /etc/nginx & /etc/hosts",
                    password=True,
                    id="input-vhost-password",
                    classes="modal-input"
                )

            with Horizontal(id="modal-buttons"):
                yield Button("Create VHost", variant="success", id="btn-modal-create")
                yield Button("Cancel", variant="default", id="btn-modal-cancel")

    def on_mount(self) -> None:
        try:
            self.query_one("#input-vhost-domain", Input).focus()
        except Exception:
            pass

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.query_one("#btn-modal-create", Button).press()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "input-vhost-domain":
            domain = event.value.strip()
            if not self._user_edited_root:
                root_input = self.query_one("#input-vhost-root", Input)
                if domain:
                    root_input.value = str(Path.home() / "Sites" / domain)
                else:
                    root_input.value = ""
        elif event.input.id == "input-vhost-root":
            domain = self.query_one("#input-vhost-domain", Input).value.strip()
            expected = str(Path.home() / "Sites" / domain) if domain else ""
            if event.value != expected:
                self._user_edited_root = bool(event.value.strip())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-vhost-browse":
            current_val = self.query_one("#input-vhost-root", Input).value.strip()
            if not current_val:
                domain = self.query_one("#input-vhost-domain", Input).value.strip()
                current_val = str(Path.home() / "Sites" / domain) if domain else str(Path.home() / "Sites")
            chosen = _pick_directory_os(current_val)
            if chosen:
                self._user_edited_root = True
                self.query_one("#input-vhost-root", Input).value = chosen
        elif event.button.id == "btn-modal-create":
            domain = self.query_one("#input-vhost-domain", Input).value.strip()
            root = self.query_one("#input-vhost-root", Input).value.strip()
            if not root and domain:
                root = str(Path.home() / "Sites" / domain)
            php_val = self.query_one("#select-vhost-php", Select).value
            php_ver = str(php_val) if (php_val is not None and php_val != Select.BLANK and php_val != getattr(Select, "NULL", None)) else self.default_php
            ssl = self.query_one("#chk-vhost-ssl", Checkbox).value

            if not domain:
                self.notify("Domain name is required.", severity="error")
                return
            if not root:
                self.notify("Document root directory is required.", severity="error")
                return

            password = None
            if self.needs_sudo:
                pwd_input = self.query_one("#input-vhost-password", Input)
                password = pwd_input.value
                if not password:
                    self.notify("Administrator (sudo) password is required.", severity="error")
                    pwd_input.focus()
                    return
                from ndev.linux.runtime.nginx_helper import validate_sudo_password
                if not validate_sudo_password(password):
                    self.notify("Incorrect administrator password. Please try again.", severity="error")
                    pwd_input.value = ""
                    pwd_input.focus()
                    return

            self.dismiss({
                "domain": domain,
                "root": root,
                "php": php_ver,
                "ssl": bool(ssl),
                "password": password,
            })
        else:
            self.dismiss(None)


class SwitchVhostPhpModal(ModalScreen[Optional[dict]]):
    """Modal dialog to switch PHP version for an existing virtual host."""

    def __init__(self, domain: str, installed_phps: list[str], current_php: Optional[str] = None) -> None:
        super().__init__()
        self.domain = domain
        self.installed_phps = installed_phps
        self.current_php = current_php

    def compose(self) -> ComposeResult:
        php_options = [(f"PHP {v}", v) for v in self.installed_phps]
        select_kwargs: dict[str, Any] = {
            "prompt": "No PHP versions installed" if not php_options else "Select PHP Version",
            "id": "select-switch-vhost-php",
            "classes": "modal-input",
        }
        if php_options:
            initial = self.current_php if self.current_php in self.installed_phps else php_options[0][1]
            select_kwargs["value"] = initial

        with Vertical(id="modal-dialog"):
            yield Label(f"🐘 Switch PHP for {self.domain}", id="modal-title")
            if self.current_php:
                yield Label(f"Current target: {self.current_php}", classes="modal-label")
            yield Label("Select Target PHP Version:", classes="modal-label")
            yield Select(php_options, **select_kwargs)
            with Horizontal(id="modal-buttons"):
                yield Button("Switch PHP", variant="primary", id="btn-modal-switch-php")
                yield Button("Cancel", variant="default", id="btn-modal-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-modal-switch-php":
            sel_val = self.query_one("#select-switch-vhost-php", Select).value
            has_sel = sel_val is not None and sel_val != Select.BLANK and sel_val != getattr(Select, "NULL", None)
            if not has_sel:
                self.notify("Please select a PHP version.", severity="warning")
                return
            self.dismiss({"php": str(sel_val)})
        else:
            self.dismiss(None)


class ConfirmActionModal(ModalScreen[bool]):
    """Generic confirmation dialog for deletions and uninstalls on Linux."""

    def __init__(self, title: str, message: str, confirm_label: str = "Confirm", variant: str = "error") -> None:
        super().__init__()
        self.title_text = title
        self.message_text = message
        self.confirm_label = confirm_label
        self.btn_variant = variant

    def compose(self) -> ComposeResult:
        with Vertical(id="modal-dialog"):
            yield Label(self.title_text, id="modal-title")
            yield Label(self.message_text, classes="modal-label")
            with Horizontal(id="modal-buttons"):
                yield Button(self.confirm_label, variant=self.btn_variant, id="btn-modal-confirm")
                yield Button("Cancel", variant="default", id="btn-modal-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-modal-confirm":
            self.dismiss(True)
        else:
            self.dismiss(False)


class InstallPhpModal(ModalScreen[Optional[dict]]):
    """Modal dialog to select and install a PHP runtime on Linux."""

    def __init__(self, popular_versions: Optional[list[str]] = None) -> None:
        super().__init__()
        self.popular_versions = popular_versions or []
        self._custom_versions_provided = popular_versions is not None

    def compose(self) -> ComposeResult:
        opts = [(f"PHP {v}", v) for v in self.popular_versions]
        select_kwargs: dict[str, Any] = {
            "prompt": "Fetching PHP releases from php.net..." if not opts else "Select PHP Release",
            "id": "select-php-ver",
            "classes": "modal-input",
        }
        if opts:
            select_kwargs["value"] = opts[0][1]

        with Vertical(id="modal-dialog"):
            yield Label("🐘 Install PHP Runtime", id="modal-title")
            yield Label("Select PHP Release:", classes="modal-label")
            yield Select(opts, **select_kwargs)
            yield Label("Or specify Custom Version (e.g. 8.6.0, 8.5, 8.4):", classes="modal-label")
            yield Input(placeholder="Leave blank to use selected release above", id="input-custom-ver", classes="modal-input")
            with Horizontal(id="modal-buttons"):
                yield Button("Install PHP", variant="success", id="btn-modal-install")
                yield Button("Cancel", variant="default", id="btn-modal-cancel")

    def on_mount(self) -> None:
        if not self._custom_versions_provided:
            self._load_live_versions()

    @work(exclusive=True)
    async def _load_live_versions(self) -> None:
        """Fetch latest PHP releases from php.net in the background and update the selector."""
        def _fetch() -> list[str]:
            from packaging.version import parse as parse_version
            from ndev.common.github import fetch_releases

            r8 = fetch_releases(8)
            r7 = fetch_releases(7)
            merged = {**r8, **r7}
            if not merged:
                return []
            return sorted(merged.keys(), key=parse_version, reverse=True)

        sel = self.query_one("#select-php-ver", Select)
        try:
            live_versions = await asyncio.to_thread(_fetch)
            if live_versions:
                opts = [(f"PHP {v}", v) for v in live_versions]
                sel.set_options(opts)
                sel.value = live_versions[0]
            else:
                sel.prompt = "Could not fetch releases (enter version below)"
        except Exception:
            sel.prompt = "Could not fetch releases (enter version below)"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-modal-install":
            custom = self.query_one("#input-custom-ver", Input).value.strip()
            sel_val = self.query_one("#select-php-ver", Select).value
            has_sel = sel_val is not None and sel_val != Select.BLANK and sel_val != getattr(Select, "NULL", None)
            version = custom if custom else (str(sel_val) if has_sel else "")
            if not version:
                self.notify("Please select a PHP release or enter a custom version.", severity="warning")
                return

            self.dismiss({
                "version": version,
            })
        else:
            self.dismiss(None)


# ── MAIN APPLICATION ──────────────────────────────────────────────────────────

class NdevDashboard(App):
    """Modern asynchronous TUI dashboard for ndev Linux."""

    TITLE = "ndev"
    SUB_TITLE = "Local Web Stack Dashboard (Linux)"
    CSS = TUI_CSS

    BINDINGS = [
        Binding("q", "quit", "Quit", priority=True),
        Binding("r", "refresh_all", "Refresh", priority=True),
        Binding("s", "start_all", "Start All"),
        Binding("x", "stop_all", "Stop All"),
        Binding("t", "restart_all", "Restart All"),
        Binding("l", "reload_nginx", "Reload Nginx"),
        Binding("u", "check_upgrades", "Check Upgrades"),
        Binding("U", "upgrade_stack", "Upgrade Stack"),
        Binding("v", "create_vhost", "Create VHost"),
        Binding("i", "install_php", "Install PHP"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._is_refreshing = False
        self._updating_selects = False
        self._available_logs: Dict[str, Path] = {}
        self._selected_service_key: Optional[str] = None
        self._sudo_password: Optional[str] = None

    def _needs_sudo(self) -> bool:
        """Check if elevated privileges are needed and require a password prompt."""
        if os.geteuid() == 0:
            return False
        from ndev.linux.runtime.nginx_helper import check_sudo_needs_password, validate_sudo_password
        if not check_sudo_needs_password():
            return False
        if self._sudo_password and validate_sudo_password(self._sudo_password):
            return False
        return True

    def ensure_sudo(self, action_name: str, callback: Callable[[Optional[str]], None]) -> None:
        """
        Ensure sudo access is ready before executing a privileged action.
        If sudo requires password and we don't have a valid cached password,
        present SudoPasswordModal. Once authenticated, cache password and invoke callback(password).
        If cancelled, notify user and abort action.
        If sudo does not require a password, invoke callback(self._sudo_password) immediately.
        """
        if not self._needs_sudo():
            callback(self._sudo_password)
            return

        def _on_pwd(pwd: Optional[str]) -> None:
            if pwd:
                self._sudo_password = pwd
                callback(pwd)
            else:
                self.notify("Administrator authentication cancelled.", severity="warning")

        self.push_screen(SudoPasswordModal(action_name), _on_pwd)

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)

        with Horizontal(id="app-grid"):
            # ── SIDEBAR ──
            with VerticalScroll(id="sidebar"):
                with Vertical(classes="sidebar-section"):
                    yield Label("⚡ Quick Actions", classes="section-title")
                    yield Button("▶ Start All", id="btn-start-all", variant="success", classes="sidebar-btn")
                    yield Button("⏹ Stop All", id="btn-stop-all", variant="error", classes="sidebar-btn")
                    yield Button("🔄 Restart All", id="btn-restart-all", variant="warning", classes="sidebar-btn")
                    yield Button("⚡ Reload Nginx", id="btn-reload-nginx", variant="primary", classes="sidebar-btn")
                    yield Button("🌐 New Virtual Host", id="btn-sidebar-create-vhost", variant="success", classes="sidebar-btn")
                    yield Button("🐘 Install PHP", id="btn-sidebar-install-php", variant="success", classes="sidebar-btn")
                    yield Button("🔍 Check Upgrades", id="btn-check-upgrades", variant="default", classes="sidebar-btn")
                    yield Button("🚀 Upgrade Stack", id="btn-upgrade-stack", variant="primary", classes="sidebar-btn")

                with Vertical(classes="sidebar-section"):
                    yield Label("🐘 Active PHP CLI", classes="section-title")
                    yield Select([], id="select-php-version", prompt="Select PHP Version")

                with Vertical(classes="sidebar-section"):
                    yield Label("📜 Service Logs", classes="section-title")
                    yield Select([], id="select-log-file", prompt="Select Log File")
                    yield Button("Tail Selected Log", id="btn-tail-log", variant="default", classes="sidebar-btn")

                with Vertical(id="status-summary-box", classes="sidebar-section"):
                    yield Label("🌐 Ports Reference", classes="section-title")
                    yield Label("• Nginx: 80 / 443 (SSL)")
                    yield Label("• MariaDB: 3306")
                    yield Label("• Redis: 6379")
                    yield Label("• PMA (phpMyAdmin): 8080")
                    yield Label("• Mailpit Web: 8025")
                    yield Label("• Mailpit SMTP: 1025")


            # ── MAIN CONTENT (TABS) ──
            with Container(id="main-content"):
                with TabbedContent(initial="tab-services"):
                    with TabPane("⚡ Services & Pools", id="tab-services"):
                        yield DataTable(id="table-services", cursor_type="row", zebra_stripes=True)
                        with Horizontal(classes="tab-action-bar"):
                            yield Button("Start Selected", id="btn-svc-start", variant="success")
                            yield Button("Stop Selected", id="btn-svc-stop", variant="error")
                            yield Button("Restart Selected", id="btn-svc-restart", variant="warning")
                            yield Button("Install Selected", id="btn-svc-install", variant="success")
                            yield Button("Open Web UI", id="btn-svc-open", variant="primary")
                            yield Button("Check Upgrades", id="btn-svc-check-upgrades", variant="default")

                    with TabPane("🌐 Virtual Hosts", id="tab-vhosts"):
                        yield DataTable(id="table-vhosts", cursor_type="row", zebra_stripes=True)
                        with Horizontal(classes="tab-action-bar"):
                            yield Button("＋ Create VHost", id="btn-vhost-create", variant="success")
                            yield Button("🐘 Switch PHP", id="btn-vhost-switch-php", variant="warning")
                            yield Button("✖ Delete Selected", id="btn-vhost-delete", variant="error")
                            yield Button("🌐 Open in Browser", id="btn-vhost-open", variant="primary")

                    with TabPane("🐘 PHP Runtimes", id="tab-php"):
                        yield DataTable(id="table-php", cursor_type="row", zebra_stripes=True)
                        with Horizontal(classes="tab-action-bar"):
                            yield Button("＋ Install PHP", id="btn-php-install", variant="success")
                            yield Button("✖ Uninstall Selected", id="btn-php-uninstall", variant="error")
                            yield Button("⭐ Set as Active CLI", id="btn-php-set-active", variant="primary")

                    with TabPane("📋 Live Console / Logs", id="tab-logs"):
                        yield RichLog(id="console-log", highlight=True, markup=True)
                        with Horizontal(classes="tab-action-bar"):
                            yield Button("Clear Console", id="btn-clear-console", variant="default")

        yield Footer()

    # ── LIFECYCLE HOOKS ───────────────────────────────────────────────────────

    async def on_mount(self) -> None:
        """Initialize data tables, populate dropdowns, and start background polling."""
        self._init_tables()
        self.log_message("[bold green]ndev Linux TUI dashboard loaded.[/bold green]")

        # Initial data load
        self._refresh_all_data(full_rebuild=True)

        # Polling timer every 3.5 seconds
        self.set_interval(3.5, self._on_poll_timer)

    def _init_tables(self) -> None:
        """Configure columns for all DataTables."""
        svc_table = self.query_one("#table-services", DataTable)
        svc_table.add_columns("Status", "Service", "Type", "PID", "Socket / Port / Details")

        vhost_table = self.query_one("#table-vhosts", DataTable)
        vhost_table.add_columns("Domain", "URL", "PHP Target", "SSL", "Document Root")

        php_table = self.query_one("#table-php", DataTable)
        php_table.add_columns("Version", "CLI Active", "FPM Status", "Socket Path", "Installation Directory")

    def _on_poll_timer(self) -> None:
        """Periodic background status update."""
        if not self._is_refreshing:
            self._refresh_all_data(full_rebuild=False)

    def log_message(self, message: str) -> None:
        """Append formatted timestamped text to the RichLog console widget."""
        def _write() -> None:
            now = datetime.datetime.now().strftime("%H:%M:%S")
            try:
                log_widget = self.query_one("#console-log", RichLog)
                log_widget.write(f"[dim]{now}[/dim] {message}")
            except Exception:
                pass

        if not self.is_mounted:
            return
        if hasattr(self, "_thread_id") and threading.get_ident() == self._thread_id:
            _write()
        else:
            try:
                self.call_from_thread(_write)
            except Exception:
                pass

    # ── ASYNC DATA FETCHERS ───────────────────────────────────────────────────

    async def _fetch_services_data(self) -> List[Dict[str, Any]]:
        """Collect states for system services and ndev runtimes."""
        def _get() -> List[Dict[str, Any]]:
            results = []

            # 1. Nginx
            ng_installed = bool(which_binary("nginx"))
            ng_running = False
            if ng_installed:
                if shutil.which("systemctl"):
                    res = subprocess.run(["systemctl", "is-active", "--quiet", "nginx"])
                    ng_running = (res.returncode == 0)
                else:
                    ng_running = Path("/var/run/nginx.pid").exists()

            results.append({
                "key": "nginx",
                "name": "Nginx",
                "type": "Web Server",
                "installed": ng_installed,
                "running": ng_running,
                "pid": "Active" if ng_running else "-",
                "details": "Ports: 80, 443 | Config: /etc/nginx/",
                "url": "http://127.0.0.1",
            })

            # 2. MariaDB / MySQL
            db_installed = bool(which_binary("mariadb") or which_binary("mysql") or which_binary("mariadbd") or which_binary("mysqld"))
            db_running = False
            if db_installed:
                if shutil.which("systemctl"):
                    res = subprocess.run(["systemctl", "is-active", "--quiet", "mariadb"])
                    if res.returncode != 0:
                        res = subprocess.run(["systemctl", "is-active", "--quiet", "mysql"])
                    db_running = (res.returncode == 0)

            results.append({
                "key": "mariadb",
                "name": "MariaDB / MySQL",
                "type": "Database (Core)",
                "installed": db_installed,
                "running": db_running,
                "pid": "Active" if db_running else "-",
                "details": "Port: 3306 (user: root)",
                "url": None,
            })

            # 3. phpMyAdmin
            pma_st = get_pma_status()
            pma_url = pma_st.get("url") or f"http://127.0.0.1:{pma_st.get('port', 8080)}"
            results.append({
                "key": "pma",
                "name": "phpMyAdmin",
                "type": "Admin Tool (Core)",
                "installed": pma_st.get("installed", False),
                "running": pma_st.get("running", False),
                "pid": str(pma_st.get("pid") or "-"),
                "details": f"{pma_url}" if pma_st.get("running") else "Port: 8080",
                "url": pma_url if pma_st.get("running") else None,
            })

            # 4. Dynamic Modules (~/.ndev/modules/)
            try:
                from ndev.common.modules import get_module_manager
                for mod in get_module_manager().list_modules():
                    st = mod.status()
                    inst = st.get("installed", False)
                    run = st.get("running", False)
                    pid_val = str(st.get("pid") or "-") if run else "-"
                    det = st.get("details", "")
                    web = st.get("web_ui")
                    results.append({
                        "key": f"mod:{mod.name}",
                        "name": mod.display_name,
                        "type": f"Module ({mod.category.title()})",
                        "installed": inst,
                        "running": run,
                        "pid": pid_val,
                        "details": det,
                        "url": web if run else None,
                    })
            except Exception:
                pass

            # 5. PHP-FPM Pools

            installed_phps = []
            if PHP_DIR.exists():
                for d in PHP_DIR.iterdir():
                    if d.is_dir():
                        installed_phps.append(d.name)
            installed_phps.sort()

            curr_php = CURRENT_LINK.resolve().name if (CURRENT_LINK.exists() or CURRENT_LINK.is_symlink()) else None

            for v in installed_phps:
                fpm_st = get_fpm_status(v)
                is_running = fpm_st.get("running", False)
                is_active = (v == curr_php)
                cli_tag = " [active CLI]" if is_active else ""
                sock_str = str(fpm_st.get("socket", "-"))
                results.append({
                    "key": f"php:{v}",
                    "name": f"PHP-FPM {v}{cli_tag}",
                    "type": "PHP Daemon",
                    "installed": True,
                    "running": is_running,
                    "pid": str(fpm_st.get("pid") or "-"),
                    "details": f"Socket: {sock_str}",
                    "url": None,
                })

            return results

        return await asyncio.to_thread(_get)

    async def _fetch_vhosts_data(self) -> List[Dict[str, Any]]:
        """Parse Nginx virtual hosts configurations."""
        def _get() -> List[Dict[str, Any]]:
            from ndev.linux.runtime.nginx_helper import get_vhost_search_dirs
            vhosts = []
            seen_domains = set()
            for sdir in get_vhost_search_dirs():
                for conf in sdir.glob("*.conf"):
                    try:
                        content = conf.read_text(errors="ignore")
                        # server_name
                        sn_match = re.search(r"server_name\s+([^;]+);", content)
                        domain = sn_match.group(1).split()[0] if sn_match else conf.stem
                        if domain in seen_domains:
                            continue
                        seen_domains.add(domain)

                        # root
                        root_match = re.search(r"root\s+([^;]+);", content)
                        docroot = root_match.group(1) if root_match else "-"

                        # fastcgi_pass
                        fcgi_match = re.search(r"fastcgi_pass\s+([^;]+);", content)
                        php_target = fcgi_match.group(1) if fcgi_match else "Default"

                        # ssl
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
            return vhosts

        return await asyncio.to_thread(_get)

    async def _fetch_php_data(self) -> Tuple[List[str], Optional[str]]:
        def _get() -> Tuple[List[str], Optional[str]]:
            installed = []
            if PHP_DIR.exists():
                for d in PHP_DIR.iterdir():
                    if d.is_dir():
                        installed.append(d.name)
            installed.sort()
            curr = CURRENT_LINK.resolve().name if (CURRENT_LINK.exists() or CURRENT_LINK.is_symlink()) else None
            return installed, curr
        return await asyncio.to_thread(_get)

    async def _fetch_logs_dict(self) -> Dict[str, Path]:
        def _get() -> Dict[str, Path]:
            logs_map = {}
            # Nginx logs
            for p in Path("/var/log/nginx").glob("*.log"):
                logs_map[f"nginx:{p.stem}"] = p
            # ndev logs
            if LOGS_DIR.exists():
                for p in LOGS_DIR.glob("*.log"):
                    logs_map[f"ndev:{p.stem}"] = p
            # PHP logs
            if PHP_DIR.exists():
                for v in PHP_DIR.iterdir():
                    if v.is_dir():
                        for cand in [v / "var" / "log" / "php-fpm.log", v / "php_error.log", v / "error.log"]:
                            if cand.exists():
                                logs_map[f"php:{v.name}"] = cand
            return logs_map
        return await asyncio.to_thread(_get)

    # ── DATA TABLE & DROPDOWN POPULATION ──────────────────────────────────────

    @work
    async def _refresh_all_data(self, full_rebuild: bool = False) -> None:
        """Main non-blocking data synchronization routine with selection preservation."""
        if self._is_refreshing:
            return
        self._is_refreshing = True
        try:
            services_data, vhosts_data, (installed_phps, curr_php), logs_dict = await asyncio.gather(
                self._fetch_services_data(),
                self._fetch_vhosts_data(),
                self._fetch_php_data(),
                self._fetch_logs_dict(),
            )
            self._available_logs = logs_dict

            # 1. Update Services Table (Preserving Cursor, only when changed)
            svc_snapshot = [
                (svc["key"], svc["installed"], svc["running"], str(svc["pid"]), svc["details"])
                for svc in services_data
            ]
            if full_rebuild or getattr(self, "_last_svc_snapshot", None) != svc_snapshot:
                self._last_svc_snapshot = svc_snapshot
                svc_table = self.query_one("#table-services", DataTable)
                saved_svc_row = svc_table.cursor_row
                svc_table.clear()
                for svc in services_data:
                    if not svc["installed"]:
                        status_text = Text("NOT INSTALLED", style="bold yellow")
                    elif svc["running"]:
                        status_text = Text("RUNNING", style="bold green")
                    else:
                        status_text = Text("STOPPED", style="bold red")

                    svc_table.add_row(
                        status_text,
                        svc["name"],
                        svc["type"],
                        str(svc["pid"]),
                        svc["details"],
                        key=svc["key"],
                    )
                if saved_svc_row is not None and saved_svc_row < svc_table.row_count:
                    svc_table.move_cursor(row=saved_svc_row)

            # 2. Update Virtual Hosts Table (Preserving Cursor, only when changed)
            vh_snapshot = [
                (vh["domain"], bool(vh.get("ssl")), str(vh.get("php", "-")), str(vh.get("root", "-")))
                for vh in vhosts_data
            ]
            if full_rebuild or getattr(self, "_last_vh_snapshot", None) != vh_snapshot:
                self._last_vh_snapshot = vh_snapshot
                vhost_table = self.query_one("#table-vhosts", DataTable)
                saved_vh_row = vhost_table.cursor_row
                vhost_table.clear()
                for vh in vhosts_data:
                    proto = "https" if vh.get("ssl") else "http"
                    url = f"{proto}://{vh['domain']}"
                    ssl_badge = Text("SSL Enabled", style="bold green") if vh.get("ssl") else Text("Plain HTTP", style="dim")
                    vhost_table.add_row(
                        vh["domain"],
                        url,
                        str(vh.get("php", "-")),
                        ssl_badge,
                        str(vh.get("root", "-")),
                        key=vh["domain"],
                    )
                if saved_vh_row is not None and saved_vh_row < vhost_table.row_count:
                    vhost_table.move_cursor(row=saved_vh_row)

            # 3. Update PHP Table (Preserving Cursor, reusing services_data FPM status)
            fpm_by_ver = {
                svc["key"].split(":", 1)[1]: svc
                for svc in services_data
                if svc["key"].startswith("php:")
            }
            php_snapshot = [
                (v, v == curr_php, bool(fpm_by_ver.get(v, {}).get("running")), str(fpm_by_ver.get(v, {}).get("details", "-")))
                for v in installed_phps
            ]
            if full_rebuild or getattr(self, "_last_php_snapshot", None) != php_snapshot:
                self._last_php_snapshot = php_snapshot
                php_table = self.query_one("#table-php", DataTable)
                saved_php_row = php_table.cursor_row
                php_table.clear()
                for v in installed_phps:
                    is_active = (v == curr_php)
                    cli_badge = Text("ACTIVE", style="bold green") if is_active else Text("Inactive", style="dim")
                    svc_info = fpm_by_ver.get(v)
                    is_running = bool(svc_info.get("running")) if svc_info else False
                    sock_detail = str(svc_info.get("details", "-")).replace("Socket: ", "") if svc_info else "-"
                    fpm_badge = Text("RUNNING", style="bold green") if is_running else Text("STOPPED", style="bold red")
                    php_table.add_row(
                        v,
                        cli_badge,
                        fpm_badge,
                        sock_detail,
                        str(PHP_DIR / v),
                        key=v,
                    )
                if saved_php_row is not None and saved_php_row < php_table.row_count:
                    php_table.move_cursor(row=saved_php_row)

            # 4. Update Dropdowns if full rebuild requested
            if full_rebuild:
                self._updating_selects = True
                try:
                    # PHP Version Selector
                    php_select = self.query_one("#select-php-version", Select)
                    php_options = [(f"PHP {v}" + (" (Active)" if v == curr_php else ""), v) for v in installed_phps]
                    php_select.set_options(php_options)
                    if curr_php and curr_php in installed_phps:
                        php_select.value = curr_php

                    # Log Selector
                    self._available_logs = logs_dict
                    log_select = self.query_one("#select-log-file", Select)
                    log_options = [(name, name) for name in sorted(logs_dict.keys())]
                    log_select.set_options(log_options)
                finally:
                    self._updating_selects = False

        except Exception as e:
            self.log_message(f"[bold red]Error updating dashboard: {e}[/bold red]")
        finally:
            self._is_refreshing = False

    # ── ACTION WORKERS ────────────────────────────────────────────────────────

    def action_start_all(self) -> None:
        """Start all services and FastCGI pools."""
        self.ensure_sudo("Starting all services", self._start_all_worker)

    @work(exclusive=True)
    async def _start_all_worker(self, password: Optional[str] = None) -> None:
        self.log_message("[bold blue]Starting all services...[/bold blue]")
        self.notify("Starting all web services...", severity="information")

        def _do() -> None:
            from ndev.linux.runtime.nginx_helper import run_privileged_command
            # 1. Nginx
            if shutil.which("systemctl"):
                try:
                    run_privileged_command(["systemctl", "start", "nginx"], password=password, check=False)
                except Exception as e:
                    self.log_message(f"[yellow]Nginx start notice: {e}[/yellow]")
            # 2. MariaDB
            if shutil.which("systemctl"):
                try:
                    run_privileged_command(["systemctl", "start", "mariadb"], password=password, check=False)
                except Exception as e:
                    self.log_message(f"[yellow]MariaDB start notice: {e}[/yellow]")
            # 3. phpMyAdmin
            try:
                start_pma()
            except Exception as e:
                self.log_message(f"[yellow]phpMyAdmin notice: {e}[/yellow]")

            # 4. Dynamic Modules (Mailpit, Redis, Postgres, etc.)
            try:
                from ndev.common.modules import get_module_manager
                for mod in get_module_manager().list_modules():
                    if mod.is_installed() and not mod.status().get("running"):
                        mod.start()
            except Exception as e:
                self.log_message(f"[yellow]Modules notice: {e}[/yellow]")

            # 5. PHP-FPM pools
            if PHP_DIR.exists():
                for d in PHP_DIR.iterdir():
                    if d.is_dir():
                        try:
                            start_fpm(d.name)
                        except Exception as e:
                            self.log_message(f"[yellow]PHP {d.name} pool notice: {e}[/yellow]")

        await asyncio.to_thread(_do)
        self.log_message("[bold green]✓ All services started.[/bold green]")
        self.notify("All services started.", severity="information")
        self._refresh_all_data(full_rebuild=False)

    def action_stop_all(self) -> None:
        """Stop all running services and FastCGI pools."""
        self.ensure_sudo("Stopping all services", self._stop_all_worker)

    @work(exclusive=True)
    async def _stop_all_worker(self, password: Optional[str] = None) -> None:
        self.log_message("[bold blue]Stopping all services...[/bold blue]")
        self.notify("Stopping all web services...", severity="information")

        def _do() -> None:
            from ndev.linux.runtime.nginx_helper import run_privileged_command
            if shutil.which("systemctl"):
                try:
                    run_privileged_command(["systemctl", "stop", "nginx"], password=password, check=False)
                except Exception:
                    pass
                try:
                    run_privileged_command(["systemctl", "stop", "mariadb"], password=password, check=False)
                except Exception:
                    pass
            stop_pma()
            try:
                from ndev.common.modules import get_module_manager
                for mod in get_module_manager().list_modules():
                    mod.stop()
            except Exception:
                pass
            if PHP_DIR.exists():
                for d in PHP_DIR.iterdir():
                    if d.is_dir():
                        stop_fpm(d.name)

        await asyncio.to_thread(_do)
        self.log_message("[bold green]✓ All services stopped.[/bold green]")
        self.notify("All services stopped.", severity="information")
        self._refresh_all_data(full_rebuild=False)

    def action_restart_all(self) -> None:
        """Restart all services."""
        self.ensure_sudo("Restarting all services", self._restart_all_worker)

    @work(exclusive=True)
    async def _restart_all_worker(self, password: Optional[str] = None) -> None:
        self.log_message("[bold blue]Restarting all services...[/bold blue]")
        self.notify("Restarting all web services...", severity="information")

        def _do() -> None:
            from ndev.linux.runtime.nginx_helper import run_privileged_command
            if shutil.which("systemctl"):
                try:
                    run_privileged_command(["systemctl", "restart", "nginx"], password=password, check=False)
                except Exception:
                    pass
                try:
                    run_privileged_command(["systemctl", "restart", "mariadb"], password=password, check=False)
                except Exception:
                    pass
            restart_pma()
            try:
                from ndev.common.modules import get_module_manager
                for mod in get_module_manager().list_modules():
                    mod.restart()
            except Exception:
                pass
            if PHP_DIR.exists():
                for d in PHP_DIR.iterdir():
                    if d.is_dir():
                        restart_fpm(d.name)

        await asyncio.to_thread(_do)
        self.log_message("[bold green]✓ All services restarted.[/bold green]")
        self.notify("All services restarted.", severity="information")
        self._refresh_all_data(full_rebuild=False)

    def action_reload_nginx(self) -> None:
        """Reload Nginx configuration."""
        self.ensure_sudo("Reloading Nginx", self._reload_nginx_worker)

    @work(exclusive=True)
    async def _reload_nginx_worker(self, password: Optional[str] = None) -> None:
        self.log_message("[bold blue]Reloading Nginx configuration...[/bold blue]")

        def _do_reload() -> bool:
            from ndev.linux.runtime.nginx_helper import reload_nginx
            return reload_nginx(password=password)

        ok = await asyncio.to_thread(_do_reload)
        if ok:
            self.log_message("[bold green]✓ Nginx configuration reloaded successfully.[/bold green]")
            self.notify("Nginx reloaded.", severity="information")
        else:
            self.log_message("[bold red]✗ Failed to reload Nginx.[/bold red]")
            self.notify("Nginx reload failed.", severity="error")

    @work(exclusive=True)
    async def action_check_upgrades(self) -> None:
        """Query upstream releases and display version check results in the console."""
        self.query_one(TabbedContent).active = "tab-logs"
        self.log_message("[bold cyan]═══════════════════════════════════════════════════[/bold cyan]")
        self.log_message("[bold cyan]🔍 Checking for Stack Component Updates...[/bold cyan]")
        self.log_message("[bold cyan]═══════════════════════════════════════════════════[/bold cyan]")
        self.notify("Checking component versions...", severity="information")

        try:
            infos = await asyncio.to_thread(upgrade_core.check_all)
            upgradable = []
            for info in infos:
                curr_str = info.current_version or "[dim]Not installed[/dim]"
                latest_str = info.latest_version or "[dim]Unknown[/dim]"
                if not info.installed:
                    self.log_message(f"• [yellow]{info.display_name:<28}[/yellow] [dim]Not Installed[/dim] (Latest: {latest_str})")
                elif info.update_available:
                    self.log_message(f"• [bold green]{info.display_name:<28}[/bold green] [yellow]{curr_str}[/yellow] -> [bold green]{latest_str}[/bold green] [bold yellow](UPDATE AVAILABLE)[/bold yellow]")
                    upgradable.append(info)
                else:
                    self.log_message(f"• [bold green]{info.display_name:<28}[/bold green] [dim]{curr_str}[/dim] [green]✓ Up-to-date[/green]")

            if upgradable:
                names = ", ".join([c.display_name for c in upgradable])
                self.log_message(f"\n[bold yellow]⚡ {len(upgradable)} component(s) can be upgraded: {names}[/bold yellow]")
                self.log_message("[dim]Click 'Upgrade Stack' in the sidebar or press Shift+U to install updates.[/dim]")
                self.notify(f"{len(upgradable)} updates available: {names}", severity="warning")
            else:
                self.log_message("\n[bold green]✓ All installed stack components are up-to-date![/bold green]")
                self.notify("All stack components are up-to-date.", severity="information")
        except Exception as e:
            self.log_message(f"[bold red]✗ Failed to check upgrades: {e}[/bold red]")
            self.notify(f"Check failed: {e}", severity="error")

    @work(exclusive=True)
    async def action_upgrade_stack(self) -> None:
        """Check for and upgrade all stack components needing updates."""
        self.query_one(TabbedContent).active = "tab-logs"
        self.log_message("[bold blue]═══════════════════════════════════════════════════[/bold blue]")
        self.log_message("[bold blue]🚀 Starting Stack Component Upgrade Process...[/bold blue]")
        self.log_message("[bold blue]═══════════════════════════════════════════════════[/bold blue]")
        self.notify("Scanning stack components for upgrades...", severity="information")

        try:
            infos = await asyncio.to_thread(upgrade_core.check_all)
            upgradable = [c for c in infos if c.update_available]
            if not upgradable:
                self.log_message("[bold green]✓ All installed stack components are already up-to-date![/bold green]")
                self.notify("All components are up-to-date.", severity="information")
                return

            self.log_message(f"[bold cyan]Upgrading {len(upgradable)} component(s)...[/bold cyan]")
            for c in upgradable:
                self.log_message(f"[bold blue]• Upgrading {c.display_name} ({c.current_version} -> {c.latest_version})...[/bold blue]")
                ok, msg = await asyncio.to_thread(upgrade_core.upgrade_component, c.name)
                if ok:
                    self.log_message(f"[bold green]  ✓ {msg}[/bold green]")
                    self.notify(f"{c.display_name} upgraded!", severity="information")
                else:
                    self.log_message(f"[bold red]  ✗ {msg}[/bold red]")
                    self.notify(f"{c.display_name} upgrade failed", severity="error")

            self.log_message("[bold green]═══════════════════════════════════════════════════[/bold green]")
            self.log_message("[bold green]✓ Upgrade process completed![/bold green]")
            self.log_message("[bold green]═══════════════════════════════════════════════════[/bold green]")
            self._refresh_all_data(full_rebuild=True)
        except Exception as e:
            self.log_message(f"[bold red]✗ Upgrade process failed: {e}[/bold red]")
            self.notify(f"Upgrade failed: {e}", severity="error")

    # ── BUTTON AND EVENT HANDLERS ─────────────────────────────────────────────
 
    @on(Button.Pressed)
    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "btn-start-all":
            self.action_start_all()
        elif btn_id == "btn-stop-all":
            self.action_stop_all()
        elif btn_id == "btn-restart-all":
            self.action_restart_all()
        elif btn_id == "btn-reload-nginx":
            self.action_reload_nginx()
        elif btn_id in ["btn-check-upgrades", "btn-svc-check-upgrades"]:
            self.action_check_upgrades()
        elif btn_id == "btn-upgrade-stack":
            self.action_upgrade_stack()
        elif btn_id in ["btn-sidebar-create-vhost", "btn-vhost-create"]:
            self.action_create_vhost()
        elif btn_id == "btn-vhost-switch-php":
            self.action_switch_vhost_php()
        elif btn_id == "btn-vhost-delete":
            self.action_delete_vhost()
        elif btn_id in ["btn-sidebar-install-php", "btn-php-install"]:
            self.action_install_php()
        elif btn_id == "btn-php-uninstall":
            self.action_uninstall_php()
        elif btn_id == "btn-svc-install":
            self._handle_selected_service_install()
        elif btn_id == "btn-tail-log":
            self._handle_tail_log()
        elif btn_id == "btn-clear-console":
            self.query_one("#console-log", RichLog).clear()
        elif btn_id == "btn-svc-start":
            self._handle_selected_service_action("start")
        elif btn_id == "btn-svc-stop":
            self._handle_selected_service_action("stop")
        elif btn_id == "btn-svc-restart":
            self._handle_selected_service_action("restart")
        elif btn_id == "btn-svc-open":
            self._handle_selected_service_open()
        elif btn_id == "btn-vhost-open":
            self._handle_selected_vhost_open()
        elif btn_id == "btn-php-set-active":
            self._handle_php_set_active()

    # ── VHOST, PHP & SERVICE INSTALL ACTIONS ──────────────────────────────────

    def action_create_vhost(self) -> None:
        """Open modal dialog to create a new virtual host."""
        installed = []
        if PHP_DIR.exists():
            installed = sorted([d.name for d in PHP_DIR.iterdir() if d.is_dir()])
        curr = CURRENT_LINK.resolve().name if (CURRENT_LINK.exists() or CURRENT_LINK.is_symlink()) else None

        def _on_modal_result(res: Optional[dict]) -> None:
            if res:
                pwd = res.get("password") or self._sudo_password
                if pwd:
                    self._sudo_password = pwd
                domain = res["domain"]
                root = res["root"]
                php_ver = res["php"]
                ssl = res["ssl"]
                self.ensure_sudo(
                    f"Creating virtual host '{domain}'",
                    lambda valid_pwd: self._create_vhost_worker(domain, root, php_ver, ssl, password=valid_pwd)
                )

        self.push_screen(CreateVhostModal(installed, curr, needs_sudo=self._needs_sudo()), _on_modal_result)

    @work(exclusive=True)
    async def _create_vhost_worker(self, domain: str, root: str, php_ver: str, ssl: bool, password: Optional[str] = None) -> None:
        self.query_one(TabbedContent).active = "tab-logs"
        self.log_message(f"[bold blue]Creating virtual host '{domain}' (PHP {php_ver}, SSL={ssl})...[/bold blue]")
        self.notify(f"Creating vhost {domain}...", severity="information")

        def _do() -> str:
            from ndev.linux.commands.vhost import generate_local_cert
            from ndev.linux.runtime.nginx_helper import (
                get_nginx_vhost_dirs,
                generate_vhost_config,
                ensure_nginx_sites_enabled_included,
                install_nginx_ssl_cert,
                ensure_docroot_accessible,
                ensure_selinux_httpd_permissions,
                write_privileged_file,
                symlink_privileged,
                add_to_hosts_privileged,
                reload_nginx,
            )

            vhost_dir, enabled_dir = get_nginx_vhost_dirs()
            if enabled_dir:
                ensure_nginx_sites_enabled_included(password=password)

            conf_file = vhost_dir / f"{domain}.conf"

            cert_dir = NDEV_DIR / "certs"
            cert_path, key_path = None, None
            if ssl:
                cert_path, key_path = generate_local_cert(domain, cert_dir)

            final_cert_path = cert_path
            final_key_path = key_path
            if ssl and cert_path and key_path:
                try:
                    final_cert_path, final_key_path = install_nginx_ssl_cert(
                        domain, cert_path, key_path, password=password
                    )
                except Exception as e:
                    self.log_message(f"[yellow]Notice: Could not install SSL certificate into /etc/nginx/ssl: {e}[/yellow]")

            ensure_docroot_accessible(Path(root))
            ensure_selinux_httpd_permissions(password=password)

            from ndev.linux.runtime.sockets import get_socket_path
            selected_sock = get_socket_path(php_ver)

            tpl = generate_vhost_config(
                domain=domain,
                root=root,
                selected_sock=selected_sock,
                ssl=bool(ssl),
                cert_path=final_cert_path,
                key_path=final_key_path,
            )
            write_privileged_file(conf_file, tpl, password=password)
            if enabled_dir and enabled_dir != vhost_dir:
                link = enabled_dir / f"{domain}.conf"
                symlink_privileged(conf_file, link, password=password)

            # Add /etc/hosts entry
            add_to_hosts_privileged(domain, password=password)

            # Reload Nginx
            reload_nginx(password=password)
            return str(conf_file)

        try:
            conf_path = await asyncio.to_thread(_do)
            self.log_message(f"[bold green]✓ Virtual host created successfully: {conf_path}[/bold green]")
            proto = "https" if ssl else "http"
            self.log_message(f"  • URL: [link={proto}://{domain}]{proto}://{domain}[/link]")
            self.log_message(f"  • Root: {root}")
            self.notify(f"Virtual host {domain} created!", severity="information")
            self.query_one(TabbedContent).active = "tab-vhosts"
            self._refresh_all_data(full_rebuild=True)
        except Exception as e:
            self.log_message(f"[bold red]✗ Failed to create virtual host {domain}: {e}[/bold red]")
            self.notify(f"VHost creation failed: {e}", severity="error")

    def action_delete_vhost(self) -> None:
        """Prompt to delete the currently selected virtual host."""
        vhost_table = self.query_one("#table-vhosts", DataTable)
        if vhost_table.cursor_row is None or vhost_table.row_count == 0:
            self.notify("Please select a virtual host row to delete.", severity="warning")
            return

        row_key = vhost_table.coordinate_to_cell_key((vhost_table.cursor_row, 0)).row_key
        domain = str(row_key.value)

        def _on_confirm(confirmed: bool) -> None:
            if confirmed:
                self.ensure_sudo(
                    f"Deleting virtual host '{domain}'",
                    lambda pwd: self._delete_vhost_worker(domain, password=pwd)
                )

        msg = f"Are you sure you want to delete virtual host '{domain}'?\n\nThis will remove its Nginx configuration, SSL certificates, and hosts entry."
        self.push_screen(ConfirmActionModal("Delete Virtual Host", msg, confirm_label="Delete VHost", variant="error"), _on_confirm)

    @work(exclusive=True)
    async def _delete_vhost_worker(self, domain: str, password: Optional[str] = None) -> None:
        self.log_message(f"[bold yellow]Deleting virtual host '{domain}'...[/bold yellow]")
        self.notify(f"Deleting vhost {domain}...", severity="information")

        def _do() -> None:
            from ndev.linux.runtime.nginx_helper import remove_vhost
            remove_vhost(domain, password=password)

        try:
            await asyncio.to_thread(_do)
            self.log_message(f"[bold green]✓ Virtual host '{domain}' deleted successfully.[/bold green]")
            self.notify(f"Virtual host {domain} deleted.", severity="information")
            self._refresh_all_data(full_rebuild=True)
        except Exception as e:
            self.log_message(f"[bold red]✗ Failed to delete virtual host {domain}: {e}[/bold red]")
            self.notify(f"Delete failed: {e}", severity="error")

    def action_switch_vhost_php(self) -> None:
        """Open modal dialog to switch PHP version for the selected virtual host."""
        vhost_table = self.query_one("#table-vhosts", DataTable)
        if vhost_table.cursor_row is None or vhost_table.row_count == 0:
            self.notify("Please select a virtual host row first.", severity="warning")
            return

        row_key = vhost_table.coordinate_to_cell_key((vhost_table.cursor_row, 0)).row_key
        domain = str(row_key.value)

        installed = []
        if PHP_DIR.exists():
            installed = sorted([d.name for d in PHP_DIR.iterdir() if d.is_dir()])
        if not installed:
            self.notify("No PHP versions installed. Install a PHP version first.", severity="warning")
            return

        current_php = None
        try:
            from ndev.linux.runtime.nginx_helper import get_vhost
            vh = get_vhost(domain)
            if vh:
                current_php = vh.get("php")
        except Exception:
            pass

        def _on_modal_result(res: Optional[dict]) -> None:
            if res and res.get("php"):
                target_php = res["php"]
                self.ensure_sudo(
                    f"Switching PHP for '{domain}' to {target_php}",
                    lambda pwd: self._switch_vhost_php_worker(domain, target_php, password=pwd)
                )

        self.push_screen(SwitchVhostPhpModal(domain, installed, current_php=current_php), _on_modal_result)

    @work(exclusive=True)
    async def _switch_vhost_php_worker(self, domain: str, target_php: str, password: Optional[str] = None) -> None:
        self.log_message(f"[bold blue]Switching '{domain}' to PHP {target_php}...[/bold blue]")
        self.notify(f"Switching {domain} to PHP {target_php}...", severity="information")

        def _do() -> str:
            from ndev.linux.runtime.nginx_helper import switch_vhost_php
            if not get_fpm_status(target_php).get("running"):
                start_fpm(target_php)
            return switch_vhost_php(domain, target_php, password=password)

        try:
            new_sock = await asyncio.to_thread(_do)
            self.log_message(f"[bold green]✓ Switched '{domain}' to PHP {target_php} ({new_sock}) and reloaded Nginx.[/bold green]")
            self.notify(f"{domain} switched to PHP {target_php}!", severity="information")
            self._refresh_all_data(full_rebuild=True)
        except Exception as e:
            self.log_message(f"[bold red]✗ Failed to switch PHP for {domain}: {e}[/bold red]")
            self.notify(f"Switch PHP failed: {e}", severity="error")

    def action_install_php(self) -> None:
        """Open modal dialog to install a new PHP runtime."""
        def _on_modal_result(res: Optional[dict]) -> None:
            if res:
                self._install_php_worker(res["version"])

        self.push_screen(InstallPhpModal(), _on_modal_result)

    @work(exclusive=True)
    async def _install_php_worker(self, version: str) -> None:
        self.query_one(TabbedContent).active = "tab-logs"
        self.log_message("[bold blue]═══════════════════════════════════════════════════[/bold blue]")
        self.log_message(f"[bold blue]🐘 Installing PHP {version}...[/bold blue]")
        self.notify(f"Installing PHP {version}...", severity="information")

        try:
            from ndev.linux.php.installer import install_version
            resolved = await asyncio.to_thread(install_version, version)
            self.log_message(f"[bold green]✓ PHP {resolved} installed successfully![/bold green]")
            self.notify(f"PHP {resolved} installed!", severity="information")
            self.query_one(TabbedContent).active = "tab-php"
            self._refresh_all_data(full_rebuild=True)
        except Exception as e:
            self.log_message(f"[bold red]✗ PHP installation failed: {e}[/bold red]")
            self.notify(f"Install failed: {e}", severity="error")

    def action_uninstall_php(self) -> None:
        """Prompt to uninstall the currently selected PHP runtime."""
        php_table = self.query_one("#table-php", DataTable)
        if php_table.cursor_row is None or php_table.row_count == 0:
            self.notify("Please select a PHP version row to uninstall.", severity="warning")
            return

        row_key = php_table.coordinate_to_cell_key((php_table.cursor_row, 0)).row_key
        ver = str(row_key.value)

        def _on_confirm(confirmed: bool) -> None:
            if confirmed:
                self._uninstall_php_worker(ver)

        msg = f"Are you sure you want to uninstall PHP {ver}?\n\nThis will stop its PHP-FPM pool and remove the installation directory."
        self.push_screen(ConfirmActionModal("Uninstall PHP Runtime", msg, confirm_label="Uninstall PHP", variant="error"), _on_confirm)

    @work(exclusive=True)
    async def _uninstall_php_worker(self, version: str) -> None:
        self.log_message(f"[bold yellow]Uninstalling PHP {version}...[/bold yellow]")
        self.notify(f"Uninstalling PHP {version}...", severity="information")

        def _do() -> None:
            stop_fpm(version)
            prefix = PHP_DIR / version
            if prefix.exists():
                shutil.rmtree(prefix)
            if CURRENT_LINK.exists() and CURRENT_LINK.is_symlink():
                if CURRENT_LINK.resolve() == prefix.resolve():
                    CURRENT_LINK.unlink()

        try:
            await asyncio.to_thread(_do)
            self.log_message(f"[bold green]✓ PHP {version} uninstalled successfully.[/bold green]")
            self.notify(f"PHP {version} uninstalled.", severity="information")
            self._refresh_all_data(full_rebuild=True)
        except Exception as e:
            self.log_message(f"[bold red]✗ Failed to uninstall PHP {version}: {e}[/bold red]")
            self.notify(f"Uninstall failed: {e}", severity="error")

    def _handle_selected_service_install(self) -> None:
        """Install or setup the selected service (PMA, Mailpit, Nginx, MariaDB, Redis)."""
        svc_table = self.query_one("#table-services", DataTable)
        if svc_table.cursor_row is not None and svc_table.row_count > 0:
            row_key = svc_table.coordinate_to_cell_key((svc_table.cursor_row, 0)).row_key
            self._selected_service_key = str(row_key.value)

        key = self._selected_service_key
        if not key:
            self.notify("Please select a service row from the table.", severity="warning")
            return

        if key in ["nginx", "mariadb", "redis"]:
            self.ensure_sudo(
                f"Install {key}",
                lambda pwd: self._install_service_worker(key, password=pwd)
            )
        else:
            self._install_service_worker(key)

    @work(exclusive=True)
    async def _install_service_worker(self, key: str, password: Optional[str] = None) -> None:
        self.query_one(TabbedContent).active = "tab-logs"
        self.log_message(f"[bold blue]Installing/setting up component '{key}'...[/bold blue]")
        self.notify(f"Installing {key}...", severity="information")

        def _do() -> None:
            from ndev.linux.runtime.nginx_helper import run_privileged_command
            if key == "pma":
                setup_pma()
            elif key == "mailpit":
                setup_mailpit()
            elif key == "redis":
                if shutil.which("zypper"):
                    run_privileged_command(["zypper", "--non-interactive", "install", "-y", "redis"], password=password, timeout=300)
                elif shutil.which("apt") or shutil.which("apt-get"):
                    run_privileged_command(["apt-get", "install", "-y", "redis-server"], password=password, timeout=300)
            elif key == "nginx":
                if shutil.which("zypper"):
                    run_privileged_command(["zypper", "--non-interactive", "install", "-y", "nginx"], password=password, timeout=300)
                elif shutil.which("apt") or shutil.which("apt-get"):
                    run_privileged_command(["apt-get", "install", "-y", "nginx"], password=password, timeout=300)
            elif key == "mariadb":
                if shutil.which("zypper"):
                    run_privileged_command(["zypper", "--non-interactive", "install", "-y", "mariadb", "mariadb-client"], password=password, timeout=300)
                elif shutil.which("apt") or shutil.which("apt-get"):
                    run_privileged_command(["apt-get", "install", "-y", "mariadb-server"], password=password, timeout=300)

            elif key.startswith("mod:"):
                mod_name = key.split(":", 1)[1]
                from ndev.common.modules import get_module_manager
                mod = get_module_manager().get_module(mod_name)
                if mod:
                    mod.install()
                else:
                    raise RuntimeError(f"Module '{mod_name}' not found.")


        try:
            await asyncio.to_thread(_do)
            self.log_message(f"[bold green]✓ Component '{key}' installed and configured successfully![/bold green]")
            self.notify(f"{key} installed successfully!", severity="information")
            self._refresh_all_data(full_rebuild=True)
        except Exception as e:
            self.log_message(f"[bold red]✗ Failed to install {key}: {e}[/bold red]")
            self.notify(f"Installation failed: {e}", severity="error")

    def on_select_changed(self, event: Select.Changed) -> None:
        """Handle PHP version switcher or log selector dropdown changes."""
        if self._updating_selects:
            return

        val = event.value
        if val in (Select.BLANK, getattr(Select, "NULL", None), None) or not isinstance(val, str):
            return

        if event.select.id == "select-php-version":
            target_version = val.strip()
            curr = CURRENT_LINK.resolve().name if (CURRENT_LINK.exists() or CURRENT_LINK.is_symlink()) else None
            if target_version and target_version != curr and (PHP_DIR / target_version).exists():
                self._switch_php_version(target_version)

        elif event.select.id == "select-log-file":
            self._handle_tail_log()

    def _handle_tail_log(self) -> None:
        """Read and display the tail of the selected log file."""
        self.query_one(TabbedContent).active = "tab-logs"
        log_select = self.query_one("#select-log-file", Select)
        log_name = log_select.value
        if not log_name or log_name in (Select.BLANK, getattr(Select, "NULL", None)):
            if self._available_logs:
                first_key = sorted(self._available_logs.keys())[0]
                self._updating_selects = True
                try:
                    log_select.value = first_key
                finally:
                    self._updating_selects = False
                log_name = first_key
            else:
                self.notify("No log files are currently available.", severity="warning")
                return

        log_path = self._available_logs.get(str(log_name))
        if not log_path or not log_path.exists():
            self.log_message(f"[yellow]Log file '{log_name}' not found at {log_path}[/yellow]")
            return

        self.log_message(f"[bold cyan]─── Tail: {log_name} ({log_path}) ───[/bold cyan]")
        try:
            lines = log_path.read_text(errors="ignore").splitlines()[-60:]
            if not lines:
                self.log_message("[dim](Log file is empty)[/dim]")
            else:
                for line in lines:
                    self.log_message(f"[dim]{line}[/dim]")
        except Exception as e:
            self.log_message(f"[bold red]Error reading log: {e}[/bold red]")

    # ── ROW SELECTION & PER-SERVICE ACTIONS ───────────────────────────────────

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        """Record the active row under cursor during keyboard navigation."""
        if event.data_table.id == "table-services" and event.row_key.value:
            self._selected_service_key = str(event.row_key.value)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Handle Enter key or double click on table rows."""
        table_id = event.data_table.id
        row_key = str(event.row_key.value) if event.row_key.value else ""

        if table_id == "table-services":
            self._selected_service_key = row_key
            if row_key in ["pma", "mailpit"]:
                self._handle_selected_service_open()
            else:
                self._handle_selected_service_action("restart")

        elif table_id == "table-vhosts":
            self._handle_selected_vhost_open()

        elif table_id == "table-php":
            if row_key:
                self._switch_php_version(row_key)

    def _handle_selected_service_action(self, action: str) -> None:
        """Contextually start, stop, or restart the service highlighted in the table."""
        svc_table = self.query_one("#table-services", DataTable)
        if svc_table.cursor_row is not None and svc_table.row_count > 0:
            row_key = svc_table.coordinate_to_cell_key((svc_table.cursor_row, 0)).row_key
            self._selected_service_key = str(row_key.value)

        key = self._selected_service_key
        if not key:
            self.notify("Please select a service row from the table.", severity="warning")
            return

        if key in ["nginx", "mariadb"]:
            self.ensure_sudo(
                f"{action.capitalize()} {key}",
                lambda pwd: self._service_action_worker(key, action, password=pwd)
            )
        else:
            self._service_action_worker(key, action)

    @work(exclusive=True)
    async def _service_action_worker(self, key: str, action: str, password: Optional[str] = None) -> None:
        self.log_message(f"[bold blue]Executing '{action}' on {key}...[/bold blue]")

        def _do() -> None:
            from ndev.linux.runtime.nginx_helper import run_privileged_command
            if key == "nginx":
                if shutil.which("systemctl"):
                    run_privileged_command(["systemctl", action, "nginx"], password=password)
                else:
                    run_privileged_command(["service", "nginx", action], password=password)

            elif key == "mariadb":
                svc_name = "mariadb"
                if shutil.which("systemctl"):
                    chk = subprocess.run(["systemctl", "status", "mariadb"], capture_output=True)
                    if chk.returncode == 4:
                        svc_name = "mysql"
                    run_privileged_command(["systemctl", action, svc_name], password=password)
                else:
                    run_privileged_command(["service", svc_name, action], password=password)

            elif key == "pma":
                if action == "start":
                    start_pma()
                elif action == "stop":
                    stop_pma()
                elif action == "restart":
                    restart_pma()

            elif key.startswith("mod:"):
                mod_name = key.split(":", 1)[1]
                from ndev.common.modules import get_module_manager
                mod = get_module_manager().get_module(mod_name)
                if mod:
                    if action == "start":
                        if not mod.is_installed():
                            self.log_message(f"[bold cyan]Module '{mod.display_name}' is not installed - downloading & setting up...[/bold cyan]")
                            mod.install()
                        mod.start()
                        st = mod.status()
                        if not st.get("running"):
                            raise RuntimeError(f"Failed to start {mod.display_name}. Status: {st.get('details', 'Stopped')}")
                    elif action == "stop":
                        mod.stop()
                    elif action == "restart":
                        if not mod.is_installed():
                            mod.install()
                        mod.restart()
                        st = mod.status()
                        if not st.get("running"):
                            raise RuntimeError(f"Failed to restart {mod.display_name}. Status: {st.get('details', 'Stopped')}")
                else:
                    raise RuntimeError(f"Module '{mod_name}' not found.")

            elif key in ["redis", "mailpit", "postgres"]:
                from ndev.common.modules import get_module_manager
                mod = get_module_manager().get_module(key)
                if mod:
                    if action == "start":
                        if not mod.is_installed():
                            self.log_message(f"[bold cyan]Module '{mod.display_name}' is not installed - downloading & setting up...[/bold cyan]")
                            mod.install()
                        mod.start()
                        st = mod.status()
                        if not st.get("running"):
                            raise RuntimeError(f"Failed to start {mod.display_name}. Status: {st.get('details', 'Stopped')}")
                    elif action == "stop":
                        mod.stop()
                    elif action == "restart":
                        if not mod.is_installed():
                            mod.install()
                        mod.restart()
                        st = mod.status()
                        if not st.get("running"):
                            raise RuntimeError(f"Failed to restart {mod.display_name}. Status: {st.get('details', 'Stopped')}")

            elif key.startswith("php:"):
                ver = key.split(":", 1)[1]
                if action == "start":
                    start_fpm(ver)
                elif action == "stop":
                    stop_fpm(ver)
                elif action == "restart":
                    restart_fpm(ver)

        try:
            await asyncio.to_thread(_do)
            self.log_message(f"[bold green]✓ '{action}' completed for {key}.[/bold green]")
            self.notify(f"{key} {action} completed.", severity="information")
        except Exception as e:
            self.log_message(f"[bold red]✗ Action '{action}' on {key} failed: {e}[/bold red]")
            self.notify(f"Action failed: {e}", severity="error")
        finally:
            self._refresh_all_data(full_rebuild=False)

    def _handle_selected_service_open(self) -> None:
        """Open web UI for phpMyAdmin or dynamic modules if selected."""
        svc_table = self.query_one("#table-services", DataTable)
        if svc_table.cursor_row is not None and svc_table.row_count > 0:
            row_key = svc_table.coordinate_to_cell_key((svc_table.cursor_row, 0)).row_key
            self._selected_service_key = str(row_key.value)

        key = self._selected_service_key
        if key == "pma":
            st = get_pma_status()
            url = st.get("url") or "http://127.0.0.1:8080"
            webbrowser.open(url)
            self.log_message(f"Opening phpMyAdmin at {url}")
        elif key.startswith("mod:") or key in ["mailpit", "redis", "postgres"]:
            mod_name = key.split(":", 1)[1] if key.startswith("mod:") else key
            from ndev.common.modules import get_module_manager
            mod = get_module_manager().get_module(mod_name)
            if mod:
                if mod.web_ui or (mod.handler and hasattr(mod.handler, "open_ui")):
                    mod.open_ui()
                    self.log_message(f"Opening {mod.display_name} at {mod.web_ui or 'web browser'}")
                else:
                    self.notify(f"{mod.display_name} does not provide a web interface.", severity="information")
            else:
                self.notify(f"Module {mod_name} not found.", severity="warning")
        elif key == "nginx":
            webbrowser.open("http://127.0.0.1")
            self.log_message("Opening Nginx at http://127.0.0.1")
        else:
            self.notify("Selected service does not provide a web interface.", severity="information")

    def _handle_selected_vhost_open(self) -> None:
        """Open highlighted virtual host in default web browser."""
        vhost_table = self.query_one("#table-vhosts", DataTable)
        if vhost_table.cursor_row is not None and vhost_table.row_count > 0:
            row_key = vhost_table.coordinate_to_cell_key((vhost_table.cursor_row, 0)).row_key
            domain = str(row_key.value)
            webbrowser.open(f"http://{domain}")
            self.log_message(f"Opening virtual host: http://{domain}")

    def _handle_php_set_active(self) -> None:
        """Set the highlighted PHP version as the active CLI version."""
        php_table = self.query_one("#table-php", DataTable)
        if php_table.cursor_row is not None and php_table.row_count > 0:
            row_key = php_table.coordinate_to_cell_key((php_table.cursor_row, 0)).row_key
            ver = str(row_key.value)
            self._switch_php_version(ver)

    @work(exclusive=True)
    async def _switch_php_version(self, target_version: str) -> None:
        def _use() -> None:
            target = PHP_DIR / target_version
            if not target.exists():
                raise RuntimeError(f"PHP {target_version} is not installed.")
            if CURRENT_LINK.exists() or CURRENT_LINK.is_symlink():
                CURRENT_LINK.unlink()
            CURRENT_LINK.symlink_to(target)

            local_bin = Path(os.path.expanduser("~/.local/bin"))
            local_bin.mkdir(parents=True, exist_ok=True)
            for bin_name in ["php", "php-config", "phpize", "php-fpm", "composer"]:
                src = target / "bin" / bin_name
                if not src.exists() and bin_name == "php-fpm":
                    src = target / "sbin" / bin_name
                dst = local_bin / bin_name
                if src.exists():
                    if dst.exists() or dst.is_symlink():
                        dst.unlink()
                    dst.symlink_to(src)

        self.log_message(f"[bold blue]Switching active CLI PHP to {target_version}...[/bold blue]")
        try:
            await asyncio.to_thread(_use)
            self.log_message(f"[bold green]✓ Active PHP is now {target_version}[/bold green]")
            self.notify(f"Active PHP set to {target_version}", severity="information")
            self._refresh_all_data(full_rebuild=True)
        except Exception as e:
            self.log_message(f"[bold red]✗ Failed to switch PHP: {e}[/bold red]")
            self.notify(f"PHP switch failed: {e}", severity="error")


def run_dashboard() -> None:
    """Entrypoint to launch the Textual TUI app."""
    app = NdevDashboard()
    app.run()
