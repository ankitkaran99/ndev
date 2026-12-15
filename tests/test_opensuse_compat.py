"""
Tests for openSUSE Tumbleweed, openSUSE Leap, and cross-distro Linux compatibility.
Includes tests for distro detection, caching, Nginx vhost management, service dispatching,
log resolution, and process permission handling.
"""
import os
import subprocess
import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path
import tempfile
import shutil

from ndev.common import distro, utils
from ndev.linux.runtime import nginx_helper
from ndev.linux.runtime import services
from ndev.linux.runtime import process
from ndev.linux.runtime import sockets
from ndev.linux.runtime import upgrade
from ndev.linux.commands import logs
from ndev.linux.commands import ctl


class TestDistroDetection(unittest.TestCase):
    def setUp(self):
        distro.clear_distro_cache()

    def tearDown(self):
        distro.clear_distro_cache()

    def test_current_system_detection(self):
        info = distro.get_distro_info()
        self.assertIn("family", info)
        self.assertIn("pkg_manager", info)
        self.assertTrue(distro.is_suse())
        self.assertTrue(distro.is_opensuse())
        summary = distro.get_distro_summary()
        self.assertIn("openSUSE", summary)
        self.assertIn("zypper", summary)

    def test_distro_cache_and_clear(self):
        info1 = distro.get_distro_info()
        info2 = distro.get_distro_info()
        self.assertIs(info1, info2)
        distro.clear_distro_cache()
        info3 = distro.get_distro_info()
        self.assertIsNot(info1, info3)
        self.assertEqual(info1["id"], info3["id"])

    def test_mock_opensuse_leap(self):
        leap_os_release = """
NAME="openSUSE Leap"
VERSION="15.6"
ID="opensuse-leap"
ID_LIKE="suse opensuse"
VERSION_ID="15.6"
PRETTY_NAME="openSUSE Leap 15.6"
ANSI_COLOR="0;32"
"""
        with tempfile.NamedTemporaryFile("w+", delete=False) as f:
            f.write(leap_os_release)
            f.flush()
            tmp_path = Path(f.name)

        try:
            with patch("ndev.common.distro.Path") as mock_path:
                def fake_path(p):
                    if str(p) in ["/etc/os-release", "/usr/lib/os-release"]:
                        return tmp_path
                    return Path(p)

                mock_path.side_effect = fake_path
                with patch("shutil.which", return_value="/usr/bin/zypper"):
                    info = distro.get_distro_info()
                    self.assertEqual(info["id"], "opensuse-leap")
                    self.assertEqual(info["family"], "suse")
                    self.assertEqual(info["pkg_manager"], "zypper")
                    self.assertTrue(distro.is_suse())
                    self.assertTrue(distro.is_opensuse())
                    self.assertTrue(distro.is_leap())
                    self.assertFalse(distro.is_tumbleweed())
                    self.assertFalse(distro.is_debian())
        finally:
            tmp_path.unlink(missing_ok=True)

    def test_mock_ubuntu(self):
        ubuntu_os_release = """
NAME="Ubuntu"
VERSION="24.04 LTS (Noble Numbat)"
ID=ubuntu
ID_LIKE=debian
PRETTY_NAME="Ubuntu 24.04 LTS"
VERSION_ID="24.04"
"""
        with tempfile.NamedTemporaryFile("w+", delete=False) as f:
            f.write(ubuntu_os_release)
            f.flush()
            tmp_path = Path(f.name)

        try:
            with patch("ndev.common.distro.Path") as mock_path:
                def fake_path(p):
                    if str(p) in ["/etc/os-release", "/usr/lib/os-release"]:
                        return tmp_path
                    return Path(p)

                mock_path.side_effect = fake_path
                with patch("shutil.which", side_effect=lambda x: "/usr/bin/apt-get" if "apt" in x else None):
                    info = distro.get_distro_info()
                    self.assertEqual(info["id"], "ubuntu")
                    self.assertEqual(info["family"], "debian")
                    self.assertEqual(info["pkg_manager"], "apt")
                    self.assertTrue(distro.is_debian())
                    self.assertFalse(distro.is_suse())
                    self.assertFalse(distro.is_opensuse())
        finally:
            tmp_path.unlink(missing_ok=True)


