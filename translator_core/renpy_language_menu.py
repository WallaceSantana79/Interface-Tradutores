"""Offer an imported language in simple, explicit Ren'Py screen menus."""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .renpy_editor import _stage
from .utils import create_backup_snapshot


_SCREEN = re.compile(r"^screen\s+([A-Za-z_]\w*)\s*\([^\r\n]*\)\s*:[ \t]*(?:#.*)?$")
_ANY_SCREEN = re.compile(r"^screen\s+([A-Za-z_]\w*)\b")
_BUTTON = re.compile(
    r'^(?P<indent> +)textbutton (?:"[^"\\]*"|\x27[^\x27\\]*\x27)'
    r'(?P<before>(?: +text_font "(?:[^"\\]+)")?) +'
    r'(?P<action>action +(?:Language\((?P<single>None|"\w+"|\x27\w+\x27)\)|'
    r'\[ *Language\((?P<paired>None|"\w+"|\x27\w+\x27)\), *Return\(True\) *\]))'
    r'(?P<props>.*)$'
)
_SELECTED = re.compile(r"\bselected \(_preferences\.language (?:is None|== [\"'][^\"']+[\"'])\)")
_PROPS = re.compile(r"""(?: +(?:style "\w+"|text_font (?:[A-Za-z_]\w*\(\)|"[^"\\]+")|"""
                    r"""selected \(_preferences\.language (?:is None|== ["']\w+["'])\)))* *""")
_BOX = re.compile(r"^ *(hbox|vbox|has vbox) *:$")
_LAYOUT_PROPERTY = re.compile(r"^ *(?:xalign|yalign|spacing|xoffset|yoffset) +[-+.\d]+ *$")


@dataclass(frozen=True)
class MenuPatch:
    path: Path
    original: bytes
    patched: bytes
    screens: tuple[str, ...]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _meaningful(line: str) -> bool:
    return bool(line.strip()) and not line.lstrip().startswith("#")


def _language(match: re.Match) -> str:
    return (match["single"] or match["paired"]).strip("\"'")


def _parent(lines: list[str], start: int, index: int) -> int | None:
    depth = _indent(lines[index])
    return next((i for i in range(index - 1, start - 1, -1)
                 if _meaningful(lines[i]) and _indent(lines[i]) < depth), None)


def _add_button(lines: list[str], start: int, end: int, language: str, caption: str):
    buttons = []
    for index in range(start + 1, end):
        line = lines[index].rstrip("\r\n")
        match = _BUTTON.fullmatch(line)
        if "Language(" in line and _meaningful(line) and (not match or not _PROPS.fullmatch(match["props"])):
            return None
        if match:
            buttons.append((index, match))
    if any(re.search(r"\bLanguage\( *['\"]" + re.escape(language) + r"['\"] *\)", line)
           for line in lines[start + 1:end]):
        return None
    if len({_language(match) for _, match in buttons}) < 2:
        return None
    donors = [(index, match) for index, match in buttons if _language(match) == "None"]
    if len(donors) != 1 or len({bool(match["paired"]) for _, match in buttons}) != 1:
        return None
    donor_index, donor = donors[0]
    donor_parent = _parent(lines, start, donor_index)
    for index, match in reversed(buttons):
        depth = len(match["indent"])
        parent = _parent(lines, start, index)
        rendered = lines[parent].rstrip("\r\n") if parent is not None else ""
        box = _BOX.fullmatch(rendered)
        if not box:
            continue
        if parent != donor_parent and (donor_parent is None or
                _parent(lines, start, parent) != _parent(lines, start, donor_parent)
                or not _BOX.fullmatch(lines[donor_parent].rstrip("\r\n"))):
            continue
        children = [line for line in lines[parent + 1:end]
                    if _meaningful(line)]
        if box[1] == "hbox":
            siblings = []
            for line in children:
                if _indent(line) <= _indent(rendered):
                    break
                if not _LAYOUT_PROPERTY.fullmatch(line.rstrip("\r\n")):
                    siblings.append(line)
            if len(siblings) != 1:
                continue
        next_line = next((line for line in lines[index + 1:end] if _meaningful(line)), "")
        if next_line and _indent(next_line) > depth:
            continue
        action = donor["action"].replace("Language(None)", f'Language("{language}")')
        props = _SELECTED.sub(f'selected (_preferences.language == "{language}")', donor["props"])
        newline = "\r\n" if lines[index].endswith("\r\n") else "\n"
        return index + 1, f'{match["indent"]}textbutton "{caption}" {action}{props}{newline}'
    return None


