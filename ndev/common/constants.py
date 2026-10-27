import os
from pathlib import Path

NDEV_DIR = Path(os.environ.get("NDEV_DIR", os.path.expanduser("~/.ndev"))).resolve()
CACHE_DIR = NDEV_DIR / "cache"
DOWNLOADS_DIR = NDEV_DIR / "downloads"
BUILDS_DIR = NDEV_DIR / "builds"
CHROOT_DIR = NDEV_DIR / "chroot"
LOGS_DIR = NDEV_DIR / "logs"
RUN_DIR = NDEV_DIR / "run"
PHP_DIR = NDEV_DIR / "php"
MODULES_DIR = NDEV_DIR / "modules"
CERTS_DIR = NDEV_DIR / "certs"
CURRENT_LINK = NDEV_DIR / "current"
CONFIG_FILE = NDEV_DIR / "config.toml"

DEFAULT_CONFIG = """# ndev Configuration

[general]
default_version = ""

[build]
configure_flags = [
    "--enable-fpm",
    "--enable-mbstring",
    "--enable-xml",
    "--with-openssl",
    "--with-zlib",
    "--enable-pdo",
    "--with-pdo-mysql",
    "--with-mysqli",
    "--with-curl",
    "--enable-bcmath",
    "--enable-calendar",
    "--enable-exif",
    "--enable-ftp",
    "--enable-intl",
    "--enable-pcntl",
    "--enable-sockets",
    "--enable-opcache",
    "--enable-soap",
    "--enable-gd",
    "--with-jpeg",
    "--with-webp",
    "--with-freetype",
    "--with-zip",
    "--with-sodium",
    "--with-bz2",
    "--with-gmp",
    "--with-readline"
]
"""
