from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .renpy_core import MAP_FILENAME, _build_full_translations_from_plan, _load_export_plan, _memory_game_key, _validate_translation_fragment, carregar_traducoes_global, extrair_textos
from .title_policy import GAME_TITLE_STATUS
from .utils import create_backup_snapshot


def record_history(workspace: Path, project: Path, operation: str, report: dict) -> None:
    directory = workspace / "history"
    directory.mkdir(parents=True, exist_ok=True)
    entry = {"time": datetime.now(timezone.utc).isoformat(), "project": str(project.resolve()), "game_key": _memory_game_key(project), "operation": operation, "report": report}
    with (directory / "renpy.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, ensure_ascii=False) + "\n")


def list_history(workspace: Path, project: Path) -> list[dict]:
    history = workspace / "history" / "renpy.jsonl"
    if not history.is_file():
        return []
    entries = []
    with history.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                item = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(item, dict) and item.get("game_key") == _memory_game_key(project):
                entries.append(item)
    return list(reversed(entries))


def list_backups(workspace: Path, project: Path) -> list[dict]:
    result = []
    for manifest_path in sorted((workspace / "backups").glob("renpy_*/.interface_backup.json"), reverse=True):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if Path(manifest["project"]).resolve() == project.resolve() and isinstance(manifest["files"], list):
                result.append({"path": manifest_path.parent, "files": len(manifest["files"])})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return result


def restore_backup(workspace: Path, project: Path, backup: Path) -> Path:
    project, backup = project.resolve(), backup.resolve()
    if backup.parent != (workspace / "backups").resolve():
        raise ValueError("Backup fora da pasta permitida.")
    data = json.loads((backup / ".interface_backup.json").read_text(encoding="utf-8"))
    if Path(data["project"]).resolve() != project:
        raise ValueError("O backup pertence a outro projeto.")
    items = data.get("files")
    if not isinstance(items, list) or not items:
        raise ValueError("Backup sem arquivos válidos.")
    pairs = []
    seen = set()
    for item in items:
        relative = Path(item["path"])
        source, target = (backup / relative).resolve(), (project / relative).resolve()
        if relative.is_absolute() or ".." in relative.parts or not source.is_relative_to(backup) or not target.is_relative_to(project) or target in seen:
            raise ValueError("Caminho inválido no backup.")
        if not source.is_file() or not target.is_file():
            raise ValueError(f"Arquivo do backup ou do projeto não encontrado: {relative}")
        if hashlib.sha256(source.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError(f"Arquivo de backup alterado: {relative}")
        pairs.append((source, target))
        seen.add(target)
    safety = create_backup_snapshot("renpy", project, workspace, [target for _, target in pairs])
    original_hashes = {target: hashlib.sha256((safety / target.relative_to(project)).read_bytes()).digest() for _, target in pairs}
    staged = []
    restored = []
    try:
        for source, target in pairs:
            with tempfile.NamedTemporaryFile(prefix=".tradutores_restore_", suffix=".tmp", dir=target.parent, delete=False) as stream:
                temp = Path(stream.name)
            staged.append((temp, target))
            shutil.copy2(source, temp)
        for _, target in staged:
            if hashlib.sha256(target.read_bytes()).digest() != original_hashes[target]:
                raise OSError(f"Arquivo alterado durante a restauração: {target}")
        for temp, target in staged:
            os.replace(temp, target)
            restored.append(str(target))
    except OSError as exc:
        raise OSError(f"Falha na restauração: {exc}. Arquivos já restaurados: {', '.join(restored) or 'nenhum'}. Cópia anterior: {safety}") from exc
    finally:
        for temp, _ in staged:
            temp.unlink(missing_ok=True)
    return safety


def review_translations(workspace: Path, translated: Path, project: Path) -> list[dict]:
    plan = _load_export_plan(workspace)
    translations = carregar_traducoes_global(translated)
    if plan:
        if plan.get("game_key") != _memory_game_key(project):
            return []
        translations, _, _ = _build_full_translations_from_plan(plan, translations)
    else:
        mapping = json.loads((workspace / MAP_FILENAME).read_text(encoding="utf-8"))
        files = []
        for key, relpath in mapping.items():
            target = (project / relpath).resolve()
            if not target.is_relative_to(project.resolve()) or not target.is_file():
                continue
            sources, placeholders = extrair_textos(target)
            files.append({"key": key, "relpath": relpath, "items": [{"status": "new" if source else "skip", "source": source, "placeholders": ph} for source, ph in zip(sources, placeholders)]})
        plan = {"files": files}
    findings = []
    for file in plan.get("files", []):
        if not isinstance(file, dict):
            continue
        for index, (item, translation) in enumerate(zip(file.get("items", []), translations.get(file.get("key"), []))):
            if not isinstance(item, dict) or item.get("status") in {"skip", GAME_TITLE_STATUS}:
                continue
            source = str(item.get("source") or "")
            visible_source = re.sub(r"\[PLACEHOLDER_\d+\]", "", source).strip()
            visible_translation = re.sub(r"\[PLACEHOLDER_\d+\]", "", translation).strip()
            reasons = []
            if Counter(re.findall(r"\[PLACEHOLDER_\d+\]", source)) != Counter(re.findall(r"\[PLACEHOLDER_\d+\]", translation)):
                reasons.append("erro: placeholders alterados; a importação será bloqueada")
            if not visible_translation and visible_source:
                reasons.append("tradução aparentemente vazia")
            if len(visible_source) >= 20 and visible_translation.casefold() == visible_source.casefold():
                reasons.append("texto igual ao original")
            if len(visible_source) >= 20 and len(visible_translation) > len(visible_source) + 10 and visible_translation.casefold().endswith(visible_source.casefold()):
                reasons.append("possível original repetido no final")
            if len(visible_source) >= 20 and len(visible_translation) > 4 * len(visible_source):
                reasons.append("tradução muito mais longa")
            try:
                reasons.extend(_validate_translation_fragment(translation, item.get("placeholders", [])))
            except ValueError as exc:
                reasons.append(f"erro de validação: {exc}")
            if reasons:
                findings.append({"file": file.get("relpath", ""), "index": index + 1, "source": source, "translation": translation, "reasons": reasons})
    return findings
