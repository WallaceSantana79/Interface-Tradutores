from __future__ import annotations

import json
import os
import re
import tempfile
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import renpy_core as core
from .renpy_review import record_history
from .title_policy import GAME_TITLE_STATUS
from .utils import create_backup_snapshot


_QUOTED = re.compile(r'"((?:\\.|[^"\\])*)"')
_CODES = re.compile(r"\[PLACEHOLDER_\d+\]")
_ESCAPES = re.compile(r'\\(?:[nrt\\])')
_SEPARATOR = re.compile(r"(\[[^\]\r\n]+\])([.!?,:;…]+ +| +)(?=[^\W\d_])")
_HEADER = re.compile(r"^=== (ARQUIVO_\d+) ===\n", re.M)
HELPER_NAME = "zz_interface_tradutores_review.rpy"
HELPER = b"# Managed by Interface Tradutores: review mode.\ninit 999 python:\n    config.developer = True\n    config.autoreload = True\n"


@dataclass(frozen=True)
class ReviewRow:
    file: str
    line: int | None
    source: str
    translation: str
    target: Path | None = None
    span: tuple[int, int] = (0, 0)
    txt_line: int | None = None
    protected_source: str = ""
    placeholders: tuple[str, ...] = ()
    block: str = ""
    speaker: str | None = None
    game_title: bool = False


@dataclass(frozen=True)
class ReviewIssue:
    file: str
    reason: str
    row: int | None = None
    blocking: bool = False
    identity: tuple = ()


@dataclass
class ReviewDocument:
    project: Path
    language: str
    txt: Path | None = None
    rows: list[ReviewRow] = field(default_factory=list)
    originals: dict[Path, bytes] = field(default_factory=dict)
    issues: list[ReviewIssue] = field(default_factory=list)
    file_by_key: dict[str, str] = field(default_factory=dict)

    def warnings(self, drafts: dict[int, str] | None = None) -> list[ReviewIssue]:
        drafts = drafts or {}
        return [*self.issues, *(issue for i, row in enumerate(self.rows)
                                for issue in row_issues(row, i, drafts.get(i, row.translation)))]

    def neighbors(self, index: int) -> tuple[int | None, int | None]:
        row = self.rows[index]
        if not row.block or row.block == "strings":
            return None, None

        def neighbor(offset: int) -> int | None:
            other = index + offset
            if 0 <= other < len(self.rows):
                candidate = self.rows[other]
                if candidate.file == row.file and candidate.block and candidate.block != "strings":
                    return other
            return None

        return neighbor(-1), neighbor(1)


def _text(raw: bytes) -> str:
    return raw.decode("utf-8-sig")


def _raw(text: str, previous: bytes) -> bytes:
    return text.encode("utf-8-sig" if previous.startswith(b"\xef\xbb\xbf") else "utf-8")


def _safe(path: Path, root: Path) -> Path:
    if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
        raise ValueError(f"Caminho fora da pasta permitida: {path}")
    return path.resolve()