class TestNginxHelper(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp(prefix="ndev_nginx_test_"))

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_vhosts_d_detection_opensuse(self):
        vhosts_d = self.test_dir / "vhosts.d"
        vhosts_d.mkdir()

        with patch("ndev.linux.runtime.nginx_helper.Path") as mock_path:
            def fake_path(p):
                if str(p) == "/etc/nginx/vhosts.d":
                    return vhosts_d
                return Path(p)

            mock_path.side_effect = fake_path
            conf_dir, symlink_dir = nginx_helper.get_nginx_vhost_dirs()
            self.assertEqual(conf_dir, vhosts_d)
            self.assertIsNone(symlink_dir)

    def test_sites_available_detection_debian(self):
        sites_available = self.test_dir / "sites-available"
        sites_enabled = self.test_dir / "sites-enabled"
        sites_available.mkdir()
        sites_enabled.mkdir()

        with patch("ndev.linux.runtime.nginx_helper.Path") as mock_path:
            def fake_path(p):
                if str(p) == "/etc/nginx/vhosts.d":
                    return Path("/nonexistent/vhosts.d")
                if str(p) == "/etc/nginx/sites-available":
                    return sites_available
                if str(p) == "/etc/nginx/sites-enabled":
                    return sites_enabled
                return Path(p)

            mock_path.side_effect = fake_path
            conf_dir, symlink_dir = nginx_helper.get_nginx_vhost_dirs()
            self.assertEqual(conf_dir, sites_available)
            self.assertEqual(symlink_dir, sites_enabled)

    def test_sites_available_detection_when_only_one_exists(self):
        sites_available = self.test_dir / "sites-available"
        sites_available.mkdir()
        nonexistent_enabled = self.test_dir / "sites-enabled"

        with patch("ndev.linux.runtime.nginx_helper.Path") as mock_path:
            def fake_path(p):
                if str(p) == "/etc/nginx/vhosts.d":
                    return Path("/nonexistent/vhosts.d")
                if str(p) == "/etc/nginx/sites-available":
                    return sites_available
                if str(p) == "/etc/nginx/sites-enabled":
                    return nonexistent_enabled
                return Path(p)

            mock_path.side_effect = fake_path
            with patch("ndev.linux.runtime.nginx_helper.is_debian", return_value=False):
                conf_dir, symlink_dir = nginx_helper.get_nginx_vhost_dirs()
                self.assertEqual(conf_dir, sites_available)
                self.assertEqual(symlink_dir, nonexistent_enabled)

    def test_sites_available_detection_debian_distro(self):
        with patch("ndev.linux.runtime.nginx_helper.is_debian", return_value=True):
            conf_dir, symlink_dir = nginx_helper.get_nginx_vhost_dirs()
            self.assertEqual(conf_dir, Path("/etc/nginx/sites-available"))
            self.assertEqual(symlink_dir, Path("/etc/nginx/sites-enabled"))

    def test_ensure_nginx_sites_enabled_included_bridge(self):
        fake_nginx_conf = self.test_dir / "nginx.conf"
        fake_nginx_conf.write_text("events {}\nhttp { include conf.d/*.conf; }\n")
        fake_bridge = self.test_dir / "ndev_sites_enabled.conf"

        with patch("ndev.linux.runtime.nginx_helper.Path") as mock_path:
            def fake_path(p):
                if str(p) == "/etc/nginx/nginx.conf":
                    return fake_nginx_conf
                if str(p) == "/etc/nginx/conf.d/ndev_sites_enabled.conf":
                    return fake_bridge
                return Path(p)

            mock_path.side_effect = fake_path
            with patch("os.geteuid", return_value=0):
                nginx_helper.ensure_nginx_sites_enabled_included()
                self.assertTrue(fake_bridge.exists())
                self.assertIn("include /etc/nginx/sites-enabled/*;", fake_bridge.read_text())

    def test_generate_vhost_config_ipv6_toggle(self):
        sock = "/path/to/php.sock"
        with patch("ndev.linux.runtime.nginx_helper.is_ipv6_supported", return_value=True):
            cfg_ipv6 = nginx_helper.generate_vhost_config("domain.test", "/var/www", sock)
            self.assertIn("listen [::]:80;", cfg_ipv6)

        with patch("ndev.linux.runtime.nginx_helper.is_ipv6_supported", return_value=False):
            cfg_no_ipv6 = nginx_helper.generate_vhost_config("domain.test", "/var/www", sock)
            self.assertNotIn("listen [::]:80;", cfg_no_ipv6)
            self.assertIn("listen 80;", cfg_no_ipv6)

    def test_write_and_symlink_privileged(self):
        conf_target = self.test_dir / "sites-available" / "sample.conf"
        link_target = self.test_dir / "sites-enabled" / "sample.conf"

        with patch("os.geteuid", return_value=0):
            nginx_helper.write_privileged_file(conf_target, "server { listen 80; }")
            self.assertTrue(conf_target.exists())
            self.assertEqual(conf_target.read_text(), "server { listen 80; }")

            nginx_helper.symlink_privileged(conf_target, link_target)
            self.assertTrue(link_target.is_symlink())
            self.assertEqual(link_target.resolve(), conf_target.resolve())

            nginx_helper.unlink_privileged(link_target)
            self.assertFalse(link_target.exists())
            self.assertFalse(link_target.is_symlink())

    def test_validate_sudo_password(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = unittest.mock.MagicMock(returncode=0)
            self.assertTrue(nginx_helper.validate_sudo_password("valid_pwd"))

            mock_run.return_value = unittest.mock.MagicMock(returncode=1)
            self.assertFalse(nginx_helper.validate_sudo_password("invalid_pwd"))

            self.assertFalse(nginx_helper.validate_sudo_password(""))

    def test_check_sudo_needs_password(self):
        with patch("os.geteuid", return_value=0):
            self.assertFalse(nginx_helper.check_sudo_needs_password())

        with patch("os.geteuid", return_value=1000):
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = unittest.mock.MagicMock(returncode=0)
                self.assertFalse(nginx_helper.check_sudo_needs_password())

                mock_run.return_value = unittest.mock.MagicMock(returncode=1)
                self.assertTrue(nginx_helper.check_sudo_needs_password())

    def test_install_nginx_ssl_cert(self):
        src_cert = self.test_dir / "src.crt"
        src_key = self.test_dir / "src.key"
        src_cert.write_text("CERT_CONTENT")
        src_key.write_text("KEY_CONTENT")

        fake_ssl_dir = self.test_dir / "nginx_ssl"
        with patch("ndev.linux.runtime.nginx_helper.Path") as mock_path:
            def fake_p(p):
                if str(p) == "/etc/nginx/ssl":
                    return fake_ssl_dir
                return Path(p)
            mock_path.side_effect = fake_p

            with patch("os.geteuid", return_value=0):
                dest_cert, dest_key = nginx_helper.install_nginx_ssl_cert("sample.local", src_cert, src_key)
                self.assertTrue(dest_cert.exists())
                self.assertTrue(dest_key.exists())
                self.assertEqual(dest_cert.read_text(), "CERT_CONTENT")
                self.assertEqual(dest_key.read_text(), "KEY_CONTENT")

    def test_fastcgi_snippet_opensuse(self):
        with patch.object(Path, "exists", autospec=True) as mock_exists:
            def side_effect_exists(p):
                if str(p) == "/etc/nginx/snippets/fastcgi-php.conf":
                    return False
                if str(p) == "/etc/nginx/fastcgi.conf":
                    return True
                return False

            mock_exists.side_effect = side_effect_exists
            snippet = nginx_helper.get_fastcgi_snippet("/path/to/php.sock")
            self.assertIn("fastcgi_pass unix:/path/to/php.sock;", snippet)
            self.assertIn("include fastcgi.conf;", snippet)

    def test_generate_vhost_config_ssl(self):
        sock = "/home/user/.ndev/run/php83.sock"
        cfg = nginx_helper.generate_vhost_config(
            domain="app.test",
            root="/srv/www/app",
            selected_sock=sock,
            ssl=True,
            cert_path="/path/to/cert.crt",
            key_path="/path/to/key.key"
        )
        self.assertIn("server_name app.test;", cfg)
        self.assertIn("root /srv/www/app;", cfg)
        self.assertIn("ssl_certificate /path/to/cert.crt;", cfg)
        self.assertIn("ssl_certificate_key /path/to/key.key;", cfg)
        self.assertIn("fastcgi_pass unix:/home/user/.ndev/run/php83.sock;", cfg)

    def test_list_and_remove_vhost(self):
        conf_dir = self.test_dir / "vhosts.d"
        conf_dir.mkdir()
        conf_file = conf_dir / "myapp.test.conf"
        conf_content = """server {
    listen 80;
    server_name myapp.test;
    root /srv/www/myapp;
    fastcgi_pass unix:/home/user/.ndev/run/php84.sock;
}"""
        conf_file.write_text(conf_content)
        bridge_file = conf_dir / "ndev_sites_enabled.conf"
        bridge_file.write_text("# Managed by ndev\ninclude /etc/nginx/sites-enabled/*;\n")

        with patch("ndev.linux.runtime.nginx_helper.get_vhost_search_dirs", return_value=[conf_dir]):
            vhosts = nginx_helper.list_vhosts()
            self.assertEqual(len(vhosts), 1)
            self.assertEqual(vhosts[0]["domain"], "myapp.test")
            self.assertEqual(vhosts[0]["root"], "/srv/www/myapp")
            self.assertFalse(vhosts[0]["ssl"])

            # Remove vhost
            with patch("subprocess.run"):
                removed = nginx_helper.remove_vhost("myapp.test")
                self.assertTrue(removed)
                self.assertFalse(conf_file.exists())

    def test_switch_vhost_php(self):
        conf_dir = self.test_dir / "vhosts.d"
        conf_dir.mkdir()
        conf_file = conf_dir / "myapp.test.conf"
        conf_content = """server {
    listen 80;
    server_name myapp.test;
    root /srv/www/myapp;
    fastcgi_pass unix:/home/user/.ndev/run/php84.sock;
}"""
        conf_file.write_text(conf_content)

        with patch("ndev.linux.runtime.nginx_helper.get_vhost_search_dirs", return_value=[conf_dir]), \
             patch("ndev.common.utils.resolve_installed_version", return_value="8.5.13"), \
             patch("ndev.linux.runtime.nginx_helper.reload_nginx", return_value=True) as mock_reload:
            new_target = nginx_helper.switch_vhost_php("myapp.test", "8.5")
            self.assertIn("php-8.5.13.sock", new_target)
            updated = conf_file.read_text()
            self.assertIn("fastcgi_pass unix:", updated)
            self.assertIn("php-8.5.13.sock;", updated)
            mock_reload.assert_called_once()

    def test_run_privileged_command(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = subprocess.CompletedProcess(args=["systemctl", "status"], returncode=0)
            with patch("os.geteuid", return_value=1000):
                with patch("ndev.linux.runtime.nginx_helper.validate_sudo_password") as mock_val:
                    nginx_helper.run_privileged_command(["systemctl", "status", "nginx"], password="secret")
                    mock_val.assert_called_once_with("secret")
                    mock_run.assert_called_once()
                    self.assertEqual(mock_run.call_args[0][0], ["sudo", "-n", "systemctl", "status", "nginx"])

    def test_is_selinux_enforcing_and_permissive(self):
        with patch.object(Path, "exists", return_value=True):
            with patch.object(Path, "read_text", return_value="1\n"):
                self.assertTrue(nginx_helper.is_selinux_enforcing())

        with patch("ndev.linux.runtime.nginx_helper.is_selinux_enforcing", return_value=True):
            with patch("shutil.which", return_value="/usr/bin/seinfo"):
                with patch("subprocess.run") as mock_run:
                    mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="Permissive Types: 2\n   httpd_t\n   xrdp_t\n")
                    self.assertTrue(nginx_helper.is_selinux_httpd_permissive())

                    mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="Permissive Types: 1\n   xrdp_t\n")
                    self.assertFalse(nginx_helper.is_selinux_httpd_permissive())

    def test_ensure_selinux_httpd_permissions(self):
        with patch("ndev.linux.runtime.nginx_helper.is_selinux_enforcing", return_value=True):
            with patch("ndev.linux.runtime.nginx_helper.is_selinux_httpd_permissive", side_effect=[False, True]):
                with patch("ndev.linux.runtime.nginx_helper.run_privileged_command") as mock_priv:
                    res = nginx_helper.ensure_selinux_httpd_permissions(password="pwd")
                    self.assertTrue(res)
                    mock_priv.assert_called()

    def test_ensure_docroot_accessible_ancestors(self):
        home_dir = self.test_dir / "userhome"
        sub_dir = home_dir / "opt" / "Sites" / "app" / "public"
        sub_dir.mkdir(parents=True)
        # Remove other execute
        os.chmod(home_dir, 0o700)
        os.chmod(home_dir / "opt", 0o700)

        with patch("pathlib.Path.home", return_value=home_dir):
            with patch.dict(os.environ, {}, clear=True):
                nginx_helper.ensure_docroot_accessible(sub_dir)
                self.assertTrue(bool(home_dir.stat().st_mode & 0o001))
                self.assertTrue(bool((home_dir / "opt").stat().st_mode & 0o001))


