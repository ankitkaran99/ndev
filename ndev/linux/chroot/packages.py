import shutil
import os
import subprocess
from pathlib import Path
from ndev.linux.chroot.manager import SandboxManager
from ndev.common.logger import logger
from ndev.common.utils import run_command
from ndev.common.distro import is_suse


def install_host_packages(packages: list[str], show_logs: bool = False):
    """Downloads, extracts, and moves package files to usr/local inside chroot."""
    if not packages:
        return
        
    logger.info(f"Checking development packages for sandbox: {', '.join(packages)}")
    sandbox = SandboxManager()
    sandbox.init_sandbox()
    
    local_dir = sandbox.chroot_dir / "usr" / "local"
    local_dir.mkdir(parents=True, exist_ok=True)
    for sub in ["bin", "lib", "lib64", "include", "share"]:
        (local_dir / sub).mkdir(parents=True, exist_ok=True)
        
    tmp_dir = sandbox.chroot_dir / "tmp" / "pkg_downloads"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    
    try:
        if is_suse() or shutil.which("zypper"):
            # openSUSE / SUSE rpm package extraction
            try:
                cmd = ["zypper", "--non-interactive", "--pkg-cache-dir", str(tmp_dir), "download"] + packages
                res = subprocess.run(cmd, cwd=tmp_dir, capture_output=True, text=True, timeout=120)
                if res.returncode != 0 and show_logs:
                    logger.debug(f"zypper download notice: {res.stderr or res.stdout}")
            except Exception as e:
                logger.debug(f"zypper download failed: {e}")

            rpm_files = list(tmp_dir.rglob("*.rpm"))
            # Auto-detect if any downloaded package is a metapackage requiring another -devel package
            if rpm_files and shutil.which("rpm"):
                downloaded_names = {rpm.stem.split("-")[0] for rpm in rpm_files}
                secondary_pkgs = set()
                for rpm in rpm_files:
                    try:
                        dep_res = subprocess.run(
                            ["rpm", "-qp", "--requires", str(rpm)],
                            capture_output=True,
                            text=True,
                            timeout=5
                        )
                        if dep_res.returncode == 0:
                            for line in dep_res.stdout.splitlines():
                                req = line.strip().split()[0]
                                if req.endswith("-devel") and not any(req.startswith(name) for name in downloaded_names):
                                    secondary_pkgs.add(req)
                    except Exception:
                        pass
                if secondary_pkgs:
                    try:
                        cmd2 = ["zypper", "--non-interactive", "--pkg-cache-dir", str(tmp_dir), "download"] + list(secondary_pkgs)
                        subprocess.run(cmd2, cwd=tmp_dir, capture_output=True, text=True, timeout=120)
                    except Exception as e:
                        logger.debug(f"zypper secondary download notice: {e}")
                rpm_files = list(tmp_dir.rglob("*.rpm"))

            if rpm_files and shutil.which("rpm2cpio") and shutil.which("cpio"):
                for rpm in rpm_files:
                    extract_dest = tmp_dir / rpm.stem
                    extract_dest.mkdir(parents=True, exist_ok=True)
                    try:
                        p1 = subprocess.Popen(["rpm2cpio", str(rpm)], stdout=subprocess.PIPE)
                        subprocess.run(["cpio", "-idmv"], stdin=p1.stdout, cwd=extract_dest, capture_output=True)
                        if p1.stdout:
                            p1.stdout.close()
                        p1.wait()
                    except Exception as e:
                        logger.warning(f"Failed to extract {rpm.name}: {e}")
            else:
                logger.info("Host devel packages from /usr/include and /usr/lib64 will be accessed directly via bubblewrap.")

        elif shutil.which("apt-get"):
            # Debian / Ubuntu deb package extraction
            cmd = ["apt-get", "download"] + packages
            try:
                run_command(cmd, cwd=tmp_dir, show_logs=show_logs)
            except Exception as e:
                logger.warning(f"apt-get download failed: {e}. Host packages will be used.")

            for deb in tmp_dir.glob("*.deb"):
                extract_dest = tmp_dir / deb.stem
                extract_dest.mkdir(parents=True, exist_ok=True)
                run_command(["dpkg", "-x", str(deb), str(extract_dest)], show_logs=show_logs)

        # Move extracted files from extract_dest/usr into local_dir
        for extract_dest in [p for p in tmp_dir.iterdir() if p.is_dir()]:
            usr_src = extract_dest / "usr"
            if usr_src.exists():
                for root, dirs, files in os.walk(usr_src):
                    rel_root = Path(root).relative_to(usr_src)
                    dest_root = local_dir / rel_root
                    dest_root.mkdir(parents=True, exist_ok=True)
                    
                    # Move directory symlinks
                    for d in list(dirs):
                        src_dir = Path(root) / d
                        if src_dir.is_symlink():
                            dest_dir = dest_root / d
                            if dest_dir.exists() or dest_dir.is_symlink():
                                if dest_dir.is_dir() and not dest_dir.is_symlink():
                                    shutil.rmtree(dest_dir)
                                else:
                                    dest_dir.unlink()
                            shutil.move(src_dir, dest_dir)
                            dirs.remove(d)

                    for file in files:
                        src_file = Path(root) / file
                        dest_file = dest_root / file
                        if dest_file.exists():
                            dest_file.unlink()
                        shutil.move(src_file, dest_file)
                        
        # Fix broken relative symlinks pointing to system runtime libraries
        host_paths = [
            Path("/usr/lib64"),
            Path("/lib64"),
            Path("/usr/lib/x86_64-linux-gnu"),
            Path("/lib/x86_64-linux-gnu"),
            Path("/usr/lib"),
            Path("/lib"),
        ]
        for lib_sub in ["lib", "lib64"]:
            lib_dir = local_dir / lib_sub
            if lib_dir.exists():
                for root, _dirs, files in os.walk(lib_dir):
                    for file in files:
                        file_path = Path(root) / file
                        if file_path.is_symlink():
                            target = os.readlink(file_path)
                            if not file_path.exists():
                                resolved = False
                                for hp in host_paths:
                                    host_target = hp / target
                                    if host_target.exists():
                                        logger.info(f"Fixing broken symlink {file_path.name} -> {host_target}")
                                        file_path.unlink()
                                        file_path.symlink_to(host_target)
                                        resolved = True
                                        break
                                if not resolved:
                                    logger.warning(f"Could not resolve symlink target '{target}' for {file_path}")
                        
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