def _located(
    content: str, file: str, path: Path, language: str,
    titles: frozenset[str] = frozenset(), title_candidates: frozenset[str] = frozenset(),
) -> list[ReviewRow]:
    lines = content.splitlines(keepends=True)
    offsets = []
    position = 0
    for line in lines:
        offsets.append(position)
        position += len(line)
    result = []
    block = ""
    dialogue_candidates = []

    def finish_block():
        # Multiple statements can be legitimate translations, but a generated
        # comment does not tell us how to map such a block unambiguously.
        if len(dialogue_candidates) > 1:
            for row_index in dialogue_candidates:
                row = result[row_index]
                result[row_index] = replace(row, target=None, span=(0, 0))
        dialogue_candidates.clear()

    for index, line in enumerate(lines):
        trimmed = line.strip()
        if trimmed and not line[0].isspace() and not trimmed.startswith("#"):
            finish_block()
            header = core._TRANSLATE_BLOCK.fullmatch(trimmed)
            block = header[2] if header and header[1] == language and header[2] not in {"python", "style"} else ""
            continue
        if not block:
            continue
        old = block == "strings" and trimmed.startswith("old ")
        comment = block != "strings" and trimmed.startswith("#") and not re.match(r"#\s*voice\b", trimmed)
        if not (old or comment):
            continue
        original = list(_QUOTED.finditer(line))
        if not original:
            continue
        next_index = index + 1
        while next_index < len(lines) and (
            not lines[next_index].strip() or re.match(r"\s*(?:#\s*)?voice\s", lines[next_index])
        ):
            next_index += 1
        translated = list(_QUOTED.finditer(lines[next_index])) if next_index < len(lines) else []
        prefix = line[:original[0].start()].strip().removeprefix("#").strip()
        actual = lines[next_index][:translated[0].start()].strip() if translated else ""
        indent = len(line) - len(line.lstrip())
        aligned = bool(translated) and len(lines[next_index]) - len(lines[next_index].lstrip()) == indent
        speaker = core.dialogue_speaker(prefix) if not old else None
        dialogue = re.fullmatch(r"(?:[\w.]+(?:\s+@?[\w.]+)*)?", prefix) and prefix.split(" ", 1)[0] not in {
            "show", "hide", "scene", "jump", "call", "return", "python", "play", "queue", "stop", "image", "define", "default",
        }
        tail = lines[next_index][translated[0].end():].strip() if translated else ""
        safe_tail = not tail or bool(re.fullmatch(r'(?:with\s+[\w.]+|id\s+[\w.]+)(?:\s+#.*)?|#.*', tail))
        following = next_index + 1
        while following < len(lines) and (not lines[following].strip()
                                         or not lines[following].startswith((" ", "\t")) and lines[following].startswith("#")):
            following += 1
        editable = (aligned and safe_tail and len(original) == len(translated) == 1
                    and (actual == "new" if old else bool(dialogue) and actual == prefix)
                    and (old or following >= len(lines)
                         or not (lines[following][:indent].isspace()
                                 and not lines[following].lstrip().startswith("#")
                                 and _QUOTED.search(lines[following]))))
        for item, match in enumerate(original):
            source = match[1]
            protected, tags = core.proteger_placeholders(source)
            candidate = translated[item] if aligned and item < len(translated) else None
            game_title = old and len(original) == 1 and core._is_game_title_string(path, source, titles, title_candidates)
            writable = editable and not game_title and bool(source.strip())
            span = tuple(offsets[next_index] + i for i in candidate.span(1)) if writable and candidate else (0, 0)
            result.append(ReviewRow(file, next_index + 1 if candidate else None, source, candidate[1] if candidate else "",
                                    path if writable else None, span, protected_source=protected, placeholders=tuple(tags),
                                    block=block, speaker=speaker if aligned and actual == prefix and len(original) == 1 else None,
                                    game_title=game_title))
            if not old and candidate:
                dialogue_candidates.append(len(result) - 1)
    finish_block()
    return result


def load_game(project: Path, language: str) -> ReviewDocument:
    project = project.resolve()
    folder = core.resolve_renpy_portuguese_dir(project, language)
    if folder is None:
        raise ValueError(f"Não encontrei os arquivos .rpy de tradução do idioma {language}.")
    folder = _safe(folder, project)
    doc = ReviewDocument(project, language)
    titles, title_candidates = core._game_title_values(project), core._game_title_candidates(project)
    for file in sorted(folder.rglob("*.rpy")):
        path = _safe(file, folder)
        if path in doc.originals or not path.is_file():
            continue
        raw = path.read_bytes()
        doc.originals[path] = raw
        doc.rows.extend(_located(_text(raw), path.relative_to(project).as_posix(), path, language, titles, title_candidates))
    return doc


def _txt_slots(content: str) -> dict[str, list[tuple[int, int]]]:
    headers = list(_HEADER.finditer(content))
    if not headers and not content.strip():
        return {}
    if not headers or content[:headers[0].start()].strip():
        raise ValueError("O TXT não começa com um cabeçalho Ren'Py válido.")
    result = {}
    for i, header in enumerate(headers):
        key = header[1]
        if key in result:
            raise ValueError(f"Cabeçalho duplicado no TXT: {key}")
        end = headers[i + 1].start() if i + 1 < len(headers) else len(content)
        parts = content[header.end():end].split("\n\n")
        parts[-1] = parts[-1].removesuffix("\n")
        while parts and not parts[-1].strip():
            parts.pop()
        pos = header.end()
        slots = []
        for item in parts:
            slots.append((pos, pos + len(item)))
            pos += len(item) + 2
        result[key] = slots
    return result