class TestSocketsAndProcess(unittest.TestCase):
    def test_get_major_minor_safe(self):
        self.assertEqual(sockets.get_major_minor("8.4.1"), "84")
        self.assertEqual(sockets.get_major_minor("8.3"), "83")
        self.assertEqual(sockets.get_major_minor("8"), "8")
        self.assertEqual(sockets.get_major_minor("nginx"), "nginx")

    def test_versioned_socket_and_pid_paths(self):
        self.assertNotEqual(sockets.get_pid_path("8.4.27"), sockets.get_pid_path("8.4.28"))
        self.assertNotEqual(sockets.get_socket_path("8.4.27"), sockets.get_socket_path("8.4.28"))
        self.assertEqual(sockets.get_pid_path("8.4.27").name, "php-fpm-8.4.27.pid")
        self.assertEqual(sockets.get_socket_path("8.4.27").name, "php-8.4.27.sock")
        self.assertEqual(sockets.get_legacy_socket_path("8.4.27").name, "php84.sock")
        self.assertEqual(sockets.get_legacy_socket_path("8.4.28").name, "php84.sock")

    def test_is_pid_running_permission_error(self):
        with patch("os.kill") as mock_kill:
            mock_kill.side_effect = PermissionError("Operation not permitted")
            self.assertTrue(process.is_pid_running(1234))

            mock_kill.side_effect = ProcessLookupError("No such process")
            self.assertFalse(process.is_pid_running(5678))

    def test_which_binary_finds_sbin(self):
        with patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            with patch("shutil.which") as mock_which:
                def fake_which(cmd, path=None):
                    if path and "/usr/sbin" in path and cmd == "nginx":
                        return "/usr/sbin/nginx"
                    return None
                mock_which.side_effect = fake_which
                found = utils.which_binary("nginx")
                self.assertEqual(found, "/usr/sbin/nginx")


