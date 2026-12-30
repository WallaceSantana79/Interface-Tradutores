from __future__ import annotations

import hashlib
import json
import os
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from . import rpgm_core as core, rpgm_memory, vxace_core as rgss
from .renpy_editor import ReviewDocument, ReviewIssue, ReviewRow, _raw, _stage
from .utils import create_backup_snapshot


_HEADER = re.compile(r"^=== (ARQUIVO_\d+) ===(?:\r\n|\n|\r|$)", re.M)
_NEWLINE = re.compile(r"\r\n|[\r\n]")


@dataclass(frozen=True)
class RpgmReviewRow(ReviewRow):
    location: str = ""
    ordinal: int | None = None
    reference: tuple[str, tuple[str, ...], str] | None = None
    linked: tuple[int, ...] = ()


@dataclass
class RpgmReviewDocument(ReviewDocument):
    sources: dict[str, tuple[Path, str]] = field(default_factory=dict)
    plugin_schemas: dict = field(default_factory=dict)

    def warnings(self, drafts: dict[int, str] | None = None) -> list[ReviewIssue]:
        drafts = drafts or {}
        return [*self.issues, *(issue for index, row in enumerate(self.rows)
                                for issue in row_issues(row, index, drafts.get(index, row.translation)))]

    def neighbors(self, index: int) -> tuple[int | None, int | None]:
        row = self.rows[index]
        if not row.block:
            return None, None
        return tuple(
            other if 0 <= other < len(self.rows) and self.rows[other].file == row.file
            and self.rows[other].block == row.block else None
            for other in (index - 1, index + 1)
        )


def _slots(content: str) -> dict[str, list[tuple[int, int]]]:
    # Keep exact byte-independent offsets for Windows and Unix line endings.
    if "\r" in content.replace("\r\n", ""):
        raise ValueError("O TXT usa fins de linha CR antigos. Salve como UTF-8 com LF ou CRLF.")
    headers = list(_HEADER.finditer(content))
    if not headers:
        if content.strip():
            raise ValueError("O TXT não contém cabeçalhos RPG Maker válidos.")
        return {}
    if content[:headers[0].start()].strip():
        raise ValueError("Há texto antes do primeiro cabeçalho RPG Maker.")
    result = {}
    for index, header in enumerate(headers):
        key = header[1]
        if key in result:
            raise ValueError(f"Cabeçalho duplicado no TXT: {key}")
        end = headers[index + 1].start() if index + 1 < len(headers) else len(content)
        start = header.end()
        lines = []
        for newline in _NEWLINE.finditer(content, start, end):
            lines.append((start, newline.start()))
            start = newline.end()
        if start < end:
            lines.append((start, end))
        while lines and lines[-1][0] == lines[-1][1]:
            lines.pop()
        result[key] = lines
    return result


def _context(name: str, path: tuple) -> tuple[str, str]:
    name = Path(name).with_suffix(".json").name if Path(name).suffix in rgss.EXTENSIONS else name
    if len(path) == 5 and path[0] == "events" and path[-1] == "list":
        return f"Mapa {int(Path(name).stem[3:])} · Evento {path[1]} · Página {path[3] + 1}", repr(path)
    if name == "CommonEvents.json" and len(path) == 2 and path[-1] == "list":
        return f"Evento comum {path[0]}", repr(path)
    if name == "Troops.json" and len(path) == 4 and path[-1] == "list":
        return f"Tropa {path[0]} · Página {path[2] + 1}", repr(path)
    return (" / ".join(str(part) for part in path), "")


