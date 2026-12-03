"""Settings persistence and zero-recompile self-update engine for HumanMouse Studio."""

from __future__ import annotations

import hashlib
import html
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .version import __version__

_DEFAULT_SETTINGS: dict[str, Any] = {
    "update_source": "",
    "auto_check_updates": False,
    "theme": "system",
    "window": None,
}

_VERSION_RE = re.compile(r"^[vV]?\s*(\d+(?:\.\d+)*)")


@dataclass(frozen=True)
class UpdateInfo:
    """Metadata describing an available or checked update package."""

    current_version: str
    latest_version: str
    has_update: bool
    package_type: str  # "patch" (.zip) or "exe" (.exe)
    download_url: str
    sha256: str | None
    notes: str
    source: str


def get_app_data_dir() -> Path:
    """Return the writable per-user data directory for settings and hot patches."""
    override = os.environ.get("HUMAN_MOUSE_APP_DIR", "").strip()
    if override:
        return Path(override)
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return base / "HumanMouseStudio"


def get_settings_path() -> Path:
    """Return the path to settings.json."""
    return get_app_data_dir() / "settings.json"


def get_patch_dir() -> Path:
    """Return the directory where extracted hot-patch packages are stored."""
    return get_app_data_dir() / "patch"


def is_running_patched() -> bool:
    """Return True if the currently imported human_mouse package lives in get_patch_dir()."""
    try:
        pkg_file = Path(__file__).resolve()
        patch_root = get_patch_dir().resolve()
        return pkg_file.is_relative_to(patch_root)
    except OSError:
        return False