class TestServiceManager(unittest.TestCase):
    def test_resolve_service_name(self):
        self.assertIn(services.resolve_system_service_name("mariadb"), ["mariadb", "mysql"])
        self.assertIn(services.resolve_system_service_name("mysql"), ["mariadb", "mysql"])
        self.assertIn(services.resolve_system_service_name("redis"), ["redis", "redis-server"])

    def test_is_system_service(self):
        self.assertTrue(services.is_system_service("nginx"))
        self.assertTrue(services.is_system_service("mariadb"))
        self.assertTrue(services.is_system_service("mysql"))
        self.assertFalse(services.is_system_service("pma"))
        self.assertFalse(services.is_system_service("8.4"))

    def test_system_service_status(self):
        with patch("shutil.which", return_value="/usr/bin/systemctl"):
            with patch("subprocess.run") as mock_run:
                # Mock systemctl is-active
                mock_run.side_effect = [
                    MagicMock(returncode=0, stdout="nginx.service"),
                    MagicMock(returncode=0)
                ]
                st = services.system_service_status("nginx")
                self.assertTrue(st["installed"])
                self.assertTrue(st["running"])
                self.assertEqual(st["status"], "RUNNING")


class TestLogResolution(unittest.TestCase):
    def test_resolve_log_path(self):
        pma_path = logs.resolve_log_path("pma")
        self.assertIsNotNone(pma_path)
        self.assertIn("phpmyadmin", str(pma_path))

        fpm_path = logs.resolve_log_path("8.4")
        self.assertIsNotNone(fpm_path)
        self.assertIn("php-fpm-84", str(fpm_path))

        single_digit_path = logs.resolve_log_path("8")
        self.assertIsNotNone(single_digit_path)
        self.assertIn("php-fpm-8", str(single_digit_path))