def load_txt(project: Path, language: str, workspace: Path, txt: Path) -> ReviewDocument:
    project, txt = project.resolve(), txt.resolve()
    doc = ReviewDocument(project, language, txt)
    raw = txt.read_bytes()
    doc.originals[txt] = raw
    content = _text(raw)
    # Normalize for the importer's delimiter rules, while keeping real offsets.
    chunks = re.split(r"(\r\n|\r)", content)
    norm = "".join("\n" if i % 2 else part for i, part in enumerate(chunks))
    offsets = [0]
    for match in re.finditer(r"\r\n|.", content, re.S):
        offsets.append(match.end())
    slots = _txt_slots(norm)
    map_path = workspace / core.MAP_FILENAME
    doc.originals[map_path] = map_path.read_bytes()
    mapping = json.loads(doc.originals[map_path].decode("utf-8-sig"))
    doc.file_by_key = mapping
    original_path = workspace / core.TRANSLATIONS_FILENAME
    export_path = workspace / core.EXPORT_PLAN_FILENAME
    for metadata in (export_path, workspace / core.PLACEHOLDERS_FILENAME, original_path):
        if metadata.is_file() and metadata.resolve() != txt:
            doc.originals[metadata] = metadata.read_bytes()
    plan = core._load_export_plan(workspace)
    if (workspace / core.EXPORT_PLAN_FILENAME).exists() and plan is None:
        raise ValueError("O plano da exportação é inválido.")
    if plan and plan.get("game_key") != core._memory_game_key(project):
        raise ValueError("O plano da exportação pertence a outro projeto.")
    entries = {entry["key"]: entry for entry in plan["files"]} if plan else {}
    if slots.keys() - mapping.keys() or (plan and entries.keys() != mapping.keys()):
        raise ValueError("O TXT e o mapa da exportação são incompatíveis.")
    folder = core.resolve_renpy_portuguese_dir(project, language)
    if folder is None:
        raise ValueError("A pasta de tradução da exportação não existe.")
    folder = _safe(folder, project)
    if original_path.is_file() and original_path.resolve() != txt:
        reference = core.carregar_traducoes_global(original_path)
    else:
        reference = None
    line_starts = [pos + 1 for pos, char in enumerate(norm) if char == "\n"]
    titles, title_candidates = core._game_title_values(project), core._game_title_candidates(project)
    for key, file in mapping.items():
        path = _safe(project / file, folder)
        if path.suffix.lower() != ".rpy":
            raise ValueError(f"Arquivo .rpy inválido: {file}")
        blob = path.read_bytes()
        doc.originals[path] = blob
        title_slots: set[int] = set()
        located = _located(_text(blob), file, path, language)
        sources, tags, speakers = core._extract_text_slots(
            path, title_slots=title_slots, titles=titles, title_candidates=title_candidates,
        )
        items = entries[key]["items"] if plan else [
            {"status": "new" if source else "skip", "source": source, "placeholders": ph}
            for source, ph in zip(sources, tags, strict=True)
        ]
        if plan and (entries[key]["relpath"] != file or [item["source"] for item in items] != sources
                     or [item["placeholders"] for item in items] != tags
                     or any("speaker" in item and item["speaker"] != speaker
                            for item, speaker in zip(items, speakers))):
            raise ValueError(f"O .rpy mudou desde a exportação ou pertence a outra versão: {file}")
        visible_sources = [item["source"] for item in items if item["status"] == "new"] if plan else sources
        if reference is not None:
            actual = reference.get(key, [])
            if [*actual, *core._legacy_spacing_tail(visible_sources, len(actual))] != visible_sources:
                raise ValueError(f"As falas de {file} não correspondem ao TXT original desta exportação.")
        segments = slots.get(key, [])
        expected = sum(item["status"] == "new" for item in items) if plan else len(items)
        tail = core._legacy_spacing_tail(visible_sources, len(segments)) if plan else []
        complete = len(segments) + len(tail) == expected
        if not complete:
            doc.issues.append(ReviewIssue(file, f"{len(segments)} entradas no TXT; {expected} esperada(s).", blocking=True))
        located_index = 0
        sequence_ok = [row.protected_source for row in located] == [text for text in sources if text]
        cursor = 0
        for index, item in enumerate(items):
            kind, protected, ph = item["status"], item["source"], tuple(item["placeholders"])
            if kind == "skip":
                cursor += int(not plan)
                if protected:
                    located_index += 1
                continue
            original = core.restaurar_placeholders(protected, ph)
            # Use line numbers only when the whole source sequence matches.
            row = located[located_index] if located_index < len(located) else None
            located_index += 1
            row = row if sequence_ok and row and row.source == original else None
            line = row.line if row else None
            span = (0, 0)
            target = None
            txt_line = None
            game_title = kind == GAME_TITLE_STATUS or index in title_slots
            if game_title:
                cursor += int(kind == "new")
                doc.rows.append(ReviewRow(file, line, original, original, protected_source=protected,
                                          placeholders=ph, block="strings", game_title=True))
                continue
            if plan and not protected.strip():
                cursor += int(kind == "new")
                continue
            value = item.get("translation", "") if kind == "memory" else ""
            if core._invalid_plan_memory(item):
                value = protected
                reason = core.MEMORY_FALLBACK_NOTICE
                doc.issues.append(ReviewIssue(file, reason, len(doc.rows), identity=(file, len(doc.rows), reason, protected)))
            if kind != "memory":
                if complete and cursor < len(segments):
                    a, b = segments[cursor]
                    span = (offsets[a], offsets[b])
                    value = norm[a:b]
                    target = txt
                    txt_line = bisect_right(line_starts, a) + 1
                cursor += 1
            value = core._repair_translation_text(protected, value)
            doc.rows.append(ReviewRow(file, line, original, core.restaurar_placeholders(value, ph), target,
                                      span, txt_line, protected, ph, row.block if row else "", row.speaker if row else None))
    return doc


