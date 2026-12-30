from __future__ import annotations

import shutil
import hashlib
import json
from datetime import datetime
from pathlib import Path


def ensure_directory(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def rpgm_backup_identity(project: Path) -> dict:
    system_dir = project if project.name.lower() == "data" else project / "Data"
    for extension, version in ((".rxdata", "XP"), (".rvdata", "VX"), (".rvdata2", "VX Ace")):
        binary_system = system_dir / ("System" + extension)
        if not binary_system.is_file() or binary_system.is_symlink() or not binary_system.resolve().is_relative_to(project):
            continue
        from .vxace_marshal import Reader

        try:
            if binary_system.stat().st_size <= 4 * 1024 * 1024:
                system = Reader(binary_system.read_bytes()).parse()
                if system.name == "RPG::System":
                    return {key: item.text(legacy_utf8=version != "VX Ace") if kind == b'"' else item.data
                            for attr, key, kind in (("@version_id", "versionId", b"i"), ("@game_title", "gameTitle", b'"'))
                            if (item := system.attrs.get(attr)) is not None and item.kind == kind
                            and (kind != b'"' or item.text(legacy_utf8=version != "VX Ace") is not None)} | {"format": version}
        except (OSError, ValueError, RecursionError):
            pass
        return {"format": version}
    from .rpgm_core import rpgm_data_candidates

    for root in rpgm_data_candidates(project):
        path = root / "System.json"
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(project):
            continue
        try:
            system = json.loads(path.read_bytes())
        except (OSError, ValueError):
            return {}
        if isinstance(system, dict):
            return {key: system[key] for key in ("gameTitle", "versionId") if key in system}
    return {}


def create_backup_snapshot(
    engine: str,
    project_dir: str | Path,
    workspace_dir: str | Path,
    files_to_backup: list[Path],
    *,
    operation: str = "importação",
) -> Path:
    project = Path(project_dir).resolve()
    workspace = ensure_directory(workspace_dir).resolve()

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_parent = workspace / "backups"
    backup_parent.mkdir(parents=True, exist_ok=True)
    backup_root = backup_parent / f"{engine}_{stamp}"
    suffix = 0
    while True:
        try:
            backup_root.mkdir()
            break
        except FileExistsError:
            suffix += 1
            backup_root = backup_parent / f"{engine}_{stamp}_{suffix}"

    for src in files_to_backup:
        rel = src.resolve().relative_to(project)
        dst = backup_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    if engine in ("renpy", "rpgm"):
        manifest = {
            "project": str(project),
            "files": [
                {"path": src.resolve().relative_to(project).as_posix(), "sha256": hashlib.sha256((backup_root / src.resolve().relative_to(project)).read_bytes()).hexdigest()}
                for src in files_to_backup
            ],
        }
        destination = backup_root / ".interface_backup.json"
        if engine == "rpgm":
            manifest.update(engine=engine, operation=operation, identity=rpgm_backup_identity(project))
            temp = backup_root / ".interface_backup.tmp"
            temp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(destination)
        else:
            destination.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    return backup_root