def load_txt(project: Path, _language: str, workspace: Path, txt: Path) -> RpgmReviewDocument:
    project, txt = project.resolve(), txt.resolve()
    doc = RpgmReviewDocument(project, "RPG Maker", txt)
    version = core.detectar_versao_rpgm(project)
    legacy = version in rgss.FORMATS
    plan_name = core.VXACE_PLAN_FILENAME if legacy else core.SAFE_EXPORT_FILENAME
    paths = [workspace / name for name in (plan_name, core.MAP_FILENAME, core.PLACEHOLDERS_FILENAME)]
    for path in (txt, *paths):
        doc.originals[path] = path.read_bytes()
    manifest, mapping = (json.loads(doc.originals[path]) for path in paths[:2])
    if manifest["project"] != str(project) or legacy and (manifest.get("version", "VX Ace") != version or manifest["files"] != mapping):
        raise ValueError("O plano RPG Maker pertence a outro projeto. Exporte novamente.")
    memory = manifest.get("memory")
    blocks = memory["blocks"] if memory is not None else None
    if blocks is not None and blocks.keys() != mapping.keys():
        raise ValueError("O mapa e o plano da memória são incompatíveis.")
    content = doc.originals[txt].decode("utf-8-sig")
    slots = _slots(content)
    if slots.keys() - mapping.keys():
        raise ValueError("O TXT contém blocos de outra exportação RPG Maker.")
    planned_tags = core.carregar_placeholders(paths[2])
    data_dir = rgss.data_dir(project, version) if legacy else core.resolve_rpgm_data_dir(project)
    if data_dir is None:
        raise ValueError("A pasta de dados do RPG Maker não foi encontrada.")
    schemas = None if legacy else core._planned_schemas(data_dir, manifest)
    line_breaks = [match.end() for match in _NEWLINE.finditer(content)]
    doc.file_by_key = mapping
    if blocks is None:
        keys = slots.keys()
    else:
        pending = {key for key, rows in blocks.items() if any(row[3] is None for row in rows)}
        keys = slots.keys() | (blocks.keys() - pending if pending <= slots.keys() else set())
    if not keys:
        raise ValueError("O TXT não tem blocos para revisar. Use a tradução da exportação atual.")
    if keys != mapping.keys():
        doc.issues.append(ReviewIssue("", f"TXT parcial: {len(keys)} de {len(mapping)} arquivo(s) incluído(s)."))
    for key, name in mapping.items():
        if key not in keys:
            continue
        if legacy:
            if Path(name).suffix != rgss.FORMATS[version][0]:
                raise ValueError("O tipo do arquivo não corresponde à versão do jogo.")
            path, original = rgss._read(data_dir, name, scripts=bool(manifest.get("script_labels")))
        else:
            path = core._safe_source_path(project, data_dir, name)
            original = path.read_bytes()
        digest = hashlib.sha256(original).hexdigest()
        if digest != (manifest["hashes"][key] if legacy else manifest["files"][name]):
            raise ValueError(f"{name} mudou desde a exportação. Exporte novamente.")
        doc.sources[name] = (path, digest)
        _, targets = _game_targets(name, original, display_rules=manifest.get("display_rules") is True,
                                   documents=manifest.get("document_reader") is True, schemas=schemas)
        if blocks is None:
            rows = [(t.protected_text, t.placeholders, "", None) for t in targets]
        else:
            rows = blocks[key]
        if len(rows) != len(targets) or any(row[0] != target.protected_text or row[1] != target.placeholders
                                            for row, target in zip(rows, targets)):
            raise ValueError(f"O conteúdo de {name} não corresponde ao plano. Exporte novamente.")
        expected = [row[1] for row in rows if row[3] is None]
        if planned_tags.get(key, []) != expected:
            raise ValueError(f"Os códigos de {name} não correspondem à exportação.")
        segments = slots.get(key, [])
        matched = len(segments) == len(expected)
        if not matched:
            doc.issues.append(ReviewIssue(name, f"{len(segments)} linhas no TXT; {len(expected)} esperadas. "
                                          "Corrija a quantidade fora do editor ou gere outro TXT.", blocking=True))
        cursor = 0
        for row, target in zip(rows, targets):
            source, tags, _, reused = row
            span, number, editable = (0, 0), None, None
            if reused is not None:
                value = reused
            elif matched:
                span = segments[cursor]
                number = bisect_right(line_breaks, span[0]) + 1
                value, editable = content[slice(*span)], txt
                cursor += 1
            else:
                value = ""
            location, group = _context(name, target.context)
            doc.rows.append(RpgmReviewRow(name, None, core.restaurar_placeholders(source, tags), value, editable,
                                          span, number, source, tuple(tags), group, location=location))
    return doc


def validate_edit(row: RpgmReviewRow, text: str) -> None:
    try:
        core.validate_safe_translation(row.protected_source, text)
    except ValueError as exc:
        def explain(match):
            token = match[0]
            index = int(token[13:-1])
            return f"{token} ({row.placeholders[index]!r})" if index < len(row.placeholders) else token
        raise ValueError(core._PLACEHOLDER_TOKEN_RE.sub(explain, str(exc))) from exc


def row_issues(row: RpgmReviewRow, index: int, text: str) -> list[ReviewIssue]:
    if row.target is None and not text:
        return []
    try:
        validate_edit(row, text)
    except ValueError as exc:
        return [ReviewIssue(row.file, str(exc), index, True, (row.file, index, str(exc), text))]
    return []