class TestZypperUpgradeChecking(unittest.TestCase):
    def test_zypper_list_updates_parsing(self):
        mock_output = """
Loading repository data...
Reading installed packages...

S | Repository              | Name                  | Current Version       | Available Version     | Arch
--+-------------------------+-----------------------+-----------------------+-----------------------+-------
v | openSUSE-Tumbleweed-Oss | nginx                 | 1.25.4-1.1            | 1.26.0-1.1            | x86_64
i | openSUSE-Tumbleweed-Oss | mariadb               | 11.2.3-1.1            | 11.4.1-1.1            | x86_64
"""
        with patch("shutil.which", return_value="/usr/bin/zypper"):
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = MagicMock(returncode=0, stdout=mock_output)
                avail, ver = upgrade._check_pkg_update("nginx")
                self.assertTrue(avail)
                self.assertEqual(ver, "1.26.0-1.1")

                avail_db, ver_db = upgrade._check_pkg_update("mariadb")
                self.assertTrue(avail_db)
                self.assertEqual(ver_db, "11.4.1-1.1")

                avail_none, _ = upgrade._check_pkg_update("nonexistent")
                self.assertFalse(avail_none)


class TestPhpDevelPackagesAndBuilder(unittest.TestCase):
    def test_suse_devel_packages_include_openssl3(self):
        with patch("ndev.linux.php.installer.is_suse", return_value=True):
            with patch("ndev.linux.php.installer.resolve_version", return_value=("8.4.27", "f", "s", "u")):
                with patch("ndev.linux.php.installer.download_php_source", return_value=Path("/tmp/fake.tar.xz")):
                    with patch("ndev.linux.php.installer.install_host_packages") as mock_install_pkgs:
                        with patch("ndev.linux.php.installer.build_php", return_value=Path("/tmp/prefix")):
                            from ndev.linux.php.installer import install_version
                            install_version("8.4")
                            mock_install_pkgs.assert_called_once()
                            pkgs = mock_install_pkgs.call_args[0][0]
                            self.assertIn("libopenssl-3-devel", pkgs)
                            self.assertIn("libopenssl-1_1-devel", pkgs)
                            self.assertIn("libwebpdecoder3", pkgs)
                            self.assertIn("libgmpxx4", pkgs)

    def test_build_php_webp_libs_for_86_plus(self):
        from ndev.linux.php.builder import build_php
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            builds_dir = tmp_path / "builds"
            php_dir = tmp_path / "php"
            builds_dir.mkdir()
            php_dir.mkdir()
            extracted_86 = builds_dir / "php-8.6.0"
            extracted_85 = builds_dir / "php-8.5.13"

            with patch("ndev.linux.php.builder.BUILDS_DIR", builds_dir), \
                 patch("ndev.linux.php.builder.PHP_DIR", php_dir), \
                 patch("ndev.linux.php.builder.apply_patches"), \
                 patch("ndev.linux.php.builder.load_config", return_value={"build": {"configure_flags": []}}), \
                 patch("ndev.linux.php.builder.SandboxManager") as mock_sb:
                mock_instance = mock_sb.return_value
                with patch("ndev.linux.php.builder.extract_archive", return_value=extracted_86):
                    build_php("8.6.0", tmp_path / "php-8.6.0.tar.xz")
                    cfg_env = mock_instance.run.call_args_list[0][1]["env"]
                    self.assertIn("-lwebpdemux", cfg_env["WEBP_LIBS"])
                    self.assertIn("-lwebpmux", cfg_env["WEBP_LIBS"])

                mock_instance.reset_mock()
                with patch("ndev.linux.php.builder.extract_archive", return_value=extracted_85):
                    build_php("8.5.13", tmp_path / "php-8.5.13.tar.xz")
                    cfg_env = mock_instance.run.call_args_list[0][1]["env"]
                    self.assertNotIn("-lwebpdemux", cfg_env["WEBP_LIBS"])
                    self.assertIn("-lwebp", cfg_env["WEBP_LIBS"])

    def test_resolve_installed_version_prefix(self):
        from ndev.common.utils import resolve_installed_version
        with patch("ndev.common.constants.PHP_DIR") as mock_php_dir:
            p1 = MagicMock()
            p1.is_dir.return_value = True
            p1.name = "8.4.27"

            p2 = MagicMock()
            p2.is_dir.return_value = True
            p2.name = "8.3.15"

            mock_php_dir.exists.return_value = True
            mock_php_dir.iterdir.return_value = [p1, p2]
            mock_php_dir.__truediv__.side_effect = lambda v: MagicMock(exists=lambda: v in ["8.4.27", "8.3.15"], is_dir=lambda: True)

            self.assertEqual(resolve_installed_version("8.4"), "8.4.27")
            self.assertEqual(resolve_installed_version("8.3"), "8.3.15")
            self.assertEqual(resolve_installed_version("8.4.27"), "8.4.27")
            self.assertEqual(resolve_installed_version("7.4"), "7.4")


