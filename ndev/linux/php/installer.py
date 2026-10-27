from ndev.linux.php.resolver import resolve_version
from ndev.linux.php.downloader import download_php_source
from ndev.linux.php.builder import build_php
from ndev.linux.php.templates import write_default_configs
from ndev.linux.chroot.packages import install_host_packages
from ndev.common.logger import logger
from ndev.common.distro import is_suse

def install_version(version_input: str, show_logs: bool = False) -> str:
    """Resolve, download, build and configure a PHP version."""
    resolved_version, filename, sha256, download_url = resolve_version(version_input)
    
    archive_path = download_php_source(filename, sha256, download_url)
    
    # Pre-install development dependencies inside sandbox
    if is_suse():
        packages = [
            "sqlite3-devel",
            "oniguruma-devel",
            "libxcrypt-devel",
            "libcurl-devel",
            "libxml2-devel",
            "libopenssl-devel",
            "libopenssl-3-devel",
            "libopenssl-1_1-devel",
            "libzip-devel",
            "libicu-devel",
            "libsodium-devel",
            "libpng16-devel",
            "libjpeg8-devel",
            "libwebp-devel",
            "libwebpdecoder3",
            "libgmpxx4",
            "freetype2-devel",
            "libbz2-devel",
            "gmp-devel",
            "readline-devel",
            "zlib-devel",
        ]
    else:
        packages = [
            "libsqlite3-dev",
            "libonig-dev",
            "libcrypt-dev",
            "libcurl4-openssl-dev",
            "libxml2-dev",
            "libssl-dev",
            "libzip-dev",
            "libicu-dev",
            "libsodium-dev",
            "libpng-dev",
            "libjpeg-dev",
            "libwebp-dev",
            "libwebpdecoder3",
            "libfreetype-dev",
            "libbz2-dev",
            "libgmp-dev",
            "libreadline-dev",
            "zlib1g-dev",
        ]

    install_host_packages(packages, show_logs=show_logs)
    
    install_prefix = build_php(resolved_version, archive_path, show_logs=show_logs)
    
    write_default_configs(install_prefix, resolved_version)
    
    logger.info(f"Successfully finished installation of PHP version {resolved_version}")
    return resolved_version