def save_review(doc: RpgmReviewDocument, drafts: dict[int, str], workspace: Path) -> Path:
    if any(issue.blocking for issue in doc.issues):
        raise ValueError("Corrija a estrutura do TXT antes de salvar.")
    if not drafts:
        return doc.txt
    changes = []
    files = set()
    for index, text in drafts.items():
        row = doc.rows[index]
        if row.target is None:
            raise ValueError("O texto selecionado é somente leitura.")
        validate_edit(row, text)
        changes.append((*row.span, text))
        files.add(row.file)
    for file in files:
        path, digest = doc.sources[file]
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{file} mudou desde a abertura da revisão. O rascunho foi mantido.")
    for path, original in doc.originals.items():
        if path.read_bytes() != original:
            raise ValueError(f"{path.name} mudou fora do editor. O rascunho foi mantido.")
    original = doc.originals[doc.txt]
    content = original.decode("utf-8-sig")
    for start, end, text in sorted(changes, reverse=True):
        content = content[:start] + text + content[end:]
    target = doc.txt
    if target == (workspace / core.TRANSLATIONS_FILENAME).resolve():
        target = target.with_name(f"{target.stem}.revisado-{uuid4().hex[:8]}.txt")
    tmp = _stage(target, _raw(content, original))
    try:
        if doc.txt.read_bytes() != original:
            raise ValueError("O TXT mudou enquanto a revisão era salva. O rascunho foi mantido.")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target


def _digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _reference_path(project: Path, workspace: Path) -> Path:
    return workspace / "review_references" / (_digest(os.path.normcase(str(project.resolve())).encode("utf-8")) + ".json")