class TestTuiSelectEventHandling(unittest.TestCase):
    def test_on_select_changed_handles_null_and_blank(self):
        from ndev.linux.tui import NdevDashboard
        from textual.widgets import Select

        app = NdevDashboard()
        app._switch_php_version = MagicMock()

        # Mock Select.Changed with Select.NULL
        mock_event_null = MagicMock()
        mock_event_null.select.id = "select-php-version"
        mock_event_null.value = getattr(Select, "NULL", None)

        app.on_select_changed(mock_event_null)
        app._switch_php_version.assert_not_called()

        # Mock Select.Changed with Select.BLANK
        mock_event_blank = MagicMock()
        mock_event_blank.select.id = "select-php-version"
        mock_event_blank.value = Select.BLANK

        app.on_select_changed(mock_event_blank)
        app._switch_php_version.assert_not_called()

        # Mock Select.Changed with valid version
        mock_event_valid = MagicMock()
        mock_event_valid.select.id = "select-php-version"
        mock_event_valid.value = "8.4.27"

        with patch("ndev.linux.tui.PHP_DIR") as mock_php_dir:
            mock_php_dir.__truediv__.return_value.exists.return_value = True
            with patch("ndev.linux.tui.CURRENT_LINK") as mock_link:
                mock_link.resolve.return_value.name = "8.2.35"
                mock_link.exists.return_value = True
                app.on_select_changed(mock_event_valid)
                app._switch_php_version.assert_called_once_with("8.4.27")


