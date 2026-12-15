import os
import tarfile
import shutil
from pathlib import Path
from ndev.common.constants import BUILDS_DIR, PHP_DIR
from ndev.common.logger import logger
from ndev.linux.chroot.manager import SandboxManager
from ndev.common.config import load_config
from ndev.common.manifest import add_installed_version

def extract_archive(archive_path: Path, extract_dir: Path) -> Path:
    """Extract a tarball to a given directory and return the extracted folder path."""
    logger.info(f"Extracting {archive_path.name} to {extract_dir}...")
    extract_dir.mkdir(parents=True, exist_ok=True)
    
    with tarfile.open(archive_path) as tar:
        root_dir_name = None
        for member in tar.getmembers():
            parts = Path(member.name).parts
            if parts and parts[0] != ".":
                root_dir_name = parts[0]
                break
                
        if not root_dir_name:
            raise ValueError("Could not find a valid root directory in the tarball.")
            
        tar.extractall(path=extract_dir)
        
    return extract_dir / root_dir_name

def apply_patches(version: str, build_dir: Path):
    """Apply patches for a specific PHP version from the patches directory."""
    major_minor = ".".join(version.split(".")[:2])
    
    pkg_root = Path(__file__).resolve().parents[2]
    repo_root = Path(__file__).resolve().parents[3]
    patches_dirs = [
        pkg_root / "patches" / version,
        pkg_root / "patches" / major_minor,
        repo_root / "patches" / version,
        repo_root / "patches" / major_minor,
    ]
    
    import subprocess
    
    applied_any = False
    seen = set()
    for patch_dir in patches_dirs:
        if patch_dir.exists() and patch_dir.is_dir():
            patch_files = sorted(patch_dir.glob("*.patch")) + sorted(patch_dir.glob("*.diff"))
            for patch_file in patch_files:
                if patch_file.name in seen:
                    continue
                seen.add(patch_file.name)
                
                logger.info(f"Applying patch {patch_file.name} for PHP {version}...")
                try:
                    subprocess.run(
                        ["patch", "-p1", "-N", "-t", "-i", str(patch_file)],
                        cwd=build_dir,
                        capture_output=True,
                        text=True,
                        check=True
                    )
                    applied_any = True
                except subprocess.CalledProcessError as e:
                    logger.error(f"Failed to apply patch {patch_file.name}: {e.stderr}")
                    raise e
                    
    if not applied_any:
        logger.debug(f"No patches found for PHP {version}.")

def load_compat_args(version: str) -> str:
    """Load compatibility compiler flags from the args directory for the given version."""
    major_minor = ".".join(version.split(".")[:2])
    
    pkg_root = Path(__file__).resolve().parents[2]
    repo_root = Path(__file__).resolve().parents[3]
    args_files = [
        pkg_root / "args" / f"{version}.txt",
        pkg_root / "args" / f"{major_minor}.txt",
        repo_root / "args" / f"{version}.txt",
        repo_root / "args" / f"{major_minor}.txt",
    ]
    
    for args_file in args_files:
        if args_file.exists() and args_file.is_file():
            try:
                content = args_file.read_text().strip()
                return " " + " ".join(content.split())
            except Exception as e:
                logger.warning(f"Failed to read args file {args_file}: {e}")
                
    return ""

