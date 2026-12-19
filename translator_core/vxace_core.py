"""RPG Maker RGSS loose project data: XP, VX and VX Ace."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from . import rpgm_core as core, rpgm_memory, rgss_scripts
from .models import JobResult
from .renpy_editor import _stage
from .utils import create_backup_snapshot, ensure_directory
from .vxace_marshal import Reader, Value, replace_strings


_DATABASE = {
    "Actors": ("Actor", ("@name", "@nickname", "@description")),
    "Armors": ("Armor", ("@name", "@description")),
    "Classes": ("Class", ("@name",)),
    "Enemies": ("Enemy", ("@name",)),
    "Items": ("Item", ("@name", "@description")),
    "Skills": ("Skill", ("@name", "@description", "@message1", "@message2")),
    "States": ("State", ("@name", "@message1", "@message2", "@message3", "@message4")),
    "Weapons": ("Weapon", ("@name", "@description")),
}
_HEADER = re.compile(r"^=== (ARQUIVO_\d+) ===$", re.MULTILINE)
NOTICE = "Suporte experimental a dados soltos. Alterações em scripts Ruby são optativas; pacotes fechados e saves ficam intactos."
FORMATS = {"XP": (".rxdata", ".rgssad"), "VX": (".rvdata", ".rgss2a"), "VX Ace": (".rvdata2", ".rgss3a")}
EXTENSIONS = {data: version for version, (data, _) in FORMATS.items()}


def data_dir(project: Path, version: str | None = None, *, reference: bool = False) -> Path | None:
    project = project.resolve()
    root = project.parent if project.name.lower() == "data" else project
    format_info = FORMATS.get(version or core.detectar_versao_rpgm(project))
    if format_info is None:
        return None
    suffix, archive = format_info
    if not root.is_dir() or any(file.is_file() for file in root.glob("*" + archive)):
        return None
    candidates = (project,) if project.name.lower() == "data" else (project / "Data",)
    return next((folder for folder in candidates
                 if not folder.is_symlink() and folder.resolve().is_relative_to(project)
                 and ((folder / ("System" + suffix)).is_file() and not (folder / ("System" + suffix)).is_symlink()
                      or reference and any(supported_file(p.name) and p.suffix == suffix for p in folder.glob("*" + suffix)))), None)


def validation_message(project: Path, version: str | None = None) -> str:
    version = version or core.detectar_versao_rpgm(project) or "VX Ace"
    if data_dir(project, version) is not None:
        return ""
    if version not in FORMATS:
        return "Selecione um projeto XP, VX ou VX Ace com dados soltos."
    suffix, archive = FORMATS[version]
    return (f"{version}: selecione uma cópia de projeto aberta, com Data/System{suffix} e sem pacote {archive}. "
            "O aplicativo não abre nem modifica pacotes fechados.")


def supported_file(name: str, *, scripts: bool = False) -> bool:
    stem, suffix = os.path.splitext(name)
    return (suffix in EXTENSIONS and name == Path(name).name
            and (stem in _DATABASE or stem in ("System", "CommonEvents", "Troops")
                 or scripts and stem == "Scripts" or bool(re.fullmatch(r"Map\d+", stem))))


def _list(value: Value | None):
    return value.data if value and value.kind == b"[" else ()


def _class(value: Value | None, name: str):
    return value is not None and value.kind == b"o" and value.name == f"RPG::{name}"


def _commands(value, xp):
    selections = {}
    rows = []
    commands = _list(value)
    for position, cmd in enumerate(commands):
        if not _class(cmd, "EventCommand"):
            continue
        code = cmd.attrs.get("@code")
        indent = cmd.attrs.get("@indent")
        level = indent.data if indent and indent.kind == b"i" else 0
        params = _list(cmd.attrs.get("@parameters"))
        if not code or code.kind != b"i":
            continue
        if code.data == 404:
            selections.pop(level, None)
        if not params:
            continue
        if code.data in (401, 405) or (xp and code.data == 101 and params[0].kind == b'"'):
            rows.append([params[0], [], -1])
            if code.data == 101 and xp or code.data == 401:
                cursor = position + 1
                after = commands[cursor].attrs.get("@code", Value(b"")).data if cursor < len(commands) else None
                # Only the last line can grow, and only when choices/input do not use the remaining area.
                if after != 401:
                    previous = position
                    while previous > 0 and commands[previous].attrs.get("@code", Value(b"")).data == 401:
                        previous -= 1
                    header = commands[previous].attrs.get("@code", Value(b"")).data
                    occupied = position - previous + int(xp)
                    if (header == 101 and after not in (102, 103, 104) and 0 < occupied < 4
                            and params[0].kind == b'"' and b"\n" not in params[0].data):
                        rows[-1][2] = 5 - occupied
        elif code.data == 102:
            choices = [[option, [], 0] for option in _list(params[0])]
            selections[level] = choices
            rows.extend(choices)
        elif code.data == 402 and len(params) > 1 and params[0].kind == b"i":
            choices = selections.get(level, ())
            index = params[0].data
            if 0 <= index < len(choices):
                choices[index][1].append(params[1])
    yield from rows


def _candidates(root: Value, name: str, version: str):
    xp = version == "XP"
    if name in _DATABASE:
        klass, fields = _DATABASE[name]
        for n, entry in enumerate(_list(root)):
            if _class(entry, klass):
                yield from ((entry.attrs.get(field), (), (n, field), 0) for field in fields)
    elif name == "System" and _class(root, "System"):
        yield root.attrs.get("@currency_unit"), (), ("currency",), 0
        terms = root.attrs.get("@terms")
        if _class(terms, "System::Terms"):
            for field in ("@basic", "@params", "@etypes", "@commands"):
                yield from ((value, (), (field, i), 0) for i, value in enumerate(_list(terms.attrs.get(field))))
        words = root.attrs.get("@words")
        if xp and _class(words, "System::Words"):
            yield from ((value, (), (key,), 0) for key, value in words.attrs.items())
    elif name == "CommonEvents":
        for i, entry in enumerate(_list(root)):
            if _class(entry, "CommonEvent"):
                yield from ((value, mirrors, (i, "list"), budget) for value, mirrors, budget in _commands(entry.attrs.get("@list"), xp))
    elif name == "Troops":
        for i, entry in enumerate(_list(root)):
            if _class(entry, "Troop"):
                for p, page in enumerate(_list(entry.attrs.get("@pages"))):
                    if _class(page, "Troop::Page"):
                        yield from ((value, mirrors, (i, "pages", p, "list"), budget)
                                    for value, mirrors, budget in _commands(page.attrs.get("@list"), xp))
    elif re.fullmatch(r"Map\d+", name) and _class(root, "Map"):
        yield root.attrs.get("@display_name"), (), ("display_name",), 0
        events = root.attrs.get("@events")
        if events and events.kind == b"{":
            for key, event in events.data:
                if _class(event, "Event"):
                    for p, page in enumerate(_list(event.attrs.get("@pages"))):
                        if _class(page, "Event::Page"):
                            yield from ((value, mirrors, ("events", key.data, "pages", p, "list"), budget)
                                        for value, mirrors, budget in _commands(page.attrs.get("@list"), xp))


def _extract(raw: bytes, name: str):
    root = Reader(raw).parse()
    rows, skipped = [], 0
    seen = set()
    version = EXTENSIONS[Path(name).suffix]
    legacy = version != "VX Ace"
    for value, mirrors, context, budget in _candidates(root, Path(name).stem, version):
        if value is None or value.kind != b'"' or not value.data:
            continue
        source = value.text(legacy_utf8=legacy)
        if source is None or any(mirror.text(legacy_utf8=legacy) != source for mirror in mirrors):
            skipped += 1
            continue
        values = (value, *mirrors)
        if len(set(values)) != len(values) or seen.intersection(values):
            skipped += 1
            continue
        if not source.strip():
            continue
        protected, tags = core.proteger_placeholders(source)
        try:
            core.validate_safe_translation(protected, protected)
        except ValueError:
            skipped += 1
            continue
        seen.update(values)
        rows.append((values, protected, tags, context, budget))
    return rows, skipped


def _hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _translated_blocks(path: Path) -> dict[str, list[str]]:
    content = path.read_text(encoding="utf-8-sig")
    blocks: dict[str, list[str]] = {}
    matches = list(_HEADER.finditer(content))
    if not matches or content[:matches[0].start()].strip():
        raise ValueError("O TXT não começa com um cabeçalho RPG Maker válido.")
    for index, header in enumerate(matches):
        key = header[1]
        if key in blocks:
            raise ValueError(f"Bloco duplicado no TXT: {key}.")
        end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
        blocks[key] = content[header.end() + 1:end].rstrip("\n").split("\n")
    return blocks


def _read(folder: Path, name: str, *, scripts: bool = False) -> tuple[Path, bytes]:
    path = folder / name
    if (not supported_file(name, scripts=scripts) or path.is_symlink() or path.resolve().parent != folder.resolve()
            or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024):
        raise ValueError(f"Arquivo RPG Maker ausente, muito grande ou não autorizado: {name}")
    return path, path.read_bytes()


def game_title(project: Path, folder: Path) -> str:
    version = core.detectar_versao_rpgm(project)
    if version not in FORMATS:
        return ""
    try:
        _, raw = _read(folder, "System" + FORMATS[version][0])
        node = Reader(raw).parse().attrs.get("@game_title")
        if node and (title := node.text(legacy_utf8=version != "VX Ace")):
            return title
    except (OSError, ValueError):
        pass
    root = folder.parent
    try:
        with (root / "Game.ini").open("rb") as stream:
            content = stream.read(8192)
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                match = re.search(r"^Title\s*=\s*(.+)$", content.decode(encoding), re.M | re.I)
                return match[1].strip() if match else ""
            except UnicodeError:
                continue
    except OSError:
        pass
    return ""


def review_targets(raw: bytes, name: str):
    if Path(name).stem == "Scripts":
        changes, rows, _, _ = rgss_scripts.edit_targets(raw, xp=Path(name).suffix == ".rxdata")
        targets = []
        for section, key, source, apply in rows:
            protected, tags = core.proteger_placeholders(source)
            try:
                core.validate_safe_translation(protected, protected)
            except ValueError:
                continue
            targets.append(core._TextTarget(protected, tags, apply, (section, key)))
        return changes, targets
    rows, _ = _extract(raw, name)
    replacements = []
    targets = [
        core._TextTarget(source, tags,
                         lambda text, values=values: replacements.extend((value, text) for value in values), context)
        for values, source, tags, context, _ in rows
    ]
    return replacements, targets


def serialize_review(name: str, replacements, raw: bytes) -> bytes:
    if Path(name).stem == "Scripts":
        return rgss_scripts.serialize(raw, replacements)
    return replace_strings(raw, replacements, legacy_utf8=EXTENSIONS[Path(name).suffix] != "VX Ace")


def inspect_scripts(project: Path) -> core.PluginLabelCoverage:
    version = core.detectar_versao_rpgm(project)
    folder = data_dir(project, version)
    if folder is None:
        return core.PluginLabelCoverage()
    try:
        _, raw = _read(folder, "Scripts" + FORMATS[version][0], scripts=True)
        _, _, included, skipped = rgss_scripts.edit_targets(raw, xp=version == "XP")
        return core.PluginLabelCoverage(tuple(included), tuple(skipped))
    except (OSError, ValueError) as exc:
        return core.PluginLabelCoverage(warning=str(exc))


def export(project: Path, workspace: Path, *, use_translation_memory: bool = False, script_labels: bool = False) -> JobResult:
    version = core.detectar_versao_rpgm(project)
    folder = data_dir(project, version)
    if folder is None:
        return JobResult(False, validation_message(project))
    workspace = ensure_directory(workspace)
    script_coverage = inspect_scripts(project)
    sections, placeholders, mapping, hashes, coverage, blocks = [], [], {}, {}, {}, {}
    warnings: list[str] = []
    memory_path = rpgm_memory.memory_path(project, folder) if use_translation_memory else None
    memory, unique = {}, {}
    if memory_path:
        try:
            memory = rpgm_memory.load_memory(memory_path)
        except (OSError, ValueError):
            warnings.append("A memória RPG Maker não pôde ser lida e foi preservada.")
            memory_path = None
    elif use_translation_memory:
        warnings.append("Não foi possível identificar o título para a memória RPG Maker.")
    for path in sorted(folder.glob("*" + FORMATS[version][0])):
        name = path.name
        item = coverage[name] = {"path": name, "total": 0, "new": 0, "reused": 0}
        if path.stem == "Scripts" and not script_labels:
            item["status"] = "Opção de rótulos Ruby desmarcada"
            continue
        if not supported_file(name, scripts=script_labels):
            item["status"] = "Tipo de arquivo fora da extração segura"
            continue
        try:
            _, raw = _read(folder, name, scripts=script_labels)
            if path.stem == "Scripts":
                _, targets = review_targets(raw, name)
                rows = [((), target.protected_text, target.placeholders, target.context, 0) for target in targets]
                skipped = 0
            else:
                rows, skipped = _extract(raw, name)
        except (OSError, ValueError, RecursionError) as exc:
            item["status"] = f"Ignorado: {exc}"
            continue
        item.update(total=len(rows), new=len(rows), status="Incluído" if rows else "Nenhum texto reconhecido")
        if skipped:
            item["status"] += f" · {skipped} texto(s) protegido(s) não exportado(s)"
        if not rows:
            continue
        key = f"ARQUIVO_{len(mapping):03d}"
        mapping[key], hashes[key] = name, _hash(raw)
        block = []
        for _, source, tags, context, _ in rows:
            anchor = json.dumps([name, context], ensure_ascii=False)
            reused = rpgm_memory.match(memory, source, tags, anchor, unique) if memory_path else None
            if reused is not None:
                try:
                    core.validate_safe_translation(source, reused)
                except ValueError:
                    reused = None
            block.append([source, tags, anchor, reused])
        if memory_path:
            blocks[key] = block
        visible = [(source, tags) for source, tags, _, reused in block if reused is None]
        item.update(new=len(visible), reused=len(block) - len(visible))
        if visible:
            sections.extend([f"=== {key} ===", *(source for source, _ in visible), ""])
            placeholders.extend([f"=== {key} ===", *("JSON:" + json.dumps(tags, ensure_ascii=False)
                                                      for _, tags in visible), ""])
    report = core._export_report(project, coverage, {"status": script_coverage.warning or ("Scripts Ruby analisados" if script_labels else "Rótulos Ruby desmarcados"),
        "included": list(script_coverage.supported) if script_labels else [],
        "eligible_not_selected": list(script_coverage.supported) if not script_labels else [],
        "skipped": list(script_coverage.skipped)})
    report_path = core._write_report(workspace, core.EXPORT_REPORT_FILENAME, report, warnings)
    if not mapping:
        return JobResult(False, f"Nenhum texto compatível encontrado nos arquivos {version}.", warnings, report=report)
    plan = {"project": str(project.resolve()), "version": version, "files": mapping, "hashes": hashes, "script_labels": script_labels}
    if memory_path:
        plan["memory"] = {"key": memory_path.name, "blocks": blocks}
    generated = {
        core.TRANSLATIONS_FILENAME: "\n".join(sections) + "\n" if sections else "",
        core.PLACEHOLDERS_FILENAME: "\n".join(placeholders) + "\n" if placeholders else "",
        core.MAP_FILENAME: json.dumps(mapping),
        core.VXACE_PLAN_FILENAME: json.dumps(plan, ensure_ascii=False),
    }
    (workspace / core.VXACE_PLAN_FILENAME).unlink(missing_ok=True)
    (workspace / core.SAFE_EXPORT_FILENAME).unlink(missing_ok=True)
    for name, content in generated.items():
        core._write_rpgm_file(workspace / name, content)
    paths = [str(workspace / name) for name in generated]
    if report_path:
        paths.append(str(report_path))
    return JobResult(True, f"Exportação concluída. {NOTICE}", warnings, paths, report=report)


def _wrap_dialogue(text: str, budget: int, version: str) -> tuple[str, bool]:
    if not budget:
        return text, False
    wrapped = core.wrap_dialogue_text_for_rpgm(text, 50 if version == "XP" else 44)
    if wrapped == text:
        return text, False
    if budget > 0 and wrapped.count("\n") < budget:
        return wrapped, False
    return text, True


def set_overlay(project: Path, workspace: Path, *, enable: bool) -> Path | None:
    version = core.detectar_versao_rpgm(project)
    folder = data_dir(project, version)
    if folder is None:
        raise ValueError(validation_message(project, version))
    path, raw = _read(folder, "Scripts" + FORMATS[version][0], scripts=True)
    result = rgss_scripts.update_overlay(raw, version, enable=enable)
    if result == raw:
        return None
    temp = _stage(path, result)
    try:
        backup = create_backup_snapshot("rpgm", project, workspace, [path], operation="overlay RPG Maker")
        if path.is_symlink() or path.read_bytes() != raw:
            raise ValueError("O arquivo de scripts mudou durante a operação.")
        os.replace(temp, path)
        from .rpgm_editor import _references, _save_references

        references = _references(project, workspace)
        if references.get(path.name, {}).get("sha256") == _hash(raw):
            references[path.name]["sha256"] = _hash(result)
            try:
                _save_references(project, workspace, references)
            except OSError:
                pass
        return backup
    finally:
        temp.unlink(missing_ok=True)


def import_file(project: Path, workspace: Path, translated: Path, *, install_overlay: bool = False) -> JobResult:
    version = core.detectar_versao_rpgm(project)
    folder = data_dir(project, version)
    if folder is None:
        return JobResult(False, validation_message(project))
    staged, committed, entries = [], [], []
    backup = None
    warnings: list[str] = []
    originals, targets = {}, {}
    try:
        plan = json.loads((workspace / core.VXACE_PLAN_FILENAME).read_bytes())
        if plan["project"] != str(project.resolve()) or plan.get("version", "VX Ace") != version:
            raise ValueError("O plano pertence a outro projeto ou versão do RPG Maker. Exporte novamente.")
        mapping = plan["files"]
        memory_plan = plan.get("memory")
        memory_path = None
        parsed = _translated_blocks(translated) if translated.read_text(encoding="utf-8-sig").strip() else {}
        if memory_plan is not None:
            memory_path = rpgm_memory.memory_path(project, folder)
            if memory_path is None or memory_path.name != memory_plan["key"] or memory_plan["blocks"].keys() != mapping.keys():
                raise ValueError("O plano da memória não corresponde ao jogo.")
            if not memory_path.is_file() and any(row[3] is not None for rows in memory_plan["blocks"].values() for row in rows):
                raise ValueError("A memória RPG Maker usada na exportação foi removida. Exporte novamente.")
            tags = core.carregar_placeholders(workspace / core.PLACEHOLDERS_FILENAME)
            parsed, _ = rpgm_memory.expand_plan(memory_plan, parsed, tags)
        if not parsed or parsed.keys() != mapping.keys() or len(set(mapping.values())) != len(mapping):
            raise ValueError("Os blocos do TXT não correspondem à exportação. Exporte novamente ou confira o TXT.")
        for key, name in mapping.items():
            if Path(name).suffix != FORMATS[version][0]:
                raise ValueError("O tipo do arquivo não corresponde à versão do jogo.")
            scripts = Path(name).stem == "Scripts"
            path, raw = _read(folder, name, scripts=bool(plan.get("script_labels")))
            if _hash(raw) != plan["hashes"][key]:
                raise ValueError(f"{name} mudou desde a exportação. Exporte novamente.")
            if scripts:
                script_edits, script_targets = review_targets(raw, name)
                rows = [((), target.protected_text, target.placeholders, target.context, 0) for target in script_targets]
            else:
                rows, _ = _extract(raw, name)
            if memory_plan is not None and [
                [source, tags, json.dumps([name, context], ensure_ascii=False)] for _, source, tags, context, _ in rows
            ] != [row[:3] for row in memory_plan["blocks"][key]]:
                raise ValueError(f"{name} não corresponde ao plano da memória.")
            lines = parsed[key]
            if len(lines) != len(rows):
                raise ValueError(f"{name}: esperava {len(rows)} linhas, recebi {len(lines)}.")
            replacements = []
            changed = 0
            file_warnings = []
            result = raw
            for index, ((values, source, tags, _, budget), text) in enumerate(zip(rows, lines, strict=True), 1):
                try:
                    core.validate_safe_translation(source, text)
                    if text != source:
                        restored = core.restaurar_placeholders(text, tags)
                        if scripts:
                            script_targets[index - 1].apply(restored)
                        else:
                            restored, overflow = _wrap_dialogue(restored, budget, version)
                            if overflow:
                                file_warnings.append(f"Texto {index}: confira a largura no jogo; não havia espaço seguro para novas linhas.")
                        if version == "VX Ace" and not restored.isascii() and any(value.encoding != "utf8" and value.encoding_flag is None for value in values):
                            raise ValueError("codificação não identificada; use apenas caracteres ASCII neste texto.")
                        if not scripts:
                            replacements.extend((value, restored) for value in values)
                        changed += 1
                except ValueError as exc:
                    raise ValueError(f"{name}, texto {index}: {exc}") from exc
            if replacements:
                result = replace_strings(raw, replacements, legacy_utf8=version != "VX Ace")
                Reader(result).parse()
            if scripts and changed:
                result = serialize_review(name, script_edits, raw)
            if scripts and install_overlay:
                result = rgss_scripts.update_overlay(result, version, enable=True)
            if result != raw:
                staged.append((path, _stage(path, result), raw))
            originals[name], targets[name] = raw, path
            reused = sum(row[3] is not None for row in memory_plan["blocks"][key]) if memory_plan else 0
            entries.append({"path": name, "applied": len(rows), "changed": changed, "reused": reused,
                            "status": "Conferido", "warnings": file_warnings})
        if install_overlay and not any(Path(name).stem == "Scripts" for name in mapping.values()):
            path, raw = _read(folder, "Scripts" + FORMATS[version][0], scripts=True)
            result = rgss_scripts.update_overlay(raw, version, enable=True)
            if result != raw:
                staged.append((path, _stage(path, result), raw))
        if staged:
            backup = create_backup_snapshot("rpgm", project, workspace, [path for path, _, _ in staged],
                                            operation=f"importação {version}")
        for path, _, old in staged:
            if path.is_symlink() or path.read_bytes() != old:
                raise ValueError(f"{path.name} mudou durante a importação.")
        for path, temp, old in staged:
            os.replace(temp, path)
            committed.append((path, old))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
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
        message = f"Importação {version} cancelada: {exc}"
        if failures:
            message += f" Não foi possível desfazer: {', '.join(failures)}. Backup: {backup}"
        return JobResult(False, message)
    finally:
        for _, temp, _ in staged:
            temp.unlink(missing_ok=True)
    from .rpgm_editor import capture_import_references

    try:
        capture_import_references(project, workspace, targets, originals)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        warnings.append(f"Não foi possível guardar os originais para a revisão: {exc}")
    if memory_path is not None:
        try:
            rpgm_memory.update_memory(memory_path, memory_plan["blocks"], parsed, title=game_title(project, folder))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            warnings.append(f"Não foi possível atualizar a memória: {exc}")
    report = {"project": str(project.resolve()), "success": True, "warnings": list(warnings), "files": entries,
              "backup": str(backup) if backup else None,
              **{key: sum(entry[key] for entry in entries) for key in ("applied", "changed", "reused")}}
    path = core._write_report(workspace, core.IMPORT_REPORT_FILENAME, report, warnings)
    message = f"Importação {version} concluída."
    if backup:
        message += f" Backup criado em: {backup}"
    if install_overlay:
        message += " Overlay ativo: use F6 para abrir o painel no jogo."
    return JobResult(True, message, warnings, [str(path)] if path else [], report=report)
