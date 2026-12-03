"""Unit tests for human_mouse.updater and scripts/make_release.py."""

from __future__ import annotations

import functools
import http.server
import importlib.machinery
import importlib.util
import json
import os
import socketserver
import sys
import tempfile
import threading
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

from human_mouse.updater import (
    UpdateInfo,
    _build_clean_restart_env,
    _extract_github_repo,
    apply_patch_update,
    apply_update,
    check_for_updates,
    clear_patch,
    compute_sha256,
    create_exe_updater_script,
    download_update,
    is_newer_version,
    load_settings,
    parse_version,
    save_settings,
)

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.make_release import create_release


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


class _ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


class TestUpdater(unittest.TestCase):
    def test_version_parsing_and_comparison(self) -> None:
        self.assertEqual(parse_version("0.2.0"), (0, 2, 0))
        self.assertEqual(parse_version("v1.10.3-rc1"), (1, 10, 3))
        self.assertTrue(is_newer_version("v0.2.1", "0.2.0"))
        self.assertTrue(is_newer_version("1.0", "0.9.9"))
        self.assertFalse(is_newer_version("0.2.0", "0.2.0"))
        self.assertFalse(is_newer_version("0.1.9", "0.2.0"))
        with self.assertRaises(ValueError):
            parse_version("invalid")

    def test_settings_persistence_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"HUMAN_MOUSE_APP_DIR": tmp}):
                defaults = load_settings()
                self.assertEqual(defaults["update_source"], "")
                self.assertFalse(defaults["auto_check_updates"])
                self.assertIsNone(defaults["window"])

                win_cfg = {
                    "width": 1280,
                    "height": 820,
                    "x": -120,
                    "y": 60,
                    "screen_width": 1920,
                    "screen_height": 1080,
                    "maximized": True,
                    "paned_ratio": 0.425,
                }
                save_settings(
                    {
                        "update_source": "https://example.com/version.json",
                        "auto_check_updates": True,
                        "window": win_cfg,
                    }
                )
                loaded = load_settings()
                self.assertEqual(loaded["update_source"], "https://example.com/version.json")
                self.assertTrue(loaded["auto_check_updates"])
                self.assertEqual(loaded["window"], win_cfg)

                # Invalid window payloads are sanitized to None
                save_settings({"window": {"width": "bad", "height": 500}})
                self.assertIsNone(load_settings()["window"])
                save_settings({"window": {"width": 50, "height": 50}})
                self.assertIsNone(load_settings()["window"])

    def test_make_release_local_and_http_patch_apply_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rel_dir = tmp_path / "release"
            app_dir = tmp_path / "app_data"

            artifact, manifest = create_release(
                mode="patch",
                version="9.9.0",
                out_dir=rel_dir,
                notes="test hot patch",
            )
            self.assertTrue(artifact.is_file())
            self.assertTrue(manifest.is_file())
            with zipfile.ZipFile(artifact, "r") as zf:
                version_py = zf.read("human_mouse/version.py").decode("utf-8")
                self.assertIn("9.9.0", version_py)

            # 1. Check & download from local folder
            info_local = check_for_updates(str(rel_dir), current_version="0.2.0")
            self.assertTrue(info_local.has_update)
            self.assertEqual(info_local.package_type, "patch")
            self.assertEqual(info_local.latest_version, "9.9.0")

            # 2. Check & download over real localhost HTTP server
            handler = functools.partial(_QuietHandler, directory=str(rel_dir))
            with _ReusableTCPServer(("127.0.0.1", 0), handler) as srv:
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    info_http = check_for_updates(
                        f"http://127.0.0.1:{port}/version.json",
                        current_version="0.2.0",
                    )
                    self.assertTrue(info_http.has_update)
                    dl_dir = tmp_path / "dl"
                    downloaded = download_update(info_http, dl_dir)
                    self.assertEqual(compute_sha256(downloaded), info_http.sha256)
                finally:
                    srv.shutdown()

            # 3. Apply & clear patch in isolated app_dir
            with mock.patch.dict(os.environ, {"HUMAN_MOUSE_APP_DIR": str(app_dir)}):
                patch_dir = apply_patch_update(downloaded, version="9.9.0")
                self.assertTrue((patch_dir / "human_mouse" / "__init__.py").is_file())
                self.assertTrue((patch_dir / "patch_meta.json").is_file())
                self.assertTrue(clear_patch())
                self.assertFalse(patch_dir.exists())
                self.assertFalse(clear_patch())

    def test_download_rejects_bad_sha_bad_exe_and_zip_slip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Bad SHA256
            bad_zip = tmp_path / "bad.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("human_mouse/__init__.py", "__version__ = '1.0'\n")
            info_bad_sha = UpdateInfo(
                current_version="0.2.0",
                latest_version="1.0.0",
                has_update=True,
                package_type="patch",
                download_url=str(bad_zip),
                sha256="0" * 64,
                notes="",
                source=str(tmp_path),
            )
            with self.assertRaises(ValueError):
                download_update(info_bad_sha, tmp_path / "out1")

            # Zip Slip member path
            slip_zip = tmp_path / "slip.zip"
            with zipfile.ZipFile(slip_zip, "w") as zf:
                zf.writestr("../escape.txt", "evil")
                zf.writestr("human_mouse/__init__.py", "")
            info_slip = UpdateInfo(
                current_version="0.2.0",
                latest_version="1.0.0",
                has_update=True,
                package_type="patch",
                download_url=str(slip_zip),
                sha256=None,
                notes="",
                source=str(tmp_path),
            )
            with self.assertRaises(ValueError):
                download_update(info_slip, tmp_path / "out2")

            # Bogus EXE without MZ header
            fake_exe = tmp_path / "fake.exe"
            fake_exe.write_bytes(b"NOT_AN_EXE" * 10000)
            info_exe = UpdateInfo(
                current_version="0.2.0",
                latest_version="1.0.0",
                has_update=True,
                package_type="exe",
                download_url=str(fake_exe),
                sha256=None,
                notes="",
                source=str(tmp_path),
            )
            with self.assertRaises(ValueError):
                download_update(info_exe, tmp_path / "out3")

    def test_github_release_json_parsing_and_exe_script(self) -> None:
        gh_payload = json.dumps(
            {
                "tag_name": "v1.2.3",
                "body": "Bug fixes",
                "assets": [
                    {
                        "name": "HumanMouseStudio_1.2.3.exe",
                        "browser_download_url": "https://example.com/HumanMouseStudio_1.2.3.exe",
                    },
                    {
                        "name": "human_mouse_patch_1.2.3.zip",
                        "browser_download_url": "https://example.com/human_mouse_patch_1.2.3.zip",
                        "digest": "sha256:" + ("a" * 64),
                    },
                ],
            }
        ).encode("utf-8")

        class _FakeResp:
            def __init__(self, data: bytes) -> None:
                self._data = data

            def read(self) -> bytes:
                return self._data

            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *_args: object) -> None:
                return None

        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(gh_payload)):
            info = check_for_updates("github:owner/repo", current_version="0.2.0")
        self.assertTrue(info.has_update)
        self.assertEqual(info.package_type, "patch")
        self.assertEqual(info.sha256, "a" * 64)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            bat = create_exe_updater_script(p / "new.exe", p / "HumanMouseStudio.exe", pid=99999)
            try:
                content = bat.read_text(encoding="ascii")
                self.assertIn("HumanMouseStudio.exe", content)
                self.assertIn("99999", content)
            finally:
                bat.unlink(missing_ok=True)

    def test_extract_github_repo_variants(self) -> None:
        self.assertEqual(_extract_github_repo("github:owner/repo"), "owner/repo")
        self.assertEqual(_extract_github_repo("github:owner/repo.git/"), "owner/repo")
        self.assertEqual(_extract_github_repo("https://github.com/owner/repo"), "owner/repo")
        self.assertEqual(_extract_github_repo("https://github.com/owner/repo/releases"), "owner/repo")
        self.assertEqual(
            _extract_github_repo("https://github.com/owner/repo/releases/latest"),
            "owner/repo",
        )
        self.assertEqual(
            _extract_github_repo("https://api.github.com/repos/owner/repo/releases/latest"),
            "owner/repo",
        )
        self.assertIsNone(
            _extract_github_repo("https://github.com/owner/repo/releases/latest/download/version.json")
        )
        self.assertIsNone(_extract_github_repo("https://example.com/updates/version.json"))

    def test_github_403_rate_limit_fallback_and_token_header(self) -> None:
        class _FakeResp:
            def __init__(self, data: bytes, final_url: str = "") -> None:
                self._data = data
                self._final_url = final_url

            def read(self) -> bytes:
                return self._data

            def geturl(self) -> str:
                return self._final_url

            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *_args: object) -> None:
                return None

        # Case A: API returns 403 rate limit exceeded -> fallback to version.json asset
        manifest_bytes = json.dumps(
            {
                "version": "1.2.5",
                "package_type": "patch",
                "download_url": "human_mouse_patch_1.2.5.zip",
                "sha256": "b" * 64,
                "notes": "Fallback manifest",
            }
        ).encode("utf-8")

        def _urlopen_case_a(req: object, timeout: float = 10.0) -> _FakeResp:
            url = req.full_url  # type: ignore[attr-defined]
            if "api.github.com" in url:
                raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {}, None)
            if url == "https://github.com/owner/repo/releases/latest/download/version.json":
                return _FakeResp(manifest_bytes, final_url=url)
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch("urllib.request.urlopen", side_effect=_urlopen_case_a):
            info_a = check_for_updates("github:owner/repo", current_version="0.3.1")
        self.assertTrue(info_a.has_update)
        self.assertEqual(info_a.latest_version, "1.2.5")
        self.assertEqual(info_a.package_type, "patch")
        self.assertEqual(info_a.sha256, "b" * 64)
        self.assertEqual(info_a.notes, "Fallback manifest")
        self.assertEqual(
            info_a.download_url,
            "https://github.com/owner/repo/releases/latest/download/human_mouse_patch_1.2.5.zip",
        )

        # Case B: API returns 403 and version.json is 404 -> fallback to web redirect + expanded_assets
        expanded_html = (
            '<div>'
            '<a href="/Owner/Repo/releases/download/v1.3.0/HumanMouseStudio_1.3.0.exe">exe</a>'
            '<a href="/Owner/Repo/releases/download/v1.3.0/human_mouse_patch_1.3.0.zip">zip</a>'
            "</div>"
        ).encode("utf-8")

        def _urlopen_case_b(req: object, timeout: float = 10.0) -> _FakeResp:
            url = req.full_url  # type: ignore[attr-defined]
            if "api.github.com" in url:
                raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {}, None)
            if url.endswith("/download/version.json"):
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if url == "https://github.com/owner/repo/releases/latest":
                return _FakeResp(b"", final_url="https://github.com/owner/repo/releases/tag/v1.3.0")
            if url == "https://github.com/owner/repo/releases/expanded_assets/v1.3.0":
                return _FakeResp(expanded_html, final_url=url)
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch("urllib.request.urlopen", side_effect=_urlopen_case_b):
            info_b = check_for_updates("https://github.com/owner/repo", current_version="0.3.1")
        self.assertTrue(info_b.has_update)
        self.assertEqual(info_b.latest_version, "v1.3.0")
        self.assertEqual(info_b.package_type, "patch")
        self.assertEqual(
            info_b.download_url,
            "https://github.com/Owner/Repo/releases/download/v1.3.0/human_mouse_patch_1.3.0.zip",
        )

        # Case C: GITHUB_TOKEN is forwarded as Bearer Authorization header on API requests
        seen_headers: dict[str, str] = {}
        gh_ok = json.dumps(
            {
                "tag_name": "v1.4.0",
                "body": "ok",
                "assets": [
                    {
                        "name": "human_mouse_patch_1.4.0.zip",
                        "browser_download_url": "https://example.com/patch.zip",
                    }
                ],
            }
        ).encode("utf-8")

        def _urlopen_case_c(req: object, timeout: float = 10.0) -> _FakeResp:
            seen_headers.update(dict(req.header_items()))  # type: ignore[attr-defined]
            return _FakeResp(gh_ok)

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_testtoken123"}):
            with mock.patch("urllib.request.urlopen", side_effect=_urlopen_case_c):
                info_c = check_for_updates("github:owner/repo", current_version="0.3.1")
        self.assertEqual(info_c.latest_version, "v1.4.0")
        self.assertEqual(seen_headers.get("Authorization"), "Bearer ghp_testtoken123")

    def test_clean_restart_env_and_frozen_patch_restart(self) -> None:
        dirty = {
            "_MEIPASS2": r"C:\Temp\_MEI12345",
            "_PYI_APPLICATION_HOME_DIR": r"C:\Temp\_MEI12345",
            "_PYI_ARCHIVE_FILE": r"C:\App\HumanMouseStudio.exe",
            "_PYI_PARENT_PROCESS_LEVEL": "1",
            "TCL_LIBRARY": r"C:\Temp\_MEI12345\_tcl_data",
            "TK_LIBRARY": r"C:\Temp\_MEI12345\_tk_data",
            "PYTHONHOME": r"C:\Temp\_MEI12345",
            "PYTHONPATH": r"C:\Temp\_MEI12345",
            "LOCALAPPDATA": r"C:\Users\demo\AppData\Local",
            "PATH": r"C:\Windows\System32",
        }
        cleaned = _build_clean_restart_env(dirty)
        self.assertEqual(cleaned["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertEqual(cleaned["LOCALAPPDATA"], r"C:\Users\demo\AppData\Local")
        self.assertEqual(cleaned["PATH"], r"C:\Windows\System32")
        for forbidden in (
            "_MEIPASS2",
            "_PYI_APPLICATION_HOME_DIR",
            "_PYI_ARCHIVE_FILE",
            "_PYI_PARENT_PROCESS_LEVEL",
            "TCL_LIBRARY",
            "TK_LIBRARY",
            "PYTHONHOME",
            "PYTHONPATH",
        ):
            self.assertNotIn(forbidden, cleaned)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rel_dir = tmp_path / "release"
            app_dir = tmp_path / "app_data"
            create_release(mode="patch", version="9.9.1", out_dir=rel_dir, notes="restart test")
            info = check_for_updates(str(rel_dir), current_version="0.3.1")

            with mock.patch.dict(
                os.environ,
                {
                    "HUMAN_MOUSE_APP_DIR": str(app_dir),
                    "_PYI_APPLICATION_HOME_DIR": r"C:\Temp\_MEI99999",
                    "TCL_LIBRARY": r"C:\Temp\_MEI99999\_tcl_data",
                },
            ):
                with mock.patch.object(sys, "frozen", True, create=True):
                    with mock.patch("subprocess.Popen") as mock_popen:
                        outcome = apply_update(info, restart=True)
            self.assertEqual(outcome, "restarting_patch")
            mock_popen.assert_called_once()
            popen_args, popen_kwargs = mock_popen.call_args
            self.assertEqual(popen_args[0], [sys.executable])
            self.assertTrue(popen_kwargs.get("close_fds"))
            spawn_env = popen_kwargs.get("env")
            self.assertIsInstance(spawn_env, dict)
            assert isinstance(spawn_env, dict)
            self.assertEqual(spawn_env.get("PYINSTALLER_RESET_ENVIRONMENT"), "1")
            self.assertNotIn("_PYI_APPLICATION_HOME_DIR", spawn_env)
            self.assertNotIn("TCL_LIBRARY", spawn_env)

    def test_launcher_supersedes_stale_patch_versions(self) -> None:
        launcher_path = ROOT / "launch_app.pyw"
        loader = importlib.machinery.SourceFileLoader("launch_app_mod", str(launcher_path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None
        launcher = importlib.util.module_from_spec(spec)
        loader.exec_module(launcher)

        self.assertFalse(launcher._is_newer_version("0.3.2", "0.3.2"))
        self.assertFalse(launcher._is_newer_version("0.3.1", "0.3.2"))
        self.assertTrue(launcher._is_newer_version("0.3.3", "0.3.2"))
        self.assertFalse(launcher._is_newer_version(None, "0.3.2"))

        with tempfile.TemporaryDirectory() as tmp:
            patch_dir = Path(tmp) / "patch"
            pkg_dir = patch_dir / "human_mouse"
            pkg_dir.mkdir(parents=True)
            (pkg_dir / "version.py").write_text('__version__ = "0.3.3"\n', encoding="utf-8")
            self.assertEqual(launcher._read_patch_version(patch_dir), "0.3.3")

            # Fallback to patch_meta.json when version.py is absent
            (pkg_dir / "version.py").unlink()
            (patch_dir / "patch_meta.json").write_text(
                json.dumps({"version": "0.3.2"}), encoding="utf-8"
            )
            self.assertEqual(launcher._read_patch_version(patch_dir), "0.3.2")


if __name__ == "__main__":
    unittest.main()