class TestDatabaseCommands(unittest.TestCase):
    def test_configure_mariadb_root_password(self):
        from ndev.linux.commands.db import configure_mariadb_root_password
        with patch("ndev.linux.runtime.nginx_helper.run_privileged_command") as mock_priv:
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0)
                ok = configure_mariadb_root_password(new_password="root")
                self.assertTrue(ok)
                mock_priv.assert_called()

    def test_set_root_password_cmd_elevates_when_non_root(self):
        import typer
        from ndev.linux.commands.db import set_root_password_cmd
        with patch("os.geteuid", return_value=1000):
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0)
                with self.assertRaises((SystemExit, typer.Exit)) as cm:
                    set_root_password_cmd(password="root")
                exit_code = getattr(cm.exception, "exit_code", getattr(cm.exception, "code", 0))
                self.assertEqual(exit_code, 0)
                mock_run.assert_called_once()
                self.assertIn("sudo", mock_run.call_args[0][0])
                self.assertIn("set-root-password", mock_run.call_args[0][0])

    def test_import_db_cmd(self):
        import tempfile
        from ndev.linux.commands.db import import_db_cmd
        with tempfile.NamedTemporaryFile(suffix=".sql") as tf:
            tf.write(b"SELECT 1;\n")
            tf.flush()
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = subprocess.CompletedProcess(args=[], returncode=0)
                import_db_cmd(target=tf.name, database="testdb", user="root", password="root")
                # Ensure subprocess.run was invoked with mysql/mariadb and the target database
                cmd_args = mock_run.call_args[0][0]
                self.assertIn("testdb", cmd_args)
                self.assertIn("--password=root", cmd_args)


