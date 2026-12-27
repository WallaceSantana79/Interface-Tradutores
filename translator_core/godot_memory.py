"""Godot memories share the JSON storage format, not the RPG Maker identity."""

import re
from pathlib import Path

from . import rpgm_memory as store
from .renpy_core import translation_memory_root


def memory_root() -> Path:
    return translation_memory_root().with_name("godot")


def _family(name: str) -> str:
    name = re.sub(r"[^\w]+", "-", name.casefold()).strip("-")
    return re.sub(r"-(?:v(?:ersion)?-?)?\d+(?:-\d+)+(?:[a-z]+)?(?:-.*)?$", "", name)


def memory_path(project: Path, pack: Path) -> Path | None:
    title = _family(pack.stem)
    family = _family(project.resolve().name)
    if not title or title in {"game", "project", "godot", "untitled"} or not family:
        return None
    return memory_root() / f"{title[:56]}-{store.source_key(title, [family])[:16]}.json"


def has_memory(project: Path) -> bool:
    from .godot_core import find_pack

    try:
        path = memory_path(project, find_pack(project))
        return bool(path and not path.is_symlink() and path.is_file())
    except (OSError, ValueError):
        return False


def load(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError("A memória não pode ser um link simbólico.")
    return store.load_memory(path)


def match(memory: dict, resource: str, row: dict) -> str | None:
    key = store.source_key(row["protected"], row["tokens"])
    entry = memory.get(key)
    if not isinstance(entry, dict) or entry.get("source") != row["protected"] or entry.get("placeholders") != row["tokens"]:
        return None
    contexts = entry.get("contexts")
    values = contexts.get(resource) if isinstance(contexts, dict) else None
    if isinstance(values, list) and len(values) == 1 and isinstance(values[0], str):
        return values[0]
    return None


def update(path: Path, plan: dict, lines: dict, *, title: str) -> int:
    load(path)
    blocks = {key: [(row["protected"], row["tokens"], file["path"], file.get("reused", {}).get(str(i)))
                    for i, row in enumerate(file["rows"])] for key, file in plan["files"].items()}
    count = store.update_memory(path, blocks, lines, title=title)
    edits = [
        ((source, tuple(tags), resource), previous, translated)
        for key, rows in blocks.items()
        for (source, tags, resource, previous), translated in zip(rows, lines[key], strict=True)
        if previous is not None and previous != translated
    ]
    return count + (store.save_review_edits(path, edits) if edits else 0)


def list_memories():
    return store.list_memories(root=memory_root())


def backup_memory(path, destination):
    return store.backup_memory(path, destination, root=memory_root())


def delete_memory(path):
    store.delete_memory(path, root=memory_root())