def _protect(row: ReviewRow, text: str) -> str:
    expected = Counter(_CODES.findall(row.protected_source))
    replacements = {}
    for code in expected:
        restored = core.restaurar_placeholders(code, row.placeholders)
        if restored == code:
            raise ValueError("Marcador sem valor na exportação.")
        replacements.setdefault(restored, []).extend([code] * expected[code])
    if not replacements:
        return text
    pattern = re.compile("|".join(re.escape(key) for key in sorted(replacements, key=len, reverse=True)))
    return pattern.sub(lambda match: replacements[match[0]].pop(0) if replacements[match[0]] else match[0], text)


def validate_edit(row: ReviewRow, text: str) -> str:
    if not text.strip() or any(ord(char) < 32 or char in "\x7f\x85\u2028\u2029" for char in text):
        raise ValueError("Informe uma fala em uma única linha; use \\n para quebras no jogo.")
    if "=== " in text or _CODES.search(text):
        raise ValueError("A fala contém um cabeçalho ou marcador interno de exportação.")
    protected = _protect(row, text)
    found, _ = core.proteger_placeholders(protected)
    if Counter(_CODES.findall(found)) != Counter(_CODES.findall(row.protected_source)) or found != protected:
        raise ValueError("Preserve as variáveis, tags e referências da fala original.")
    if Counter(_ESCAPES.findall(row.source)) != Counter(_ESCAPES.findall(text)):
        raise ValueError("Preserve os escapes técnicos da fala original.")
    core._validate_translation_fragment(protected, row.placeholders)
    return core._escape_renpy_inner_quotes(protected)