class TestTuiEnsureSudo(unittest.TestCase):
    def test_ensure_sudo_when_not_needed(self):
        from ndev.linux.tui import NdevDashboard
        app = NdevDashboard()
        app._needs_sudo = MagicMock(return_value=False)
        app._sudo_password = "cached_password"

        callback = MagicMock()
        app.ensure_sudo("Test Action", callback)
        callback.assert_called_once_with("cached_password")

    def test_ensure_sudo_prompts_modal_when_needed(self):
        from ndev.linux.tui import NdevDashboard
        app = NdevDashboard()
        app._needs_sudo = MagicMock(return_value=True)
        app.push_screen = MagicMock()

        callback = MagicMock()
        app.ensure_sudo("Privileged Action", callback)

        app.push_screen.assert_called_once()
        modal, on_dismiss = app.push_screen.call_args[0]
        self.assertEqual(modal.action_name, "Privileged Action")

        # Simulate user providing password
        on_dismiss("new_password")
        self.assertEqual(app._sudo_password, "new_password")
        callback.assert_called_once_with("new_password")


class TestTuiSidebarPortsReference(unittest.IsolatedAsyncioTestCase):
    async def test_status_summary_box_height_and_children(self):
        from ndev.linux.tui import NdevDashboard
        app = NdevDashboard()
        async with app.run_test(size=(120, 30)) as pilot:
            box = app.query_one("#status-summary-box")
            self.assertTrue(box.visible)
            # Ensure height is auto and region height accommodates all children (title + 6 ports)
            self.assertGreaterEqual(box.region.height, 8)
            # Ensure all port reference labels are present
            labels = [str(c.render()) for c in box.children]
            self.assertTrue(any("Ports Reference" in l for l in labels))
            self.assertTrue(any("Nginx" in l for l in labels))
            self.assertTrue(any("MariaDB" in l for l in labels))
            self.assertTrue(any("Redis" in l for l in labels))
            self.assertTrue(any("PMA" in l for l in labels))
            self.assertTrue(any("Mailpit" in l for l in labels))


class TestInstallPhpModalVersions(unittest.IsolatedAsyncioTestCase):
    async def test_install_php_modal_fetches_live_versions(self):
        from ndev.linux.tui import InstallPhpModal, NdevDashboard
        from textual.widgets import Select

        mock_r8 = {"8.6.0": {}, "8.5.13": {}, "8.4.28": {}}
        mock_r7 = {"7.4.33": {}}
        with patch("ndev.common.github.fetch_releases", side_effect=[mock_r8, mock_r7]):
            app = NdevDashboard()
            async with app.run_test(size=(120, 30)) as pilot:
                modal = InstallPhpModal()
                app.push_screen(modal)
                await pilot.pause(0.2)
                sel = modal.query_one("#select-php-ver", Select)
                self.assertEqual(sel.value, "8.6.0")

    async def test_switch_vhost_php_modal_and_button(self):
        from ndev.linux.tui import SwitchVhostPhpModal, NdevDashboard
        from textual.widgets import Select, Button

        app = NdevDashboard()
        async with app.run_test(size=(120, 30)) as pilot:
            btn = app.query_one("#btn-vhost-switch-php", Button)
            self.assertIsNotNone(btn)
            modal = SwitchVhostPhpModal("price.local", ["8.4.27", "8.5.13", "8.6.0"], current_php="8.4.27")
            app.push_screen(modal)
            await pilot.pause(0.1)
            sel = modal.query_one("#select-switch-vhost-php", Select)
            self.assertEqual(sel.value, "8.4.27")


if __name__ == "__main__":
    unittest.main()