def find_menu_patches(project: Path, language: str, caption: str | None = None) -> list[MenuPatch]:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", language) or language == "None":
        raise ValueError("O nome interno do idioma Ren'Py não é válido.")
    project = project.resolve()
    game = project / "game"
    translation = game / "tl" / language
    if not translation.is_dir() or not translation.resolve().is_relative_to(game.resolve()) or not (
            any(translation.rglob("*.rpy")) or any(translation.rglob("*.rpyc"))):
        raise ValueError(f"Não há arquivos de tradução em game/tl/{language}.")
    if game.is_symlink() or not game.resolve().is_relative_to(project):
        raise ValueError("A pasta game aponta para fora do projeto.")
    if caption is None:
        caption = "Português" if language.casefold() in {"portuguese", "portugues", "pt", "pt_br", "brazilian_portuguese"} else language
    if not caption.strip() or any(c in caption for c in '\"\\\r\n[]{}'):
        raise ValueError("O rótulo do idioma não é válido.")
    sources, names = [], Counter()
    for root, dirs, files in os.walk(game):
        folder = Path(root)
        dirs[:] = [name for name in dirs if name.casefold() not in {"tl", "cache", "saves"}
                   and (folder / name).resolve().is_relative_to(game)]
        for name in sorted(files):
            path = folder / name
            if path.suffix != ".rpy" or path.is_symlink() or path.stat().st_size > 8 * 1024 * 1024:
                continue
            raw = path.read_bytes()
            try:
                lines = raw.decode("utf-8-sig").splitlines(keepends=True)
            except UnicodeError:
                continue
            screens = []
            for i, line in enumerate(lines):
                if match := _ANY_SCREEN.match(line):
                    names[match[1]] += 1
                    if _SCREEN.fullmatch(line.rstrip("\r\n")):
                        screens.append((i, match[1]))
            if screens:
                sources.append((path, raw, lines, screens))
    patches = []
    for path, raw, lines, screens in sources:
        if any("\t" in line[:len(line) - len(line.lstrip())] for line in lines):
            continue
        edits = []
        for index, screen in screens:
            if names[screen] != 1:
                continue
            end = next((i for i in range(index + 1, len(lines)) if _meaningful(lines[i]) and not _indent(lines[i])), len(lines))
            if edit := _add_button(lines, index, end, language, caption):
                edits.append((*edit, screen))
        if edits:
            for index, line, _ in reversed(edits):
                if not lines[index - 1].endswith(("\n", "\r")):
                    lines[index - 1] += "\n"
                lines.insert(index, line)
            encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
            patches.append(MenuPatch(path, raw, "".join(lines).encode(encoding), tuple(edit[2] for edit in edits)))
    return patches


def apply_menu_patches(project: Path, workspace: Path, patches: list[MenuPatch]) -> Path:
    project = project.resolve()
    if not patches:
        raise ValueError("Nenhum menu compatível encontrado.")
    staged, committed = [], []
    backup = None
    try:
        for patch in patches:
            if (patch.path.is_symlink() or not patch.path.resolve().is_relative_to(project / "game")
                    or patch.path.read_bytes() != patch.original):
                raise ValueError(f"O arquivo {patch.path.name} mudou. Faça uma nova análise.")
            staged.append((patch, _stage(patch.path, patch.patched)))
        backup = create_backup_snapshot("renpy", project, workspace, [patch.path for patch in patches])
        for patch, _ in staged:
            if patch.path.read_bytes() != patch.original:
                raise ValueError(f"O arquivo {patch.path.name} mudou. Faça uma nova análise.")
        for patch, temp in staged:
            os.replace(temp, patch.path)
            committed.append(patch)
    except (OSError, ValueError):
        for patch in reversed(committed):
            temp = _stage(patch.path, patch.original)
            try:
                os.replace(temp, patch.path)
            except OSError as exc:
                raise OSError(f"Falha ao desfazer a edição. Backup: {backup}") from exc
            finally:
                temp.unlink(missing_ok=True)
        raise
    finally:
        for _, temp in staged:
            temp.unlink(missing_ok=True)
    return backup