def build_php(version: str, archive_path: Path, show_logs: bool = False) -> Path:
    """Extract, configure, compile and install PHP inside bubblewrap."""
    build_dir = BUILDS_DIR / f"php-{version}"
    if build_dir.exists():
        shutil.rmtree(build_dir)
        
    extracted_path = extract_archive(archive_path, BUILDS_DIR)
    if extracted_path.resolve() != build_dir.resolve():
        logger.info(f"Renaming build directory from {extracted_path.name} to {build_dir.name}")
        shutil.move(str(extracted_path), str(build_dir))
        
    # Apply version-specific patches
    apply_patches(version, build_dir)
        
    config = load_config()
    flags = config.get("build", {}).get("configure_flags", [])
    
    install_prefix = PHP_DIR / version
    if install_prefix.exists():
        logger.info(f"Removing existing installation at {install_prefix}")
        shutil.rmtree(install_prefix)
        
    configure_args = [
        "./configure",
        f"--prefix={install_prefix}",
        f"--with-config-file-path={install_prefix}/etc",
        f"--with-config-file-scan-dir={install_prefix}/etc/conf.d",
    ] + flags
    
    env = os.environ.copy()
    # Support both multiarch Debian (/usr/lib/x86_64-linux-gnu) and openSUSE (/usr/lib64, /usr/local/lib64)
    inc_dirs = "-I/usr/local/include -I/usr/include"
    lib_dirs = "-L/usr/local/lib64 -L/usr/local/lib -L/usr/lib64 -L/usr/local/lib/x86_64-linux-gnu -L/usr/lib/x86_64-linux-gnu -L/usr/lib"

    env["CURL_CFLAGS"] = inc_dirs
    env["CURL_LIBS"] = f"{lib_dirs} -lcurl"
    
    env["WEBP_CFLAGS"] = inc_dirs
    try:
        from packaging.version import parse as parse_version
        is_php_86_plus = parse_version(version) >= parse_version("8.6")
    except Exception:
        is_php_86_plus = version.startswith("8.6") or version.startswith("9.")
    if is_php_86_plus:
        env["WEBP_LIBS"] = f"{lib_dirs} -lwebp -lwebpdemux -lwebpmux"
    else:
        env["WEBP_LIBS"] = f"{lib_dirs} -lwebp"
    
    env["JPEG_CFLAGS"] = inc_dirs
    env["JPEG_LIBS"] = f"{lib_dirs} -ljpeg"
    
    env["PNG_CFLAGS"] = inc_dirs
    env["PNG_LIBS"] = f"{lib_dirs} -lpng"
    
    env["FREETYPE2_CFLAGS"] = f"-I/usr/local/include/freetype2 -I/usr/include/freetype2 {inc_dirs}"
    env["FREETYPE2_LIBS"] = f"{lib_dirs} -lfreetype"
    
    env["LIBSODIUM_CFLAGS"] = inc_dirs
    env["LIBSODIUM_LIBS"] = f"{lib_dirs} -lsodium"
    
    env["LIBZIP_CFLAGS"] = inc_dirs
    env["LIBZIP_LIBS"] = f"{lib_dirs} -lzip"
    
    env["ONIG_CFLAGS"] = inc_dirs
    env["ONIG_LIBS"] = f"{lib_dirs} -lonig"

    env["ICU_CFLAGS"] = inc_dirs
    env["ICU_LIBS"] = f"{lib_dirs} -licui18n -licuuc -licudata -licuio"

    env["OPENSSL_CFLAGS"] = inc_dirs
    env["OPENSSL_LIBS"] = f"{lib_dirs} -lssl -lcrypto"

    env["SQLITE3_CFLAGS"] = inc_dirs
    env["SQLITE3_LIBS"] = f"{lib_dirs} -lsqlite3"

    env["LIBXML_CFLAGS"] = f"-I/usr/local/include/libxml2 -I/usr/include/libxml2 {inc_dirs}"
    env["LIBXML_LIBS"] = f"{lib_dirs} -lxml2"

    try:
        from packaging.version import parse as parse_version
        is_legacy_c = parse_version(version) < parse_version("8.2")
    except Exception:
        is_legacy_c = version.startswith(("5.", "7.", "8.0", "8.1"))

    if is_legacy_c:
        legacy_cflags = " -std=gnu17 -Wno-error=incompatible-pointer-types -Wno-error=implicit-function-declaration -Wno-error=int-conversion -Wno-error=implicit-int -Wno-error=return-mismatch"
        env["CFLAGS"] = (env.get("CFLAGS", "") + legacy_cflags).strip()
        env["CXXFLAGS"] = (env.get("CXXFLAGS", "") + " -std=c++17").strip()

    compat_flags = load_compat_args(version)
    if compat_flags:
        logger.info(f"Applying compatibility flags from args file for PHP {version}...")
        env["CFLAGS"] = (env.get("CFLAGS", "") + compat_flags).strip()
        env["CXXFLAGS"] = (env.get("CXXFLAGS", "") + compat_flags).strip()

    if not show_logs:
        logger.info(f"[yellow]Compiling PHP {version}...[/yellow]")
    else:
        logger.info("Configuring PHP within sandbox...")
    sandbox = SandboxManager()
    sandbox.run(configure_args, cwd=build_dir, env=env, show_logs=show_logs)

    if is_legacy_c:
        makefile = build_dir / "Makefile"
        if makefile.exists():
            mk_text = makefile.read_text(encoding="utf-8", errors="ignore")
            if "-std=c++11" in mk_text:
                makefile.write_text(mk_text.replace("-std=c++11", "-std=c++17"), encoding="utf-8")
    
    cores = os.cpu_count() or 2
    if show_logs:
        logger.info(f"Compiling PHP using {cores} parallel jobs...")
    try:
        sandbox.run(["make", f"-j{cores}"], cwd=build_dir, env=env, show_logs=show_logs)
    except Exception:
        logger.warning("Parallel compilation failed (likely due to a libtool race condition). Retrying sequentially...")
        sandbox.run(["make"], cwd=build_dir, env=env, show_logs=show_logs)
    
    if not show_logs:
        logger.info(f"[green]Compiled PHP {version}[/green]")
        logger.info(f"[yellow]Installing PHP {version}...[/yellow]")
    else:
        logger.info("Installing PHP...")
    sandbox.run(["make", "install"], cwd=build_dir, env=env, show_logs=show_logs)
    
    if not show_logs:
        logger.info(f"[green]Installed PHP {version}[/green]")
        
    add_installed_version(version, str(install_prefix), configure_args)
    
    logger.info(f"PHP {version} compiled and installed successfully at {install_prefix}!")
    return install_prefix
