"""Generate a hot-patch (.zip) or full EXE (.exe) release folder with version.json."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from human_mouse.updater import compute_sha256
from human_mouse.version import __version__


def create_release(
    mode: str = "patch",
    version: str = __version__,
    out_dir: Path | None = None,
    base_url: str = "",
    notes: str = "",
) -> tuple[Path, Path]:
    """Build a release artifact and matching version.json manifest."""
    dest_dir = Path(out_dir) if out_dir is not None else ROOT / "release"
    dest_dir.mkdir(parents=True, exist_ok=True)

    if mode == "patch":
        pkg_dir = ROOT / "human_mouse"
        if not (pkg_dir / "__init__.py").is_file():
            raise FileNotFoundError(f"Package directory not found: {pkg_dir}")
        artifact_name = f"human_mouse_patch_{version}.zip"
        artifact_path = dest_dir / artifact_name
        with zipfile.ZipFile(artifact_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file_path in sorted(pkg_dir.rglob("*")):
                if not file_path.is_file():
                    continue
                if "__pycache__" in file_path.parts or file_path.suffix in (".pyc", ".pyo"):
                    continue
                arcname = "human_mouse/" + file_path.relative_to(pkg_dir).as_posix()
                if arcname == "human_mouse/version.py" and version != __version__:
                    zf.writestr(
                        arcname,
                        f'"""Centralized version metadata for HumanMouse Studio."""\n\n'
                        f"__version__ = {version!r}\n",
                    )
                else:
                    zf.write(file_path, arcname=arcname)
    elif mode == "exe":
        src_exe = ROOT / "dist" / "HumanMouseStudio.exe"
        if not src_exe.is_file():
            raise FileNotFoundError(f"Built EXE not found: {src_exe}. Run build_exe.ps1 first.")
        artifact_name = f"HumanMouseStudio_{version}.exe"
        artifact_path = dest_dir / artifact_name
        shutil.copy2(src_exe, artifact_path)
    else:
        raise ValueError(f"Unsupported mode {mode!r}; expected 'patch' or 'exe'")

    sha256 = compute_sha256(artifact_path)
    download_url = (
        f"{base_url.rstrip('/')}/{artifact_name}" if base_url.strip() else artifact_name
    )
    manifest = {
        "version": version,
        "package_type": mode,
        "download_url": download_url,
        "sha256": sha256,
        "notes": notes.strip() or f"HumanMouse Studio v{version} ({mode} update)",
    }
    manifest_path = dest_dir / "version.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return artifact_path, manifest_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create HumanMouse Studio update package.")
    parser.add_argument("--mode", choices=("patch", "exe"), default="patch")
    parser.add_argument("--version", default=__version__)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "release")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--notes", default="")
    args = parser.parse_args(argv)

    artifact, manifest = create_release(
        mode=args.mode,
        version=args.version,
        out_dir=args.out_dir,
        base_url=args.base_url,
        notes=args.notes,
    )
    print(f"Release artifact : {artifact}")
    print(f"Release manifest : {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