def row_issues(row: ReviewRow, index: int, text: str) -> list[ReviewIssue]:
    if row.game_title:
        return []
    reasons: list[tuple[str, bool]] = []
    source = row.source.strip()
    value = text.strip()
    if value:
        try:
            validate_edit(row, text)
        except ValueError as exc:
            reasons.append((str(exc), row.txt_line is not None))
    elif source:
        reasons.append(("Tradução vazia.", row.txt_line is not None))
    visible_source = _CODES.sub("", row.protected_source or source)
    visible_source = _ESCAPES.sub("", visible_source)
    if (len(source) >= 20 and source.casefold() == value.casefold()
            and any(char.isalpha() for char in visible_source)
            and not (row.block == "strings" and core.preserves_date(row.file, row.protected_source, row.placeholders))):
        reasons.append(("Texto igual ao original.", False))
    if len(source) >= 20 and len(value) > len(source) + 10 and value.casefold().endswith(source.casefold()):
        reasons.append(("Possível original repetido no final.", False))
    if len(source) >= 20 and len(value) > 4 * len(source):
        reasons.append(("Tradução muito mais longa.", False))
    if core._escape_renpy_inner_quotes(text) != text:
        reasons.append(("Aspas internas serão escapadas; confira o contexto.", False))
    for token, separator in _SEPARATOR.findall(row.source):
        if token in text and (re.search(re.escape(token) + r"(?=[^\W\d_])", text)
                              or (separator.strip() and token + separator not in text)):
            reasons.append(("Confira a pontuação e o espaço junto ao marcador.", False))
            break
    return [ReviewIssue(row.file, reason, index, blocking, (row.file, index, reason, text))
            for reason, blocking in reasons]


def _stage(path: Path, data: bytes) -> Path:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".review-", suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
        except OSError:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    return temp


def save_review(doc: ReviewDocument, drafts: dict[int, str], workspace: Path, update_memory: bool = False) -> list[str]:
    changes: dict[Path, list[tuple[tuple[int, int], str]]] = {}
    normalized = {}
    for index, text in drafts.items():
        row = doc.rows[index]
        if row.target is None:
            raise ValueError("A fala selecionada não pode ser editada com segurança.")
        protected = validate_edit(row, text)
        normalized[index] = protected
        replacement = protected if doc.txt else core.restaurar_placeholders(protected, row.placeholders)
        changes.setdefault(row.target, []).append((row.span, replacement))
    if not changes:
        return []
    if doc.txt and any(issue.blocking for issue in doc.issues):
        raise ValueError("Corrija a estrutura do TXT original antes de salvar a revisão.")
    if doc.txt and doc.txt.name == core.TRANSLATIONS_FILENAME and any(doc.txt.parent.glob(f"{doc.txt.stem}*.checkpoint.json")):
        raise ValueError("Este é o TXT original com progresso salvo. Selecione uma cópia para revisar sem invalidar o checkpoint.")
    for path in (doc.originals if doc.txt else changes):
        _safe(path, path.parent if doc.txt else doc.project)
        if path.read_bytes() != doc.originals[path]:
            raise ValueError(f"{path.name} foi alterado fora do app. O rascunho foi mantido.")
    staged = {}
    backup = None
    written = []
    try:
        for path, swaps in changes.items():
            content = _text(doc.originals[path])
            for (a, b), value in sorted(swaps, reverse=True):
                content = content[:a] + value + content[b:]
            if doc.txt and {k: len(v) for k, v in _txt_slots(content.replace("\r\n", "\n").replace("\r", "\n")).items()} != {
                k: len(v) for k, v in _txt_slots(_text(doc.originals[path]).replace("\r\n", "\n").replace("\r", "\n")).items()
            }:
                raise ValueError("A revisão alterou a estrutura dos blocos do TXT.")
            staged[path] = _stage(path, _raw(content, doc.originals[path]))
        if not doc.txt:
            backup = create_backup_snapshot("renpy", doc.project, workspace, list(changes))
        for path, temp in staged.items():
            if path.read_bytes() != doc.originals[path]:
                raise ValueError(f"{path.name} mudou enquanto a revisão era salva.")
            os.replace(temp, path)
            written.append(path)
    except (ValueError, OSError) as exc:
        for path in reversed(written):
            rollback = _stage(path, doc.originals[path])
            try:
                os.replace(rollback, path)
            except OSError as error:
                raise OSError(f"Não foi possível desfazer a gravação. Backup: {backup}") from error
            finally:
                rollback.unlink(missing_ok=True)
        raise exc
    finally:
        for temp in staged.values():
            temp.unlink(missing_ok=True)
    if doc.txt:
        return []
    notices = [f"Backup: {backup}"]
    if update_memory:
        try:
            notices += _update_memory(doc, normalized)
        except (ValueError, OSError) as exc:
            notices.append(f"Correção salva no jogo; memória não atualizada: {exc}")
    try:
        record_history(workspace, doc.project, "revisão", {"backup": str(backup), "changed": len(normalized)})
    except OSError as exc:
        notices.append(f"Não foi possível registrar o histórico: {exc}")
    return notices


