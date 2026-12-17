from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RenpyMod:
    key: str
    label: str
    source: Path
    target: Path


MODS = (
    RenpyMod("urm", "URM", Path("Mod Universal tipo save editor/0x52_URM.rpa"), Path("0x52_URM.rpa")),
    RenpyMod("soft", "Galeria Soft", Path("soft/game/_mods/ZLZK_UGU_soft"), Path("_mods/ZLZK_UGU_soft")),
    RenpyMod("hard", "Galeria Hard", Path("hard/game/_mods/ZLZK_UGU_hard"), Path("_mods/ZLZK_UGU_hard")),
)


def _linked(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _present(path: Path) -> bool:
    return _linked(path) or path.exists()


def renpy_game_folder(project: Path) -> Path:
    root = project.resolve()
    game = root / "game"
    if not (root / "renpy").is_dir() or not game.is_dir() or _linked(game):
        raise ValueError("Selecione a pasta raiz de um jogo Ren'Py com as pastas renpy e game.")
    return game


def _paths(project: Path, mod: RenpyMod) -> tuple[Path, Path]:
    game = renpy_game_folder(project)
    target = game / mod.target
    if _linked(target) or _linked(target.parent):
        raise ValueError("O destino da ferramenta é um link ou uma junção. Nenhum arquivo foi alterado.")
    return target, game / f".interface-tradutores-mod-{mod.key}.json"


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _inventory(path: Path) -> dict[str, str]:
    if _linked(path):
        raise ValueError("A ferramenta contém um link ou uma junção.")
    if path.is_file():
        return {".": _digest(path)}
    if not path.is_dir():
        raise FileNotFoundError(f"Arquivos da ferramenta não encontrados: {path}")
    files = {}
    folders = [path]
    while folders:
        for item in folders.pop().iterdir():
            if _linked(item):
                raise ValueError("A ferramenta contém um link ou uma junção.")
            name = item.relative_to(path).as_posix()
            if item.is_dir():
                folders.append(item)
                files[f"{name}/"] = "directory"
            elif item.is_file():
                files[name] = _digest(item)
            else:
                raise ValueError(f"Arquivo da ferramenta não reconhecido: {item}")
    if not any(not name.endswith("/") for name in files):
        raise ValueError("A pasta da ferramenta está vazia.")
    return files


def mod_state(project: Path, mod: RenpyMod) -> str:
    target, marker = _paths(project, mod)
    if _present(marker) and (_linked(marker) or not marker.is_file()):
        raise ValueError("O registro da ferramenta não é um arquivo local.")
    if marker.is_file():
        return "managed" if _present(target) else "missing"
    return "external" if _present(target) else "off"


def _remove_owned(target: Path, marker: Path) -> None:
    if _linked(marker) or not marker.is_file():
        raise ValueError("A ferramenta não foi instalada pelo app. Remova-a manualmente se desejar.")
    saved = json.loads(marker.read_text(encoding="utf-8"))
    if not isinstance(saved, dict) or not saved or not all(isinstance(v, str) for v in saved.values()):
        raise ValueError("O registro de instalação não é válido. Nenhum arquivo foi removido.")
    if _present(target):
        current = _inventory(target)
        compiled = {f"{name}c" for name in saved if name.endswith(".rpy")}
        if (current.keys() - saved.keys() - compiled) or any(
            digest != saved[name] for name, digest in current.items() if name in saved
        ):
            raise ValueError("A pasta ou arquivo recebeu alterações externas. Nada foi removido para preservar seus arquivos.")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    marker.unlink()
    if target.parent.name == "_mods":
        # Leave the shared directory in place whenever another mod uses it.
        try:
            target.parent.rmdir()
        except OSError:
            pass


def set_mod_enabled(project: Path, tools: Path, mod: RenpyMod, enabled: bool) -> None:
    target, marker = _paths(project, mod)
    if not enabled:
        _remove_owned(target, marker)
        return
    if _present(marker) or _present(target):
        raise FileExistsError("Já existe uma instalação desta ferramenta. O app não vai sobrescrevê-la.")
    if mod.key in ("soft", "hard"):
        other = next(item for item in MODS if item.key in ("soft", "hard") and item.key != mod.key)
        other_target, _ = _paths(project, other)
        if _present(other_target):
            raise ValueError(f"Desligue {other.label} antes de ativar {mod.label}.")
    source = tools / mod.source
    inventory = _inventory(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".interface-tradutores-", dir=target.parent) as tmp:
        staged = Path(tmp) / target.name
        if source.is_dir():
            shutil.copytree(source, staged)
        else:
            shutil.copy2(source, staged)
        if _present(target):
            raise FileExistsError("O destino já existe. O app não vai sobrescrevê-lo.")
        stream = marker.open("x", encoding="utf-8")
        try:
            with stream:
                json.dump(inventory, stream)
            staged.rename(target)
        except OSError:
            marker.unlink()
            raise
