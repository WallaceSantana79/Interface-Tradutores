from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .renpy_core import RenpyTranslationMemoryInfo, translation_memory_root


def memory_root() -> Path:
    return translation_memory_root().with_name("rpgm")


def _timestamp(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).replace(microsecond=0).isoformat()


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def memory_path(project: Path, data_dir: Path) -> Path | None:
    from . import rpgm_core, vxace_core

    version = rpgm_core.detectar_versao_rpgm(project)
    legacy = version in vxace_core.FORMATS
    if legacy:
        title = vxace_core.game_title(project, data_dir)
    else:
        try:
            title = json.loads((data_dir / "System.json").read_bytes()).get("gameTitle")
        except (OSError, ValueError, AttributeError):
            return None
    if not isinstance(title, str):
        return None
    title = " ".join(title.casefold().split())
    if not title or title in {"game", "project", "rpg maker", "untitled"}:
        return None
    root = data_dir.resolve().parent if data_dir.name.casefold() == "data" else project.resolve()
    if root.name.casefold() == "www" or (root.name.casefold() == "files" and rpgm_core._portable_runtime_root(root.parent)):
        root = root.parent
    family = re.sub(r"[^\w]+", "-", root.name.casefold()).strip("-")
    family = re.sub(r"[-_](?:v(?:er(?:sion)?)?[-_]?)?\d+(?:[-_.]\d+)+(?:[a-z]+)?(?:[-_].*)?$", "", family)
    family = re.sub(r"[-_](?:pc|win|windows|linux|mac|osx)$", "", family)
    label = re.sub(r"[^a-z0-9]+", "-", title).strip("-")[:56] or "game"
    identity = [title, family, version] if legacy else [title, family]
    return memory_root() / f"{label}-{_digest(identity)[:16]}.json"


def has_memory(project: Path) -> bool:
    from . import rpgm_core, vxace_core

    version = rpgm_core.detectar_versao_rpgm(project)
    if version in vxace_core.FORMATS:
        data_dir = vxace_core.data_dir(project, version)
        path = memory_path(project, data_dir) if data_dir else None
        return bool(path and path.is_file())
    for data_dir in rpgm_core.rpgm_data_candidates(project):
        if (data_dir / "System.json").is_file():
            path = memory_path(project, data_dir)
            return bool(path and path.is_file())
    return False


def list_memories(*, root: Path | None = None) -> list[RenpyTranslationMemoryInfo]:
    root = (root or memory_root()).resolve()
    result = []
    for path in sorted(root.glob("*.json"), key=lambda path: path.name.casefold()):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        name = path.stem.rsplit("-", 1)[0].replace("-", " ").title()
        size = stat.st_size
        created = _timestamp(stat.st_birthtime if hasattr(stat, "st_birthtime") else stat.st_mtime)
        updated = _timestamp(stat.st_mtime)
        try:
            payload = _read_payload(path)
            name = str(payload.get("title") or name)
            created = str(payload.get("created_at") or created)
            updated = str(payload.get("updated_at") or updated)
            count = len(payload["entries"])
            valid = True
        except (OSError, ValueError, RecursionError):
            count, valid = 0, False
        result.append(RenpyTranslationMemoryInfo(path, name, count, created, updated, size, valid))
    return result


def _managed_path(path: Path, *, root: Path | None = None) -> Path:
    root = (root or memory_root()).resolve()
    resolved = path.resolve()
    if path.is_symlink() or resolved.parent != root or resolved.suffix.lower() != ".json":
        raise ValueError("A memória selecionada não pertence à pasta oficial da engine.")
    if not resolved.is_file():
        raise FileNotFoundError(f"Memória não encontrada: {resolved}")
    return resolved


def backup_memory(path: Path, destination: str | Path, *, root: Path | None = None) -> Path:
    source = _managed_path(path, root=root)
    target = Path(destination)
    if target.suffix.lower() != ".json":
        target = target.with_suffix(".json")
    if target.resolve().parent in tuple(memory_root().resolve().with_name(engine) for engine in ("renpy", "rpgm", "godot")):
        raise ValueError("Escolha uma pasta fora das memórias do aplicativo para salvar a cópia.")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return target


def delete_memory(path: Path, *, root: Path | None = None) -> None:
    _managed_path(path, root=root).unlink()