def _references(project: Path, workspace: Path) -> dict:
    path = _reference_path(project, workspace)
    try:
        stored = json.loads(path.read_bytes())
        if stored.get("project") == str(project.resolve()) and isinstance(stored.get("files"), dict):
            return stored["files"]
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def _save_references(project: Path, workspace: Path, files: dict) -> None:
    path = _reference_path(project, workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    core._write_rpgm_file(path, json.dumps({"project": str(project.resolve()), "files": files}, ensure_ascii=False))


def _game_targets(name: str, raw: bytes, *, display_rules=True, documents=True, schemas=None):
    if Path(name).suffix in rgss.EXTENSIONS:
        return rgss.review_targets(raw, name)
    if name == core.PLUGIN_LABELS_BLOCK:
        prefix, data, suffix = core._read_plugin_config(raw)
        return (prefix, data, suffix), core._collect_plugin_labels(data, schemas)[0]
    if name in core.rpgm_display.display_files():
        return core._display_plugin_targets(name, raw)
    data = json.loads(raw)
    return data, core._safe_text_targets(data, name, display_rules=display_rules, documents=documents, schemas=schemas)


def _display_files(project: Path, data: Path) -> list[str]:
    result = []
    for name in core.rpgm_display.display_files():
        try:
            core._safe_source_path(project, data, name)
        except (OSError, ValueError):
            continue
        result.append(name)
    return result


def _document_display_ready(project: Path, data: Path) -> bool:
    try:
        reader = core._safe_source_path(project, data, core.rpgm_display.DOCUMENT_PLUGIN)
        return core.rpgm_display.document_display_enabled(reader.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return False


def _reference_rows(name, targets):
    return [[target.protected_text, target.placeholders,
             json.dumps([name, target.context], ensure_ascii=False) if target.context else ""]
            for target in targets]


@dataclass(frozen=True)
class OriginalLink:
    files: tuple[str, ...]
    texts: int
    skipped: tuple[str, ...]


def link_original(project: Path, workspace: Path, original: Path) -> OriginalLink:
    """Recover source text only when recognized slots and surrounding data agree."""
    project, original = project.resolve(), original.resolve()
    version = core.detectar_versao_rpgm(project)
    if version in rgss.FORMATS:
        return _link_rgss_original(project, workspace, original, version)
    data = core.resolve_rpgm_data_dir(project)
    clean = core.resolve_rpgm_data_dir(original)
    if data is None or clean is None:
        raise ValueError("Não encontrei os dados RPG Maker na pasta do projeto ou da referência.")
    if not data.resolve().is_relative_to(project) or not clean.resolve().is_relative_to(original):
        raise ValueError("A pasta de dados aponta para fora da pasta selecionada.")
    if data.resolve() == clean.resolve():
        raise ValueError("Selecione uma cópia diferente do jogo aberto no app.")
    game_version = core.detectar_versao_rpgm(project)
    source_version = core.detectar_versao_rpgm(original)
    if game_version and source_version and game_version.split()[0] != source_version.split()[0]:
        raise ValueError("A referência usa uma versão diferente da engine (MV/MZ).")

    def identity(root, directory):
        path = core._safe_source_path(root, directory, "System.json")
        if path.is_file() and not path.is_symlink():
            system = json.loads(path.read_bytes())
            if not isinstance(system, dict):
                raise ValueError("System.json da referência ou do projeto não é válido.")
            return system
        return {}

    active_system, source_system = identity(project, data), identity(original, clean)
    for key in ("gameTitle", "versionId"):
        if key in active_system and key in source_system and active_system[key] != source_system[key]:
            raise ValueError("O título ou a versão em System.json não corresponde ao jogo atual.")

    references = _references(project, workspace)
    names = [path.name for path in sorted(data.glob("*.json"))]
    if core._plugin_config_path(project, data):
        names.append(core.PLUGIN_LABELS_BLOCK)
    names.extend(_display_files(project, data))
    documents = _document_display_ready(project, data)
    current_schemas = core.rpgm_plugin_schema.Schemas(data)
    source_schemas = core.rpgm_plugin_schema.Schemas(clean)
    matched, skipped = [], []
    texts = 0
    for name in names:
        try:
            current_path = core._safe_source_path(project, data, name)
            if current_path.is_symlink():
                raise ValueError("Arquivo vinculado.")
            current = current_path.read_bytes()
            current_parsed, current_targets = _game_targets(name, current, documents=documents, schemas=current_schemas)
            if not current_targets:
                continue
            source_path = core._safe_source_path(original, clean, name)
            if source_path.is_symlink() or source_path.samefile(current_path):
                raise ValueError("A referência precisa ser uma cópia separada.")
            source_raw = source_path.read_bytes()
            source_parsed, source_targets = _game_targets(name, source_raw, documents=documents, schemas=source_schemas)
            if (len(current_targets) != len(source_targets) or any(
                (before.context, before.choice, before.placeholders) != (after.context, after.choice, after.placeholders)
                for before, after in zip(source_targets, current_targets)
            )):
                raise ValueError("Os textos não possuem as mesmas posições e códigos.")
            rows = _reference_rows(name, source_targets)
            # Compare the non-translatable data with only confirmed text slots masked.
            for target in current_targets + source_targets:
                target.apply("__interface_tradutores_text__")
            if name in core.rpgm_display.display_files():
                reader = name == core.rpgm_display.DOCUMENT_PLUGIN and documents
                current_parsed = core._serialize_display_plugin(current_parsed, current, document_reader=reader)
                source_parsed = core._serialize_display_plugin(source_parsed, source_raw, document_reader=reader)
            elif name == core.PLUGIN_LABELS_BLOCK:
                current_parsed, source_parsed = current_parsed[1], source_parsed[1]
            if current_parsed != source_parsed or current_path.read_bytes() != current:
                raise ValueError("A estrutura não coincide ou o arquivo mudou.")
        except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError):
            skipped.append(name)
            continue
        references[name] = {"sha256": _digest(current), "rows": rows}
        matched.append(name)
        texts += len(rows)
    if matched:
        _save_references(project, workspace, references)
    return OriginalLink(tuple(matched), texts, tuple(skipped))


def _link_rgss_original(project: Path, workspace: Path, original: Path, version: str) -> OriginalLink:
    data = rgss.data_dir(project, version)
    clean = rgss.data_dir(original, version, reference=True)
    if data is None or clean is None or clean.resolve() == data.resolve():
        raise ValueError("Selecione uma cópia limpa ou um backup separado da mesma versão do jogo.")
    references = _references(project, workspace)
    matched, skipped, texts = [], [], 0
    for path in sorted(data.glob("*" + rgss.FORMATS[version][0])):
        name = path.name
        if not rgss.supported_file(name, scripts=True):
            continue
        try:
            _, live = rgss._read(data, name, scripts=True)
            live_edits, live_targets = rgss.review_targets(live, name)
            if not live_targets:
                continue
            clean_path, before = rgss._read(clean, name, scripts=True)
            if path.samefile(clean_path):
                raise ValueError("A referência não pode apontar para o arquivo do jogo.")
            clean_edits, clean_targets = rgss.review_targets(before, name)
            if [(t.context, t.placeholders) for t in live_targets] != [(t.context, t.placeholders) for t in clean_targets]:
                raise ValueError("A estrutura dos textos não coincide.")
            for target in (*live_targets, *clean_targets):
                target.apply("__interface_tradutores_text__")
            if rgss.serialize_review(name, live_edits, live) != rgss.serialize_review(name, clean_edits, before):
                raise ValueError("Os dados fora dos textos não coincidem.")
        except (OSError, ValueError):
            skipped.append(name)
            continue
        references[name] = {"sha256": _digest(live), "rows": _reference_rows(name, clean_targets)}
        matched.append(name)
        texts += len(clean_targets)
    if matched:
        _save_references(project, workspace, references)
    return OriginalLink(tuple(matched), texts, tuple(skipped))


def capture_import_references(project: Path, workspace: Path, files: dict,
                              originals: dict[str, bytes], **target_options) -> None:
    references = _references(project, workspace)
    for name, path in files.items():
        old = originals[name]
        current = path.read_bytes()
        _, old_targets = _game_targets(name, old, **target_options)
        _, current_targets = _game_targets(name, current, **target_options)
        if len(old_targets) != len(current_targets):
            references.pop(name, None)
            continue
        previous = references.get(name, {})
        if previous.get("sha256") == _digest(old):
            rows = previous["rows"]
        else:
            rows = _reference_rows(name, old_targets)
        references[name] = {"sha256": _digest(current), "rows": rows}
    _save_references(project, workspace, references)


def load_game(project: Path, _language: str, workspace: Path) -> RpgmReviewDocument:
    project = project.resolve()
    doc = RpgmReviewDocument(project, "RPG Maker")
    version = core.detectar_versao_rpgm(project)
    legacy = version in rgss.FORMATS
    data_dir = rgss.data_dir(project, version) if legacy else core.resolve_rpgm_data_dir(project)
    if data_dir is None:
        raise ValueError("A pasta de dados do RPG Maker não foi encontrada.")
    references = _references(project, workspace)
    names = ([path.name for path in sorted(data_dir.glob("*" + rgss.FORMATS[version][0])) if rgss.supported_file(path.name, scripts=True)]
             if legacy else [path.name for path in sorted(data_dir.glob("*.json"))])
    if not legacy and core._plugin_config_path(project, data_dir):
        names.append(core.PLUGIN_LABELS_BLOCK)
    if not legacy:
        names.extend(_display_files(project, data_dir))
    documents = not legacy and _document_display_ready(project, data_dir)
    schemas = None if legacy else core.rpgm_plugin_schema.Schemas(data_dir)
    for name in names:
        try:
            if legacy:
                path, blob = rgss._read(data_dir, name, scripts=True)
            else:
                path = core._safe_source_path(project, data_dir, name)
                if path.is_symlink():
                    continue
                blob = path.read_bytes()
            _, targets = _game_targets(name, blob, documents=documents, schemas=schemas)
        except (OSError, ValueError, RecursionError):
            doc.issues.append(ReviewIssue(name, "Arquivo ignorado: formato ou caminho não reconhecido."))
            continue
        if not targets:
            continue
        digest = _digest(blob)
        doc.sources[name] = path, digest
        info = references.get(name, {})
        rows = info.get("rows", []) if info.get("sha256") == digest else []
        groups = {}
        for index, target in enumerate(targets):
            if target.choice:
                groups.setdefault(target.choice, []).append(index + len(doc.rows))
        first = len(doc.rows)
        for index, target in enumerate(targets):
            reference = None
            if len(rows) == len(targets):
                source, tags, context = rows[index]
                reference = source, tuple(tags), context
            original = core.restaurar_placeholders(reference[0], reference[1]) if reference else ""
            location, group = _context(name, target.context)
            linked = tuple(i for i in groups.get(target.choice, ()) if i != first + index)
            doc.rows.append(RpgmReviewRow(
                name, None, original, target.protected_text, path, protected_source=target.protected_text,
                placeholders=tuple(target.placeholders), block=group, location=location, ordinal=index,
                reference=reference, linked=linked,
            ))
    if schemas is not None:
        doc.plugin_schemas = schemas.hashes.copy()
    return doc


def _serialize_game(name, parsed, original):
    if Path(name).suffix in rgss.EXTENSIONS:
        return rgss.serialize_review(name, parsed, original)
    if name in core.rpgm_display.display_files():
        return core._serialize_display_plugin(parsed, original).encode("utf-8")
    if name != core.PLUGIN_LABELS_BLOCK:
        return _raw(json.dumps(parsed, ensure_ascii=False, separators=(",", ":")), original)
    prefix, data, suffix = parsed
    payload = json.dumps(data, ensure_ascii=False, indent=2).replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")
    return (prefix + payload + suffix).encode("utf-8")


def save_game_review(doc: RpgmReviewDocument, drafts: dict[int, str], workspace: Path,
                     *, update_memory: bool = False) -> list[str]:
    if doc.txt is not None:
        raise ValueError("Abra o modo No jogo antes de salvar.")
    changes = dict(drafts)
    for index, value in drafts.items():
        for linked in doc.rows[index].linked:
            if changes.setdefault(linked, value) != value:
                raise ValueError("Uma escolha e seu ramo precisam ter o mesmo texto.")
    by_file = {}
    for index, value in changes.items():
        row = doc.rows[index]
        if row.target is None or row.ordinal is None:
            raise ValueError("O texto selecionado é somente leitura.")
        validate_edit(row, value)
        by_file.setdefault(row.file, []).append((row, value))
    version = core.detectar_versao_rpgm(doc.project)
    legacy = version in rgss.FORMATS
    data_dir = rgss.data_dir(doc.project, version) if legacy else core.resolve_rpgm_data_dir(doc.project)
    if data_dir is None:
        raise ValueError("A pasta de dados do RPG Maker não foi encontrada.")
    staged, committed = [], []
    references = _references(doc.project, workspace)
    documents = not legacy and _document_display_ready(doc.project, data_dir)
    schemas = None if legacy else core._planned_schemas(data_dir, {"plugin_schemas": doc.plugin_schemas})
    backup = None
    try:
        for name, edits in by_file.items():
            path, digest = doc.sources[name]
            if legacy:
                resolved, original = rgss._read(data_dir, name, scripts=True)
            else:
                resolved = core._safe_source_path(doc.project, data_dir, name)
                original = resolved.read_bytes()
            if resolved != path or path.is_symlink():
                raise ValueError(f"O caminho de {name} mudou.")
            if _digest(original) != digest:
                raise ValueError(f"{name} mudou fora do editor. O rascunho foi mantido.")
            parsed, targets = _game_targets(name, original, documents=documents, schemas=schemas)
            for row, value in edits:
                target = targets[row.ordinal]
                if target.protected_text != row.protected_source or tuple(target.placeholders) != row.placeholders:
                    raise ValueError(f"O texto em {name} mudou. Recarregue a revisão.")
                target.apply(core.restaurar_placeholders(value, row.placeholders))
            result = _serialize_game(name, parsed, original)
            _, verified = _game_targets(name, result, documents=documents, schemas=schemas)
            if len(verified) != len(targets):
                raise ValueError(f"A edição mudou a estrutura de {name}. Nenhum arquivo foi gravado.")
            staged.append((name, path, _stage(path, result), original, result))
        if not staged:
            return []
        backup = create_backup_snapshot("rpgm", doc.project, workspace, [item[1] for item in staged],
                                        operation="revisão")
        for _, path, _, original, _ in staged:
            if path.read_bytes() != original:
                raise ValueError(f"{path.name} mudou durante a revisão.")
        for name, path, temp, original, result in staged:
            os.replace(temp, path)
            committed.append((path, original))
            if references.get(name, {}).get("sha256") == _digest(original):
                references[name]["sha256"] = _digest(result)
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        for path, original in reversed(committed):
            temp = _stage(path, original)
            try:
                os.replace(temp, path)
            except OSError as exc:
                raise OSError(f"Não foi possível desfazer a gravação. Backup: {backup}") from exc
            finally:
                temp.unlink(missing_ok=True)
        raise
    finally:
        for _, _, temp, _, _ in staged:
            temp.unlink(missing_ok=True)
    notices = [f"Backup: {backup}"]
    try:
        _save_references(doc.project, workspace, references)
    except OSError as exc:
        notices.append(f"Não foi possível atualizar a referência do original: {exc}")
    if update_memory:
        try:
            path = rpgm_memory.memory_path(doc.project, data_dir)
            saved = rpgm_memory.save_review_edits(path, [
                (row.reference, row.translation, changes[index]) for index, row in enumerate(doc.rows)
                if index in changes and row.reference and row.reference[1] == row.placeholders
            ]) if path else 0
            notices.append(f"Memória atualizada: {saved} de {len(changes)} texto(s) corrigido(s).")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            notices.append(f"Correções salvas no jogo; memória não atualizada: {exc}")
    return notices
