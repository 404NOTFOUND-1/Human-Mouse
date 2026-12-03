"""Unit tests for human_mouse.updater and scripts/make_release.py."""

from __future__ import annotations

import functools
import http.server
import json
import os
import socketserver
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from human_mouse.updater import (
    UpdateInfo,
    apply_patch_update,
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


if __name__ == "__main__":
    unittest.main()