def _read_payload(path: Path) -> dict:
    payload = json.loads(path.read_bytes())
    if not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(payload.get("entries"), dict):
        raise ValueError("Formato de memória inválido.")
    return payload


def load_memory(path: Path) -> dict:
    return _read_payload(path)["entries"] if path.exists() else {}


def source_key(source: str, placeholders: list[str]) -> str:
    return _digest([source, placeholders])


def match(memory: dict, source: str, placeholders: list[str], context: str, unique: dict[str, str | None]) -> str | None:
    key = source_key(source, placeholders)
    entry = memory.get(key)
    if not isinstance(entry, dict) or entry.get("source") != source or entry.get("placeholders") != placeholders:
        return None
    contexts = entry.get("contexts")
    if not isinstance(contexts, dict):
        return None
    if key not in unique:
        distinct = {value for values in contexts.values() if isinstance(values, list)
                    for value in values if isinstance(value, str)}
        unique[key] = next(iter(distinct)) if len(distinct) == 1 else None
    if unique[key] is not None:
        return unique[key]
    values = contexts.get(context) if context else None
    if isinstance(values, list) and len(values) == 1 and isinstance(values[0], str):
        return values[0]
    return None


def update_memory(path: Path, blocks: dict, applied: dict[str, list[str]], *, title: str = "") -> int:
    payload = _read_payload(path) if path.exists() else {"version": 1, "entries": {}}
    memory = payload["entries"]
    count = 0
    for key, translations in applied.items():
        for row, translation in zip(blocks[key], translations, strict=True):
            source, tags, context, reused = row
            if reused is not None or source == translation or not translation.strip():
                continue
            entry = memory.setdefault(source_key(source, tags), {"source": source, "placeholders": tags, "contexts": {}})
            variants = entry["contexts"].setdefault(context, [])
            if translation not in variants:
                variants.append(translation)
                count += 1
    if count == 0:
        return 0
    _write_payload(path, payload, title)
    return count


def save_review_edits(path: Path, edits: list) -> int:
    payload = _read_payload(path) if path.exists() else {"version": 1, "entries": {}}
    groups = {}
    for (source, tags, context), previous, edited in edits:
        groups.setdefault((source, tags, context), set()).add((previous, edited))
    count = 0
    for (source, tags, context), values in groups.items():
        if len(values) != 1:
            continue
        (previous, edited), = values
        if source == edited:
            continue
        stored_tags = list(tags)
        entry = payload["entries"].setdefault(source_key(source, stored_tags),
                                              {"source": source, "placeholders": stored_tags, "contexts": {}})
        variants = entry["contexts"].get(context, [])
        if variants and variants != [previous] and variants != [edited]:
            continue
        if variants != [edited]:
            entry["contexts"][context] = [edited]
            count += 1
    if count:
        _write_payload(path, payload)
    return count


def _write_payload(path: Path, payload: dict, title: str = "") -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    payload.setdefault("created_at", _timestamp(path.stat().st_mtime) if path.exists() else now)
    payload["updated_at"] = now
    if title:
        payload["title"] = title
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def expand_plan(plan: dict, translated: dict, placeholders: dict) -> tuple[dict, dict]:
    blocks = plan["blocks"]
    needs_text = {key for key, rows in blocks.items() if any(row[3] is None for row in rows)}
    if translated.keys() - blocks.keys():
        raise ValueError("O TXT contém blocos de outra exportação RPG Maker.")
    if not translated and needs_text:
        raise ValueError("O TXT não possui blocos traduzidos válidos.")
    complete = needs_text <= translated.keys()
    expanded, expanded_tags = {}, {}
    for key, rows in blocks.items():
        if key not in translated and (key in needs_text or not complete):
            continue
        visible = translated.get(key, [])
        expected_tags = [row[1] for row in rows if row[3] is None]
        if len(visible) != len(expected_tags) or placeholders.get(key, []) != expected_tags:
            raise ValueError(f"{key}: quantidade de textos ou placeholders não corresponde à exportação RPG Maker.")
        incoming = iter(visible)
        expanded[key] = [next(incoming) if row[3] is None else row[3] for row in rows]
        expanded_tags[key] = [row[1] for row in rows]
    return expanded, expanded_tags
