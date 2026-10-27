import os
from ndev.common.constants import CHROOT_DIR, NDEV_DIR
from ndev.common.utils import run_command

class SandboxManager:
    def __init__(self):
        self.chroot_dir = CHROOT_DIR
        self.ndev_dir = NDEV_DIR

    def init_sandbox(self):
        """Prepare local directories in ~/.ndev/chroot for mounting."""
        for sub_dir in ["bin", "sbin", "lib", "lib64", "usr", "etc", "proc", "dev", "sys", "tmp", "builds", "home"]:
            (self.chroot_dir / sub_dir).mkdir(parents=True, exist_ok=True)
        # Ensure usr/local hierarchy exists
        local_dir = self.chroot_dir / "usr" / "local"
        local_dir.mkdir(parents=True, exist_ok=True)
        for sub in ["bin", "lib", "lib64", "include", "share"]:
            (local_dir / sub).mkdir(parents=True, exist_ok=True)

    def get_bwrap_command(self, cmd_args, cwd=None):
        """Build bubblewrap command that mounts the host system read-only."""
        self.init_sandbox()
        
        bwrap_cmd = [
            "bwrap",
            "--bind", str(self.chroot_dir), "/",
            "--ro-bind-try", "/usr", "/usr",
            "--bind", str(self.chroot_dir / "usr" / "local"), "/usr/local",
            "--ro-bind-try", "/lib", "/lib",
            "--ro-bind-try", "/lib64", "/lib64",
            "--ro-bind-try", "/bin", "/bin",
            "--ro-bind-try", "/sbin", "/sbin",
            "--ro-bind-try", "/etc", "/etc",
            "--proc", "/proc",
            "--dev", "/dev",
            "--tmpfs", "/tmp",
            "--bind", str(self.ndev_dir), str(self.ndev_dir),
        ]
        
        home_dir = os.path.expanduser("~")
        bwrap_cmd.extend(["--bind", home_dir, home_dir])
        
        if cwd:
            bwrap_cmd.extend(["--chdir", str(cwd)])
            
        bwrap_cmd.append("--")
        bwrap_cmd.extend(cmd_args)
        
        return bwrap_cmd

    def run(self, cmd_args, cwd=None, env=None, check=True, show_logs=True):
        """Run command inside the bubblewrap sandbox."""
        if env is None:
            env = os.environ.copy()
            
        pkg_paths = [
            "/usr/local/lib64/pkgconfig",
            "/usr/local/lib/pkgconfig",
            "/usr/local/lib/x86_64-linux-gnu/pkgconfig",
            "/usr/lib64/pkgconfig",
            "/usr/lib/x86_64-linux-gnu/pkgconfig",
            "/usr/lib/pkgconfig",
            "/usr/share/pkgconfig",
        ]
        existing_pkg = [env.get("PKG_CONFIG_PATH")] if env.get("PKG_CONFIG_PATH") else []
        env["PKG_CONFIG_PATH"] = ":".join(pkg_paths + existing_pkg)

        lib_paths = [
            "/usr/local/lib64",
            "/usr/local/lib",
            "/usr/local/lib/x86_64-linux-gnu",
            "/usr/lib64",
            "/usr/lib/x86_64-linux-gnu",
            "/usr/lib",
        ]
        existing_ld = [env.get("LD_LIBRARY_PATH")] if env.get("LD_LIBRARY_PATH") else []
        env["LD_LIBRARY_PATH"] = ":".join(lib_paths + existing_ld)

        existing_lib = [env.get("LIBRARY_PATH")] if env.get("LIBRARY_PATH") else []
        env["LIBRARY_PATH"] = ":".join(lib_paths + existing_lib)

        include_paths = [
            "/usr/local/include",
            "/usr/include",
        ]
        existing_cpath = [env.get("CPATH")] if env.get("CPATH") else []
        env["CPATH"] = ":".join(include_paths + existing_cpath)

        env["PATH"] = "/usr/local/bin:" + env.get("PATH", "")
        
        bwrap_cmd = self.get_bwrap_command(cmd_args, cwd=cwd)
        return run_command(bwrap_cmd, env=env, check=check, show_logs=show_logs)