def _update_memory(doc: ReviewDocument, normalized: dict[int, str]) -> list[str]:
    conflict = core.translation_memory_identity_conflict(doc.project)
    if conflict:
        return ["Possível conflito de identidade: a memória não foi alterada."]
    groups: dict[tuple[str, str | None, bool], list[tuple[ReviewRow, str]]] = {}
    unresolved = 0
    for index, new in normalized.items():
        row = doc.rows[index]
        if row.speaker is None and row.block != "strings":
            unresolved += 1
            continue
        ui_label = row.block == "strings" and not row.placeholders and core.menu_label(row.file, row.protected_source) is not None
        groups.setdefault((row.protected_source, row.speaker, ui_label), []).append((row, new))
    memory = core._load_translation_memory(doc.project)
    entries = memory["entries"]
    skipped = updated = 0
    now = core._utc_now_iso()
    for (source, speaker, ui_label), edits in groups.items():
        row, value = edits[0]
        source_hash = core._source_hash(source, ui_label=ui_label)
        variants = {} if ui_label else core._speaker_variants(memory, source_hash)
        old = variants.get(speaker) if speaker else entries.get(source_hash)
        if (not speaker and variants) or len({(new, item.placeholders) for item, new in edits}) != 1 or (
                old and (not isinstance(old, dict) or old.get("source") != source
                or (speaker and old.get("placeholders") != list(row.placeholders))
                or not any(old.get("translation") == _protect(item, item.translation) for item, _ in edits))):
            skipped += 1
            continue
        entry = {
            **(old or {}), "source": source, "translation": value, "placeholders": list(row.placeholders),
            "last_relpath": row.file, "use_count": (old or {}).get("use_count", 0),
            "created_at": (old or {}).get("created_at", now), "updated_at": now,
        }
        if speaker:
            variants[speaker] = entry
            if not isinstance(memory.get("speaker_entries"), dict):
                memory["speaker_entries"] = {}
            memory["speaker_entries"][source_hash] = variants
        else:
            entries[source_hash] = entry
        updated += 1
    if updated:
        memory.setdefault("project_identity", core._project_identity(doc.project))
        memory.setdefault("created_at", now)
        memory["updated_at"] = now
        core._save_translation_memory(doc.project, memory)
    notice = f"Memória atualizada: {updated} fala(s); {skipped} conflito(s) preservado(s)."
    if unresolved:
        notice += f" {unresolved} fala(s) sem personagem identificado foram salvas só no jogo."
    return [notice]


def review_helper_state(project: Path) -> str:
    game = _safe(project / "game", project)
    target = game / HELPER_NAME
    if target.is_symlink() or target.exists() and not target.is_file():
        return "external"
    if target.is_file():
        return "on" if target.read_bytes() == HELPER else "external"
    compiled = target.with_suffix(".rpyc")
    return "external" if compiled.exists() or compiled.is_symlink() else "off"


def set_review_helper(project: Path, enabled: bool) -> None:
    target = _safe(project / "game", project) / HELPER_NAME
    state = review_helper_state(project)
    if state == "external":
        raise ValueError("Já existe um auxiliar não gerenciado. O app não vai sobrescrevê-lo ou removê-lo.")
    if enabled and state == "off":
        with target.open("xb") as stream:
            stream.write(HELPER)
    elif not enabled and state == "on":
        compiled = target.with_suffix(".rpyc")
        if compiled.is_symlink():
            raise ValueError("O compilado do auxiliar é um link externo.")
        compiled.unlink(missing_ok=True)
        target.unlink()
