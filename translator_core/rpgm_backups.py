from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from . import rpgm_core as core
from .renpy_editor import _stage
from .utils import create_backup_snapshot, rpgm_backup_identity
from . import vxace_core as rgss


_BACKUP_NAME = re.compile(r"rpgm_(\d{8}_\d{6})(?:_(\d+))?")


@dataclass(frozen=True)
class Backup:
    path: Path
    operation: str
    files: dict[str, str]


def _manifest(workspace: Path, project: Path, backup: Path, identity: dict) -> Backup:
    parent = (workspace / "backups").resolve()
    if backup.is_symlink() or backup.resolve().parent != parent or not _BACKUP_NAME.fullmatch(backup.name):
        raise ValueError("Selecione um backup RPG Maker do workspace.")
    path = backup / ".interface_backup.json"
    if path.is_symlink():
        raise ValueError("O manifesto do backup não é um arquivo local.")
    meta = json.loads(path.read_bytes())
    if (not isinstance(meta, dict) or meta.get("engine") != "rpgm"
            or not isinstance(meta.get("project"), str) or Path(meta["project"]) != project.resolve()):
        raise ValueError("O backup não pertence a este caminho de projeto.")
    saved_identity = meta.get("identity", {})
    if not isinstance(saved_identity, dict) or any(identity.get(key) != value for key, value in saved_identity.items()):
        raise ValueError("O título ou a versão RPG Maker do backup não corresponde ao projeto atual.")
    files = {}
    for entry in meta["files"]:
        rel, digest = entry["path"], entry["sha256"]
        if not isinstance(rel, str) or not isinstance(digest, str) or rel in files:
            raise ValueError("O manifesto contém arquivos inválidos.")
        files[rel] = digest
    if not files:
        raise ValueError("O backup não contém arquivos.")
    return Backup(backup.resolve(), str(meta.get("operation", "importação")), files)


def list_backups(workspace: Path, project: Path) -> list[Backup]:
    backups = []
    project = project.resolve()
    identity = rpgm_backup_identity(project)
    for path in (workspace / "backups").glob("rpgm_*"):
        try:
            backups.append(_manifest(workspace, project, path, identity))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    def order(snapshot):
        stamp, suffix = _BACKUP_NAME.fullmatch(snapshot.path.name).groups()
        return stamp, int(suffix or "0")

    return sorted(backups, key=order, reverse=True)


def _local_file(root: Path, relative: str) -> Path:
    path = root / relative
    if (not path.resolve().is_relative_to(root) or path.resolve().relative_to(root).as_posix() != relative
            or not path.is_file() or path.is_symlink()):
        raise ValueError(f"Arquivo ausente, vinculado ou fora da pasta esperada: {relative}")
    return path


def restore_backup(workspace: Path, project: Path, backup: Path, selected: list[str]) -> Path:
    project = project.resolve()
    snapshot = _manifest(workspace, project, backup, rpgm_backup_identity(project))
    if not selected or len(set(selected)) != len(selected) or not set(selected) <= snapshot.files.keys():
        raise ValueError("Selecione arquivos válidos deste backup.")
    version = core.detectar_versao_rpgm(project)
    legacy = version in rgss.FORMATS
    data = rgss.data_dir(project, version) if legacy else core.resolve_rpgm_data_dir(project)
    if data is None:
        raise ValueError("A pasta de dados RPG Maker não foi encontrada.")
    runtime = None if legacy else core.resolve_rpgm_runtime_root(project)
    plugin_paths = (runtime / "js/plugins.js", runtime / "js/plugins" / core.OVERLAY_PLUGIN_FILENAME) if runtime else ()
    if runtime:
        plugin_paths += tuple(runtime / name for name in core.rpgm_display.display_files())
    staged, committed = [], []
    safety = None
    try:
        for relative in selected:
            dst = _local_file(project, relative)
            data_json = (dst.is_relative_to(data) and dst.suffix.lower() == ".json"
                         and not {"save", "saves"}.intersection(part.lower() for part in dst.relative_to(data).parts[:-1]))
            allowed = (dst.parent == data and dst.suffix == rgss.FORMATS[version][0] and rgss.supported_file(dst.name, scripts=True)
                       if legacy else data_json or dst in plugin_paths)
            if not allowed:
                raise ValueError(f"O arquivo não faz parte dos dados de tradução: {relative}")
            saved = _local_file(snapshot.path, relative).read_bytes()
            if hashlib.sha256(saved).hexdigest() != snapshot.files[relative]:
                raise ValueError(f"O arquivo do backup foi alterado: {relative}")
            old = dst.read_bytes()
            staged.append((dst, _stage(dst, saved), old))
        safety = create_backup_snapshot("rpgm", project, workspace, [path for path, _, _ in staged],
                                        operation="antes de restaurar")
        for path, _, old in staged:
            if _local_file(project, path.relative_to(project).as_posix()).read_bytes() != old:
                raise ValueError(f"O arquivo mudou durante a restauração: {path.name}")
        for path, temp, old in staged:
            os.replace(temp, path)
            committed.append((path, old))
    except (OSError, ValueError):
        failures = []
        for path, old in reversed(committed):
            temp = None
            try:
                temp = _stage(path, old)
                os.replace(temp, path)
            except OSError:
                failures.append(path.name)
            finally:
                if temp is not None:
                    temp.unlink(missing_ok=True)
        if failures:
            raise OSError(f"Não foi possível desfazer {', '.join(failures)}. Cópia de segurança: {safety}.")
        raise
    finally:
        for _, temp, _ in staged:
            temp.unlink(missing_ok=True)
    return safety