def _is_numeric(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _sanitize_window_settings(raw: Any) -> dict[str, Any] | None:
    """Validate and normalize persisted window size, position, and split ratio."""
    if not isinstance(raw, dict):
        return None
    raw_w = raw.get("width")
    raw_h = raw.get("height")
    if not (_is_numeric(raw_w) and _is_numeric(raw_h)):
        return None
    width = int(round(raw_w))
    height = int(round(raw_h))
    if not (200 <= width <= 16384 and 200 <= height <= 16384):
        return None

    out: dict[str, Any] = {
        "width": width,
        "height": height,
        "maximized": bool(raw.get("maximized", False)),
    }

    raw_x = raw.get("x")
    raw_y = raw.get("y")
    if _is_numeric(raw_x) and _is_numeric(raw_y):
        x = int(round(raw_x))
        y = int(round(raw_y))
        if -32768 <= x <= 32768 and -32768 <= y <= 32768:
            out["x"] = x
            out["y"] = y

    raw_sw = raw.get("screen_width")
    raw_sh = raw.get("screen_height")
    if _is_numeric(raw_sw) and _is_numeric(raw_sh):
        sw = int(round(raw_sw))
        sh = int(round(raw_sh))
        if 320 <= sw <= 16384 and 240 <= sh <= 16384:
            out["screen_width"] = sw
            out["screen_height"] = sh

    raw_ratio = raw.get("paned_ratio")
    if _is_numeric(raw_ratio):
        ratio = float(raw_ratio)
        if 0.0 < ratio < 1.0:
            out["paned_ratio"] = round(max(0.15, min(0.85, ratio)), 4)

    return out


def load_settings() -> dict[str, Any]:
    """Load persisted settings, returning defaults if absent or unreadable."""
    settings = dict(_DEFAULT_SETTINGS)
    path = get_settings_path()
    if not path.is_file():
        return settings
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            if isinstance(raw.get("update_source"), str):
                settings["update_source"] = raw["update_source"].strip()
            if isinstance(raw.get("auto_check_updates"), bool):
                settings["auto_check_updates"] = raw["auto_check_updates"]
            if isinstance(raw.get("theme"), str) and raw["theme"].strip().lower() in (
                "system",
                "light",
                "dark",
            ):
                settings["theme"] = raw["theme"].strip().lower()
            settings["window"] = _sanitize_window_settings(raw.get("window"))
    except (OSError, json.JSONDecodeError):
        pass
    return settings


def save_settings(settings: dict[str, Any]) -> Path:
    """Persist settings dictionary as UTF-8 JSON and return the file path."""
    path = get_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    raw_theme = str(settings.get("theme", "system")).strip().lower()
    theme = raw_theme if raw_theme in ("system", "light", "dark") else "system"
    cleaned = {
        "update_source": str(settings.get("update_source", "")).strip(),
        "auto_check_updates": bool(settings.get("auto_check_updates", False)),
        "theme": theme,
        "window": _sanitize_window_settings(settings.get("window")),
    }
    path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def parse_version(version_str: str) -> tuple[int, ...]:
    """Parse a semantic version string such as 'v0.2.1' into a tuple of ints."""
    if not isinstance(version_str, str):
        raise ValueError(f"版本号必须是字符串: {version_str!r}")
    match = _VERSION_RE.match(version_str.strip())
    if not match:
        raise ValueError(f"无法解析版本号: {version_str!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer_version(remote: str, current: str) -> bool:
    """Return True if `remote` version is strictly newer than `current`."""
    r = parse_version(remote)
    c = parse_version(current)
    max_len = max(len(r), len(c))
    r_pad = r + (0,) * (max_len - len(r))
    c_pad = c + (0,) * (max_len - len(c))
    return r_pad > c_pad


def _is_http_url(text: str) -> bool:
    low = text.strip().lower()
    return low.startswith("http://") or low.startswith("https://")


_GITHUB_TAG_RE = re.compile(r"/releases/tag/([^/?#]+)")
_GITHUB_ASSET_HREF_RE = re.compile(r'href="(/[^"\s<>]+/releases/download/[^"\s<>]+)"')


def _extract_github_repo(source: str) -> str | None:
    """Extract 'owner/repo' if `source` targets a GitHub repo or latest-release endpoint."""
    cleaned = source.strip()
    if not cleaned:
        return None

    if cleaned.lower().startswith("github:"):
        repo = cleaned[7:].strip().strip("/")
        if repo.lower().endswith(".git"):
            repo = repo[:-4]
        parts = [p for p in repo.split("/") if p]
        if len(parts) == 2:
            return f"{parts[0]}/{parts[1]}"
        return None

    if not _is_http_url(cleaned):
        return None

    parsed = urllib.parse.urlparse(cleaned)
    host = parsed.netloc.lower()
    path = parsed.path.rstrip("/")
    if path.lower().endswith(".json"):
        return None

    parts = [p for p in path.split("/") if p]
    if host == "api.github.com":
        if len(parts) == 5 and parts[0] == "repos" and parts[3] == "releases" and parts[4] == "latest":
            return f"{parts[1]}/{parts[2]}"
        return None

    if host in ("github.com", "www.github.com"):
        if len(parts) == 2:
            repo_name = parts[1][:-4] if parts[1].lower().endswith(".git") else parts[1]
            return f"{parts[0]}/{repo_name}" if repo_name else None
        if len(parts) == 3 and parts[2] == "releases":
            return f"{parts[0]}/{parts[1]}"
        if len(parts) == 4 and parts[2] == "releases" and parts[3] == "latest":
            return f"{parts[0]}/{parts[1]}"
    return None


def normalize_update_source(source: str) -> str:
    """Normalize shorthand update sources such as 'github:owner/repo'."""
    cleaned = source.strip()
    if cleaned.lower().startswith("github:"):
        repo = _extract_github_repo(cleaned)
        if repo is None:
            raise ValueError("GitHub 简写格式应为 github:用户名/仓库名")
        return f"https://api.github.com/repos/{repo}/releases/latest"
    return cleaned


def _github_headers(current_version: str, is_api: bool = False) -> dict[str, str]:
    headers: dict[str, str] = {
        "User-Agent": f"HumanMouseStudio/{current_version}",
        "Accept": "application/vnd.github+json" if is_api else "application/json",
    }
    if is_api:
        token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
    return headers


def _fetch_manifest_json(norm_source: str, current_version: str, timeout: float) -> tuple[dict[str, Any], str | Path]:
    if _is_http_url(norm_source):
        target_url = (
            urllib.parse.urljoin(norm_source, "version.json")
            if norm_source.endswith("/")
            else norm_source
        )
        host = urllib.parse.urlparse(target_url).netloc.lower()
        req = urllib.request.Request(
            target_url,
            headers=_github_headers(current_version, is_api=(host == "api.github.com")),
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
        data = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("更新清单 JSON 必须是对象")
        return data, target_url

    local_path = Path(norm_source)
    manifest_path = local_path / "version.json" if local_path.is_dir() else local_path
    if not manifest_path.is_file():
        raise FileNotFoundError(f"未找到更新清单文件: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("更新清单 JSON 必须是对象")
    return data, manifest_path


def _parse_github_release(
    data: dict[str, Any],
    current_version: str,
    source: str,
) -> UpdateInfo:
    latest_version = str(data.get("tag_name") or "").strip()
    if not latest_version:
        raise ValueError("GitHub Release 缺少 tag_name 字段")
    notes = str(data.get("body") or "").strip()
    assets = [
        a
        for a in data.get("assets", [])
        if isinstance(a, dict) and isinstance(a.get("browser_download_url"), str)
    ]

    chosen: dict[str, Any] | None = None
    pkg_type = "patch"

    for asset in assets:
        name = str(asset.get("name", "")).lower()
        if "patch" in name and name.endswith(".zip"):
            chosen = asset
            pkg_type = "patch"
            break
    if chosen is None:
        for asset in assets:
            name = str(asset.get("name", "")).lower()
            if name.endswith(".zip"):
                chosen = asset
                pkg_type = "patch"
                break
    if chosen is None:
        for asset in assets:
            name = str(asset.get("name", "")).lower()
            if "humanmousestudio" in name and name.endswith(".exe"):
                chosen = asset
                pkg_type = "exe"
                break
    if chosen is None:
        for asset in assets:
            name = str(asset.get("name", "")).lower()
            if name.endswith(".exe"):
                chosen = asset
                pkg_type = "exe"
                break

    if chosen is None:
        raise ValueError("GitHub Release 中未找到 .zip 热更新包或 .exe 安装包")

    sha256: str | None = None
    digest = chosen.get("digest")
    if isinstance(digest, str) and digest.lower().startswith("sha256:"):
        sha256 = digest.split(":", 1)[1].strip().lower()

    return UpdateInfo(
        current_version=current_version,
        latest_version=latest_version,
        has_update=is_newer_version(latest_version, current_version),
        package_type=pkg_type,
        download_url=str(chosen["browser_download_url"]).strip(),
        sha256=sha256,
        notes=notes,
        source=source,
    )


def _parse_manifest_data(
    data: dict[str, Any],
    manifest_loc: str | Path,
    current_version: str,
    source: str,
) -> UpdateInfo:
    if "tag_name" in data and "assets" in data:
        return _parse_github_release(data, current_version=current_version, source=source)

    latest_version = str(data.get("version") or "").strip()
    if not latest_version:
        raise ValueError("更新清单缺少 'version' 字段")

    raw_dl = str(data.get("download_url") or "").strip()
    if not raw_dl:
        raise ValueError("更新清单缺少 'download_url' 字段")

    if _is_http_url(raw_dl):
        download_url = raw_dl
    elif isinstance(manifest_loc, str):
        download_url = urllib.parse.urljoin(manifest_loc, raw_dl)
    else:
        download_url = str((manifest_loc.parent / raw_dl).resolve())

    pkg_type = str(data.get("package_type") or "").strip().lower()
    if not pkg_type:
        path_part = urllib.parse.urlparse(download_url).path.lower()
        if path_part.endswith(".zip"):
            pkg_type = "patch"
        elif path_part.endswith(".exe"):
            pkg_type = "exe"
        else:
            raise ValueError("无法识别更新包类型，请在清单中指定 package_type ('patch' 或 'exe')")
    if pkg_type not in ("patch", "exe"):
        raise ValueError(f"不支持的 package_type: {pkg_type!r}")

    raw_sha = data.get("sha256")
    sha256 = str(raw_sha).strip().lower() if isinstance(raw_sha, str) and raw_sha.strip() else None
    notes = str(data.get("notes") or "").strip()

    return UpdateInfo(
        current_version=current_version,
        latest_version=latest_version,
        has_update=is_newer_version(latest_version, current_version),
        package_type=pkg_type,
        download_url=download_url,
        sha256=sha256,
        notes=notes,
        source=source,
    )


def _check_github_release_web(
    repo: str,
    current_version: str,
    source: str,
    timeout: float,
) -> UpdateInfo:
    """Resolve the latest GitHub Release via web endpoints (avoids api.github.com rate limits)."""
    manifest_url = f"https://github.com/{repo}/releases/latest/download/version.json"
    try:
        data, manifest_loc = _fetch_manifest_json(
            manifest_url, current_version=current_version, timeout=timeout
        )
        return _parse_manifest_data(
            data, manifest_loc=manifest_loc, current_version=current_version, source=source
        )
    except (urllib.error.URLError, json.JSONDecodeError, ValueError):
        pass

    latest_url = f"https://github.com/{repo}/releases/latest"
    req = urllib.request.Request(
        latest_url,
        headers={"User-Agent": f"HumanMouseStudio/{current_version}", "Accept": "text/html"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_url = resp.geturl()

    tag_match = _GITHUB_TAG_RE.search(urllib.parse.urlparse(final_url).path)
    if not tag_match:
        raise ValueError(f"GitHub 仓库 {repo} 尚未发布任何 Release。")
    tag_name = urllib.parse.unquote(tag_match.group(1))

    assets_url = (
        f"https://github.com/{repo}/releases/expanded_assets/"
        f"{urllib.parse.quote(tag_name, safe='')}"
    )
    assets_req = urllib.request.Request(
        assets_url,
        headers={"User-Agent": f"HumanMouseStudio/{current_version}", "Accept": "text/html"},
    )
    with urllib.request.urlopen(assets_req, timeout=timeout) as resp:
        page_html = resp.read().decode("utf-8", errors="replace")

    prefix = f"/{repo}/releases/download/".lower()
    seen: set[str] = set()
    assets: list[dict[str, str]] = []
    for raw_href in _GITHUB_ASSET_HREF_RE.findall(page_html):
        href = html.unescape(raw_href)
        if not href.lower().startswith(prefix) or href in seen:
            continue
        seen.add(href)
        asset_path = urllib.parse.urlparse(href).path
        asset_name = urllib.parse.unquote(posixpath.basename(asset_path))
        assets.append(
            {
                "name": asset_name,
                "browser_download_url": f"https://github.com{href}",
            }
        )

    return _parse_github_release(
        {"tag_name": tag_name, "body": "", "assets": assets},
        current_version=current_version,
        source=source,
    )


def check_for_updates(
    source: str,
    current_version: str = __version__,
    timeout: float = 10.0,
) -> UpdateInfo:
    """Check an HTTP/HTTPS URL, GitHub repo, or local/LAN folder for updates."""
    if not isinstance(source, str) or not source.strip():
        raise ValueError("请先在「⚙ 设置」中填写更新源地址")
    cleaned_source = source.strip()
    gh_repo = _extract_github_repo(cleaned_source)
    norm = (
        f"https://api.github.com/repos/{gh_repo}/releases/latest"
        if gh_repo is not None
        else normalize_update_source(cleaned_source)
    )

    try:
        data, manifest_loc = _fetch_manifest_json(
            norm, current_version=current_version, timeout=timeout
        )
    except urllib.error.HTTPError as exc:
        if gh_repo is not None and exc.code in (403, 429):
            try:
                return _check_github_release_web(
                    gh_repo,
                    current_version=current_version,
                    source=cleaned_source,
                    timeout=timeout,
                )
            except (urllib.error.URLError, OSError) as fallback_exc:
                raise RuntimeError(
                    "GitHub API 请求被限流 (HTTP 403/429)，且自动切换网页解析也失败："
                    f"{fallback_exc}。请稍后重试、设置环境变量 GITHUB_TOKEN，或改用 version.json / 本地目录更新源。"
                ) from fallback_exc
        if gh_repo is not None and exc.code == 404:
            raise ValueError(
                f"未找到 GitHub 仓库 {gh_repo} 或其尚未发布任何 Release (HTTP 404)。"
            ) from exc
        raise

    return _parse_manifest_data(
        data, manifest_loc=manifest_loc, current_version=current_version, source=cleaned_source
    )


def compute_sha256(path: Path) -> str:
    """Compute lowercase hexadecimal SHA-256 digest for a file."""
    h = hashlib.sha256()
    with Path(path).open("rb") as fp:
        while True:
            chunk = fp.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _validate_patch_zip(zip_path: Path) -> None:
    if not zipfile.is_zipfile(zip_path):
        raise ValueError("下载的更新包不是有效的 ZIP 文件")
    has_init = False
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or (len(name) >= 2 and name[1] == ":"):
                raise ValueError(f"更新包包含不安全绝对路径: {info.filename}")
            norm = posixpath.normpath(name)
            if norm == ".." or norm.startswith("../"):
                raise ValueError(f"更新包包含越界路径: {info.filename}")
            if norm == "human_mouse/__init__.py":
                has_init = True
    if not has_init:
        raise ValueError("热更新 ZIP 包中缺少 human_mouse/__init__.py")


def download_update(
    info: UpdateInfo,
    dest_dir: Path,
    timeout: float = 60.0,
    on_progress: Callable[[int, int | None], None] | None = None,
) -> Path:
    """Download or copy the update payload, then verify SHA-256 and package structure."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    if _is_http_url(info.download_url):
        name = Path(urllib.parse.urlparse(info.download_url).path).name
    else:
        name = Path(info.download_url).name
    if not name:
        name = "patch.zip" if info.package_type == "patch" else "HumanMouseStudio_update.exe"

    dest = dest_dir / name
    done = 0

    if _is_http_url(info.download_url):
        req = urllib.request.Request(
            info.download_url,
            headers={"User-Agent": f"HumanMouseStudio/{info.current_version}"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out_fp:
            total_hdr = resp.headers.get("Content-Length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else None
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out_fp.write(chunk)
                done += len(chunk)
                if on_progress is not None:
                    on_progress(done, total)
    else:
        src = Path(info.download_url)
        if not src.is_file():
            raise FileNotFoundError(f"更新包不存在: {src}")
        total = src.stat().st_size
        with src.open("rb") as in_fp, dest.open("wb") as out_fp:
            while True:
                chunk = in_fp.read(65536)
                if not chunk:
                    break
                out_fp.write(chunk)
                done += len(chunk)
                if on_progress is not None:
                    on_progress(done, total)

    if info.sha256:
        actual_sha = compute_sha256(dest)
        if actual_sha != info.sha256.lower():
            raise ValueError(
                f"安装包 SHA-256 校验失败: 期望 {info.sha256.lower()}，实际 {actual_sha}"
            )

    if info.package_type == "exe":
        size = dest.stat().st_size
        with dest.open("rb") as fp:
            magic = fp.read(2)
        if size < 65536 or magic != b"MZ":
            raise ValueError("下载的 EXE 文件无效（缺少 PE MZ 文件头或体积异常）")
    elif info.package_type == "patch":
        _validate_patch_zip(dest)
    else:
        raise ValueError(f"未知的更新包类型: {info.package_type!r}")

    return dest


def apply_patch_update(
    zip_path: Path,
    patch_dir: Path | None = None,
    version: str = "",
) -> Path:
    """Safely extract a validated hot-patch ZIP into `patch_dir` with rollback backup."""
    _validate_patch_zip(zip_path)
    target = patch_dir if patch_dir is not None else get_patch_dir()
    target.parent.mkdir(parents=True, exist_ok=True)

    staging = Path(tempfile.mkdtemp(prefix="patch_staging_", dir=target.parent))
    backup: Path | None = None
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                norm = posixpath.normpath(member.filename.replace("\\", "/"))
                if not (norm == "human_mouse" or norm.startswith("human_mouse/")):
                    continue
                if member.is_dir():
                    (staging / norm).mkdir(parents=True, exist_ok=True)
                    continue
                out_file = staging / norm
                out_file.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src_fp, out_file.open("wb") as dst_fp:
                    shutil.copyfileobj(src_fp, dst_fp)

        if not (staging / "human_mouse" / "__init__.py").is_file():
            raise ValueError("解压后的热更新目录缺少 human_mouse/__init__.py")

        meta = {
            "version": version,
            "applied_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        (staging / "patch_meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        if target.exists():
            backup = target.parent / f"{target.name}_backup_{int(time.time())}"
            if backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
            target.rename(backup)

        staging.rename(target)
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        return target
    except Exception:
        if backup is not None and backup.exists() and not target.exists():
            try:
                backup.rename(target)
            except OSError:
                pass
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise


def clear_patch(patch_dir: Path | None = None) -> bool:
    """Remove applied hot-patch files, restoring the built-in bundled code."""
    target = patch_dir if patch_dir is not None else get_patch_dir()
    if not target.exists():
        return False
    shutil.rmtree(target)
    return True


_PYI_STRIP_EXACT = frozenset(
    {"_MEIPASS2", "TCL_LIBRARY", "TK_LIBRARY", "PYTHONHOME", "PYTHONPATH"}
)


def _build_clean_restart_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Strip inherited PyInstaller/Tcl-Tk variables so a restarted child EXE starts fresh."""
    source_env = os.environ if base_env is None else base_env
    cleaned: dict[str, str] = {}
    for key, value in source_env.items():
        upper = key.upper()
        if upper in _PYI_STRIP_EXACT or upper.startswith("_PYI_") or upper.startswith("_MEI"):
            continue
        cleaned[key] = value
    cleaned["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return cleaned


def create_exe_updater_script(
    new_exe: Path,
    target_exe: Path,
    pid: int,
    restart_args: list[str] | None = None,
) -> Path:
    """Create a self-deleting Windows batch script that swaps target_exe after pid exits."""
    fd, raw_path = tempfile.mkstemp(prefix="hm_exe_update_", suffix=".bat")
    os.close(fd)
    bat_path = Path(raw_path)

    arg_str = " ".join(f'"{a}"' for a in (restart_args or []))
    launch_line = f'start "" "{target_exe}" {arg_str}'.rstrip()
    bak_exe = target_exe.with_name(target_exe.name + ".bak")

    lines = [
        "@echo off",
        "setlocal",
        f'set "TARGET={target_exe}"',
        f'set "NEW={new_exe}"',
        f'set "BAK={bak_exe}"',
        "set /a COUNT=0",
        ":waitloop",
        f'tasklist /FI "PID eq {int(pid)}" 2>nul | find "{int(pid)}" >nul',
        "if %errorlevel%==0 (",
        "    set /a COUNT+=1",
        "    if %COUNT% GEQ 30 goto swap",
        "    timeout /t 1 /nobreak >nul",
        "    goto waitloop",
        ")",
        ":swap",
        'if exist "%BAK%" del /f /q "%BAK%" >nul 2>nul',
        'move /y "%TARGET%" "%BAK%" >nul 2>nul',
        'copy /y "%NEW%" "%TARGET%" >nul 2>nul',
        "if errorlevel 1 (",
        '    if exist "%BAK%" move /y "%BAK%" "%TARGET%" >nul 2>nul',
        "    goto cleanup",
        ")",
        'if exist "%BAK%" del /f /q "%BAK%" >nul 2>nul',
        'if exist "%NEW%" del /f /q "%NEW%" >nul 2>nul',
        'set "PYINSTALLER_RESET_ENVIRONMENT=1"',
        launch_line,
        ":cleanup",
        'del "%~f0" >nul 2>nul',
    ]
    bat_path.write_text("\r\n".join(lines) + "\r\n", encoding="ascii", errors="ignore")
    return bat_path


def apply_update(
    info: UpdateInfo,
    restart: bool = True,
    on_progress: Callable[[int, int | None], None] | None = None,
) -> str:
    """Download, verify, and apply a patch or EXE update."""
    temp_dir = Path(tempfile.mkdtemp(prefix="hm_update_dl_"))
    downloaded = download_update(info, temp_dir, on_progress=on_progress)

    if info.package_type == "patch":
        try:
            apply_patch_update(downloaded, version=info.latest_version)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
        if restart:
            clean_env = _build_clean_restart_env()
            cmd = (
                [sys.executable]
                if getattr(sys, "frozen", False)
                else [sys.executable, "-m", "human_mouse", "gui"]
            )
            popen_kwargs: dict[str, Any] = {"env": clean_env, "close_fds": True}
            if sys.platform == "win32" and getattr(sys, "frozen", False):
                popen_kwargs["creationflags"] = getattr(
                    subprocess, "DETACHED_PROCESS", 0
                ) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(cmd, **popen_kwargs)
            return "restarting_patch"
        return "patched"

    if info.package_type == "exe":
        if not getattr(sys, "frozen", False):
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise RuntimeError(
                "当前为源码运行模式，不会自动覆盖 python.exe；请使用热更新包 (.zip) 或运行打包后的 HumanMouseStudio.exe。"
            )
        clean_env = _build_clean_restart_env()
        bat_path = create_exe_updater_script(downloaded, Path(sys.executable), os.getpid())
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0
        )
        subprocess.Popen(
            ["cmd.exe", "/c", str(bat_path)],
            env=clean_env,
            close_fds=True,
            creationflags=flags,
        )
        return "restarting_exe"

    raise ValueError(f"Unsupported package_type: {info.package_type!r}")
