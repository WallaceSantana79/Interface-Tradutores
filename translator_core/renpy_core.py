from __future__ import annotations

import json
import os
import re
import hashlib
import shutil
import tempfile
import io
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from datetime import datetime, timezone
from typing import TextIO

from .models import JobResult
from .renpy_ui_terms import UI_TERMS_FILENAME, menu_label, preserves_date
from .title_policy import GAME_TITLE_STATUS
from .utils import create_backup_snapshot, ensure_directory

TRANSLATIONS_FILENAME = "all_translations.txt"
PLACEHOLDERS_FILENAME = "all_placeholders.txt"
MAP_FILENAME = "renpy_mapa_arquivos.json"
IMPORT_LOG_FILENAME = "renpy_import_log.txt"
EXPORT_PLAN_FILENAME = "renpy_export_plan.json"
MEMORY_ENV_VAR = "INTERFACE_TRADUTORES_MEMORY_DIR"


@dataclass(frozen=True)
class RenpyTranslationMemoryInfo:
    path: Path
    game_key: str
    entries_count: int
    created_at: str
    updated_at: str
    size_bytes: int
    is_valid: bool

_TECHNICAL_FILE_EXT_RE = re.compile(
    r"\.(png|jpe?g|gif|webp|svg|bmp|ico|mp3|ogg|wav|m4a|webm|mp4|avi|mov|"
    r"json|js|css|ttf|otf|woff2?|rpa|rpy|rpyc|exe|dll)(?:$|\?)",
    flags=re.IGNORECASE,
)
_TECHNICAL_ASSET_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_])("
    r"(?:[A-Za-z0-9_.\-]+(?:[\\/])[A-Za-z0-9_.\-/\\ ]+\.(?:png|jpe?g|gif|webp|svg|bmp|ico|"
    r"mp3|ogg|wav|m4a|webm|mp4|avi|mov|json|js|css|ttf|otf|woff2?|rpa|rpy|rpyc|exe|dll)(?:\?[^\s\"']*)?)"
    r"|"
    r"(?:[A-Za-z0-9_.\-]+\.(?:png|jpe?g|gif|webp|svg|bmp|ico|mp3|ogg|wav|m4a|webm|mp4|avi|mov|"
    r"json|js|css|ttf|otf|woff2?|rpa|rpy|rpyc|exe|dll)(?:\?[^\s\"']*)?)"
    r")"
    r"(?![A-Za-z0-9_])",
    flags=re.IGNORECASE,
)
_TRANSLATE_BLOCK = re.compile(r"translate\s+(\w+)\s+(\w+):\s*(?:#.*)?$")
_PLACEHOLDER_CODE = re.compile(r"\[PLACEHOLDER_\d+\]")
_QUOTE_ESCAPE = re.compile(r'\\[\\"]')
_TEXT_ESCAPE = re.compile(r'\\[nrt"\\]')
_SENTENCE_GAP = re.compile(r'(?<=[.!?]) +(?=[^\W\d_])')
_QUOTED_LITERAL = re.compile(r'"(?:\\.|[^"\\])*"')
_TITLE_DECLARATION = re.compile(
    r'''^\s*(?:define\s+|\$\s*)?config\.(?:name|window_title)\s*=\s*
        (?:(?P<wrapper>_{1,2})\(\s*)?(?P<literal>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
        (?(wrapper)\s*\))\s*(?:\#.*)?$''', re.VERBOSE,
)
_SAY_SUFFIX_START = re.compile(r"\s*(?:$|#|\(|(?:with|id|nointeract)\b)")
MEMORY_FALLBACK_NOTICE = "A tradução da memória está inválida; o texto original será mantido nesta importação."
_SPEAKER_PREFIX = re.compile(r"([\w.]+)(?:\s+(?:@\s*)?[\w.]+)*")
_NON_SPEAKERS = {
    "show", "hide", "scene", "jump", "call", "return", "python", "play",
    "queue", "stop", "image", "define", "default", "voice", "extend",
    "narrator", "with", "pause", "menu", "window", "label", "pass",
    "if", "elif", "else", "while", "for", "translate", "old", "new", "centered",
}


def expected_workspace_files() -> list[str]:
    return [TRANSLATIONS_FILENAME, PLACEHOLDERS_FILENAME, MAP_FILENAME]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _translation_memory_root() -> Path:
    override = os.environ.get(MEMORY_ENV_VAR, "").strip()
    if override:
        return Path(override) / "renpy"
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    elif os.name == "posix" and os.uname().sysname == "Darwin":  # type: ignore[attr-defined]
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    return base / "InterfaceTradutores" / "translation_memory" / "renpy"


def translation_memory_root() -> Path:
    """Return the folder used by the Ren'Py translation-memory manager."""
    return _translation_memory_root()


def list_translation_memories() -> list[RenpyTranslationMemoryInfo]:
    """List saved Ren'Py memories without failing when one JSON file is damaged."""
    root = _translation_memory_root()
    if not root.exists() or not root.is_dir():
        return []

    memories: list[RenpyTranslationMemoryInfo] = []
    for path in sorted(root.glob("*.json"), key=lambda item: item.name.lower()):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Formato inválido")
            entries = data.get("entries")
            if not isinstance(entries, dict):
                raise ValueError("Entradas inválidas")
            game_key = str(data.get("game_key") or path.stem)
            created_at = str(data.get("created_at") or "")
            updated_at = str(data.get("updated_at") or "")
            all_entries = [*entries.values(), *(
                entry for variants in _speaker_entries(data).values()
                if isinstance(variants, dict) for entry in variants.values()
            )]
            entry_created_at = sorted(
                str(entry.get("created_at"))
                for entry in all_entries
                if isinstance(entry, dict) and isinstance(entry.get("created_at"), str)
            )
            entry_updated_at = sorted(
                str(entry.get("updated_at"))
                for entry in all_entries
                if isinstance(entry, dict) and isinstance(entry.get("updated_at"), str)
            )
            if not created_at and entry_created_at:
                created_at = entry_created_at[0]
            if not updated_at and entry_updated_at:
                updated_at = entry_updated_at[-1]
            is_valid = True
        except (OSError, ValueError, json.JSONDecodeError):
            game_key = path.stem
            entries = {}
            all_entries = []
            created_at = ""
            updated_at = ""
            is_valid = False

        try:
            size_bytes = path.stat().st_size
        except OSError:
            size_bytes = 0
        memories.append(
            RenpyTranslationMemoryInfo(
                path=path,
                game_key=game_key,
                entries_count=len(all_entries),
                created_at=created_at,
                updated_at=updated_at,
                size_bytes=size_bytes,
                is_valid=is_valid,
            )
        )
    return memories


def _managed_memory_path(memory_path: str | Path) -> Path:
    root = _translation_memory_root().resolve()
    candidate = Path(memory_path).resolve()
    if candidate.parent != root or candidate.suffix.lower() != ".json":
        raise ValueError("A memória selecionada não pertence à pasta oficial Ren'Py.")
    if not candidate.exists() or not candidate.is_file():
        raise FileNotFoundError(f"Memória Ren'Py não encontrada: {candidate}")
    return candidate


def backup_translation_memory(memory_path: str | Path, destination_path: str | Path) -> Path:
    source = _managed_memory_path(memory_path)
    destination = Path(destination_path)
    if destination.suffix.lower() != ".json":
        destination = destination.with_suffix(".json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return destination


def delete_translation_memory(memory_path: str | Path) -> None:
    _managed_memory_path(memory_path).unlink()


def _renpy_identity_root(project_dir: str | Path) -> Path:
    project = Path(project_dir).resolve()
    if project.parent.name.lower() == "tl":
        maybe_game = project.parent.parent
        if maybe_game.name.lower() == "game":
            return maybe_game.parent
    if project.name.lower() == "tl" and project.parent.name.lower() == "game":
        return project.parent.parent
    if project.name.lower() == "game":
        return project.parent
    return project


def _slugify_game_name(name: str) -> str:
    raw = name.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    without_version = re.sub(r"-(?:v)?\d+(?:[-.]?\d+)*(?:[a-z])?(?:-.+)?$", "", slug)
    without_suffix = re.sub(r"-(?:pc|win|windows|linux|mac|osx)$", "", without_version)
    return without_suffix.strip("-") or slug or "renpy-game"


def _memory_game_key(project_dir: str | Path) -> str:
    return _slugify_game_name(_renpy_identity_root(project_dir).name)


def _memory_path_for_project(project_dir: str | Path) -> Path:
    return _translation_memory_root() / f"{_memory_game_key(project_dir)}.json"


def _project_identity(project_dir: str | Path) -> dict:
    root = _renpy_identity_root(project_dir)
    try:
        executables = sorted({
            _slugify_game_name(path.stem)
            for path in root.iterdir()
            if path.is_file() and path.suffix.lower() == ".exe"
            and not any(token in path.stem.lower() for token in ("renpy", "unins", "crashpad", "updater", "setup"))
        })
    except OSError:
        executables = []
    return {"project_path": str(root), "executables": executables}


def translation_memory_identity_conflict(project_dir: str | Path) -> str | None:
    memory = _load_translation_memory(project_dir)
    identity = memory.get("project_identity")
    if not isinstance(identity, dict):
        return None
    previous = identity.get("executables")
    current = _project_identity(project_dir)
    if not isinstance(previous, list) or not previous or not current["executables"]:
        return None
    if set(previous).isdisjoint(current["executables"]):
        return (
            f"A memória '{_memory_game_key(project_dir)}' pode pertencer a outro jogo.\n"
            f"Projeto registrado: {identity.get('project_path', '(desconhecido)')}\n"
            f"Executáveis registrados: {', '.join(map(str, previous))}\n"
            f"Projeto atual: {current['project_path']}\n"
            f"Executáveis atuais: {', '.join(current['executables'])}\n"
            "Confirme se são versões do mesmo jogo antes de reutilizar ou atualizar a memória."
        )
    return None


def _source_hash(source_text: str, *, ui_label: bool = False) -> str:
    key = "renpy-screen-label\0" + source_text if ui_label else source_text
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _load_translation_memory(project_dir: str | Path) -> dict:
    path = _memory_path_for_project(project_dir)
    if not path.exists() or not path.is_file():
        return {
            "schema_version": 1,
            "game_key": _memory_game_key(project_dir),
            "entries": {},
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "schema_version": 1,
            "game_key": _memory_game_key(project_dir),
            "entries": {},
        }
    if not isinstance(data, dict):
        data = {}
    entries = data.get("entries")
    if not isinstance(entries, dict):
        entries = {}
    data["schema_version"] = 1
    data["game_key"] = str(data.get("game_key") or _memory_game_key(project_dir))
    data["entries"] = entries
    return data


def _save_translation_memory(project_dir: str | Path, memory: dict) -> Path:
    path = _memory_path_for_project(project_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(memory, output, ensure_ascii=False, indent=2)
            output.close()
            os.replace(temporary, path)
        finally:
            output.close()
            temporary.unlink(missing_ok=True)
    return path


def _speaker_entries(memory: dict) -> dict:
    entries = memory.get("speaker_entries")
    return entries if isinstance(entries, dict) else {}


def _speaker_variants(memory: dict, source_hash: str) -> dict:
    variants = _speaker_entries(memory).get(source_hash)
    return variants if isinstance(variants, dict) else {}


def _memory_entry_for_source(
    memory: dict, source_text: str, source_hash: str, speaker: str | None, placeholders: list[str], *,
    allow_speaker_memory: bool = True, ui_label: bool = False,
) -> dict | None:
    variants = {} if ui_label else _speaker_variants(memory, source_hash)
    # Once an approved variant exists, the old generic entry is ambiguous.
    if variants:
        entry = variants.get(speaker) if allow_speaker_memory else None
        if not isinstance(entry, dict) or entry.get("placeholders") != placeholders:
            return None
    else:
        entry = memory["entries"].get(source_hash)
    if not isinstance(entry, dict):
        return None
    if entry.get("source") != source_text or entry.get("placeholders") != placeholders:
        return None
    if not _valid_memory_translation(source_text, entry.get("translation"), placeholders):
        return None
    return entry


def _remove_export_plan(workspace: Path) -> None:
    plan_path = workspace / EXPORT_PLAN_FILENAME
    try:
        if plan_path.exists():
            plan_path.unlink()
    except OSError:
        pass


def _load_export_plan(workspace: Path) -> dict | None:
    plan_path = workspace / EXPORT_PLAN_FILENAME
    if not plan_path.exists() or not plan_path.is_file():
        return None
    try:
        data = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        return None
    return data


def resolve_renpy_portuguese_dir(project_dir: str | Path, language: str = "portuguese") -> Path | None:
    if not language or language in {".", ".."} or any(c in language for c in '/\\:'):
        raise ValueError("Informe somente o nome da pasta de tradução, sem barras ou caminho.")
    project = Path(project_dir)
    candidates = [
        project / "game" / "tl" / language,
        project / "tl" / language,
        project / language if project.name.lower() == "tl" else None,
    ]

    if project.name.casefold() == language.casefold() and project.parent.name.lower() == "tl":
        candidates.append(project)

    for candidate in candidates:
        if candidate and candidate.exists() and candidate.is_dir():
            return candidate

    return None


def _collect_renpy_files(project: Path, language: str = "portuguese", excluded_folders: list[str] | None = None) -> list[Path]:
    # O fluxo Ren'Py deve trabalhar somente em game/tl/portuguese (ou equivalente se o
    # usuário selecionar game/ ou tl/ diretamente), sem alterar game/*.rpy nem renpy/common.
    tl_portuguese_dir = resolve_renpy_portuguese_dir(project, language)
    if not tl_portuguese_dir:
        return []

    excluded = set()
    for raw in excluded_folders or []:
        relative = Path(raw)
        if relative.is_absolute() or not relative.parts or any(part in ("..", ".") for part in relative.parts):
            raise ValueError(f"Pasta de exclusão inválida: {raw}")
        excluded.add(tuple(part.casefold() for part in relative.parts))
    files: list[Path] = []
    for p in tl_portuguese_dir.rglob("*.rpy"):
        if not p.is_file():
            continue
        parts = tuple(part.casefold() for part in p.relative_to(tl_portuguese_dir).parts[:-1])
        if any(parts[:len(folder)] == folder for folder in excluded):
            continue
        files.append(p)

    files.sort(key=lambda p: str(p).lower())
    return files


def proteger_placeholders(texto: str) -> tuple[str, list[str]]:
    placeholders: list[str] = []

    def store_placeholder(raw: str) -> str:
        idx = len(placeholders)
        placeholders.append(raw)
        return f"[PLACEHOLDER_{idx}]"

    def repl_technical(match: re.Match[str]) -> str:
        token = match.group(1)
        if not token:
            return match.group(0)
        lower = token.lower()
        if not _TECHNICAL_FILE_EXT_RE.search(lower):
            return match.group(0)
        if "/" not in token and "\\" not in token and len(token) < 5:
            return match.group(0)
        return store_placeholder(token)

    # Primeiro protege referências técnicas de assets para evitar "traduções" de caminhos.
    protegido = re.sub(_TECHNICAL_ASSET_REF_RE, repl_technical, texto)

    pattern = r"(\[(?!PLACEHOLDER_\d+\])[^\]]*?\]|%[sd]|{\#.*?}|\{/?[a-zA-Z0-9_]+(?:=[^}]+)?\})"

    def repl_default(match: re.Match[str]) -> str:
        return store_placeholder(match.group(0))

    protegido = re.sub(pattern, repl_default, protegido)
    return protegido, placeholders


def extract_all_quoted_text(s: str) -> list[str]:
    return re.findall(r'"((?:\\.|[^"\\])*)"', s)


def dialogue_speaker(prefix: str) -> str | None:
    match = _SPEAKER_PREFIX.fullmatch(prefix)
    if match and match[1] not in _NON_SPEAKERS and all(part.isidentifier() for part in match[1].split(".")):
        return match[1]
    return None


def _game_title_values(project: Path) -> frozenset[str]:
    root = _renpy_identity_root(project)
    game = root / "game"
    if not game.is_dir() and (project / "tl").is_dir():
        game = project
    values = set()
    for path in game.glob("*.rpy"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            with path.open(encoding="utf-8-sig") as script:
                for line in script:
                    match = _TITLE_DECLARATION.fullmatch(line.rstrip("\r\n")) if "config." in line else None
                    if match:
                        literal = match["literal"]
                        if literal[1:-1]:
                            value = literal[1:-1]
                            values.add(value if literal[0] == '"' else _escape_renpy_inner_quotes(value.replace("\\'", "'")))
        except (OSError, UnicodeError):
            continue
    return frozenset(values)


def _game_title_candidates(project: Path) -> frozenset[str]:
    root = _renpy_identity_root(project)
    names = [root.name, *_project_identity(project)["executables"]]
    return frozenset(token for name in names if (token := re.sub(r"[^a-z0-9]", "", _slugify_game_name(name))))


def _is_game_title_string(path: Path, text: str, titles: frozenset[str], candidates: frozenset[str]) -> bool:
    # Ren'Py string translations are keyed by the complete original; say blocks are not.
    if text in titles:
        return True
    return (not titles and path.name.casefold() == "options.rpy"
            and bool(text) and re.sub(r"[^a-z0-9]", "", text.casefold()) in candidates)


def _extract_text_slots(
    caminho: Path, *, ui_labels: dict[int, str] | None = None,
    title_slots: set[int] | None = None, titles: frozenset[str] = frozenset(),
    title_candidates: frozenset[str] = frozenset(),
) -> tuple[list[str], list[list[str]], list[str | None]]:
    textos: list[str] = []
    placeholders_list: list[list[str]] = []
    speakers: list[str | None] = []

    with caminho.open("r", encoding="utf-8-sig") as f:
        linhas = f.readlines()

    dialogue_block = False
    strings_block = False
    for idx, linha in enumerate(linhas):
        stripped = linha.lstrip()
        if stripped.strip() and not linha[0].isspace() and not stripped.startswith("#"):
            header = _TRANSLATE_BLOCK.fullmatch(stripped.strip())
            dialogue_block = bool(header and header[2] not in {"strings", "python", "style"})
            strings_block = bool(header and header[2] == "strings")

        if stripped.startswith("#") and re.match(r"#\s*voice\b", stripped):
            textos.append("")
            placeholders_list.append([])
            speakers.append(None)
            continue

        if stripped.startswith("#") and '"' in stripped:
            matches = extract_all_quoted_text(linha)
            speaker = None
            if dialogue_block and len(matches) == 1:
                prefix = stripped[1:stripped.index('"')].strip()
                speaker = dialogue_speaker(prefix)
                if speaker:
                    following = idx + 1
                    while following < len(linhas) and (
                        not linhas[following].strip() or re.match(r"\s*(?:#\s*)?voice\s", linhas[following])
                    ):
                        following += 1
                    target = linhas[following] if following < len(linhas) else ""
                    if (target.partition('"')[0].strip() != prefix
                            or len(linha) - len(stripped) != len(target) - len(target.lstrip())):
                        speaker = None
                    elif len(extract_all_quoted_text(target)) != 1:
                        try:
                            _renpy_say_suffix(target, linha, require_duplicate=True)
                        except ValueError:
                            speaker = None
            for quoted in matches:
                protegido, phs = proteger_placeholders(quoted)
                textos.append(protegido)
                placeholders_list.append(phs)
                speakers.append(speaker)
            continue

        if stripped.startswith("old ") and '"' in stripped:
            matches = extract_all_quoted_text(linha)
            for quoted in matches:
                protegido, phs = proteger_placeholders(quoted)
                if strings_block and len(matches) == 1:
                    if title_slots is not None and _is_game_title_string(caminho, quoted, titles, title_candidates):
                        title_slots.add(len(textos))
                    elif ui_labels is not None:
                        label = menu_label(caminho, protegido, phs)
                        if label is not None:
                            ui_labels[len(textos)] = label
                textos.append(protegido)
                placeholders_list.append(phs)
                speakers.append(None)
            continue

    return textos, placeholders_list, speakers


def extrair_textos(caminho: Path) -> tuple[list[str], list[list[str]]]:
    texts, placeholders, _ = _extract_text_slots(caminho)
    return texts, placeholders


def carregar_traducoes_global(nome_txt: str | Path) -> dict[str, list[str]]:
    with Path(nome_txt).open("r", encoding="utf-8-sig") as f:
        content = f.read()
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    partes = [sec for sec in content.split("=== ") if sec.strip()]
    mapa: dict[str, list[str]] = {}
    for sec in partes:
        if " ===\n" not in sec:
            continue
        filename, body = sec.split(" ===\n", 1)
        filename = filename.strip()
        blocos = body.split("\n\n")
        blocos[-1] = blocos[-1].removesuffix("\n")
        while len(blocos) > 0 and blocos[-1].strip() == "":
            blocos.pop()
        mapa[filename] = blocos
    return mapa


def carregar_placeholders_global(nome_ph: str | Path) -> dict[str, list[list[str]]]:
    with Path(nome_ph).open("r", encoding="utf-8-sig") as f:
        content = f.read()
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    partes = [sec for sec in content.split("=== ") if sec.strip()]
    mapa: dict[str, list[list[str]]] = {}
    for sec in partes:
        if " ===\n" not in sec:
            continue
        filename, body = sec.split(" ===\n", 1)
        filename = filename.strip()

        linhas = body.split("\n")
        if len(linhas) > 0 and linhas[-1] == "":
            linhas.pop()

        lista_phs: list[list[str]] = []
        for linha in linhas:
            l = linha.strip()
            if l == "" or l == "NONE":
                lista_phs.append([])
            else:
                lista_phs.append(l.split("|||"))
        mapa[filename] = lista_phs
    return mapa


def restaurar_placeholders(text: str, phs: list[str]) -> str:
    # Some Ren'Py text tags can contain a protected technical asset, producing
    # nested placeholders such as [PLACEHOLDER_1] -> "{image=[PLACEHOLDER_0]}".
    for _ in range(len(phs) + 1):
        before = text
        for i in range(len(phs) - 1, -1, -1):
            text = text.replace(f"[PLACEHOLDER_{i}]", phs[i])
        if text == before or "[PLACEHOLDER_" not in text:
            break
    return text


def _escape_renpy_inner_quotes(text: str) -> str:
    escaped: list[str] = []
    for index, char in enumerate(text):
        if char != '"':
            escaped.append(char)
            continue

        slash_count = 0
        cursor = index - 1
        while cursor >= 0 and text[cursor] == "\\":
            slash_count += 1
            cursor -= 1

        if slash_count % 2 == 0:
            escaped.append("\\")
        escaped.append(char)

    return "".join(escaped)


def corrigir_aspas(text: str) -> str:
    text = _escape_renpy_inner_quotes(text)
    text = re.sub(r'\\"(\[.*?\])\\"', r"'\1'", text)
    return text


def _restore_matching_quote_escapes(source: str, translation: str) -> str:
    if '"' not in translation:
        return translation
    escaped = _escape_renpy_inner_quotes(translation)
    if escaped == translation:
        return translation
    quote = r'\"'
    expected = _QUOTE_ESCAPE.findall(source).count(quote)
    # Keep the existing repair for quotes still enclosing the same edges.
    if (expected and expected % 2 == 0 and _QUOTE_ESCAPE.findall(escaped).count(quote) == expected
            and source.startswith(quote) == escaped.startswith(quote)
            and source.endswith(quote) == escaped.endswith(quote)):
        return escaped
    matches = [match for match in _QUOTE_ESCAPE.finditer(escaped) if match[0] == quote]
    if len(matches) % 2 or (expected and len(matches) != expected):
        return translation
    if ((not expected and escaped.startswith(quote) and escaped.endswith(quote))
            or (source.startswith(quote) and source.endswith(quote)
                and not (escaped.startswith(quote) and escaped.endswith(quote)))):
        return translation
    for opening, closing in zip(matches[::2], matches[1::2]):
        inside = escaped[opening.end():closing.start()]
        before = escaped[opening.start() - 1:opening.start()] if opening.start() else ""
        after = escaped[closing.end():closing.end() + 1]
        if (not inside.strip() or inside != inside.strip() or not any(char.isalnum() for char in inside)
                or before.isalnum() or before == "_" or after.isalnum() or after == "_"):
            return translation
    if matches:
        return escaped
    return translation


def _restore_missing_line_break(source: str, translation: str) -> str:
    # Do not infer a position if other escapes changed or there are several breaks.
    source_codes = Counter(token for token in _TEXT_ESCAPE.findall(source) if token != r'\"')
    target_codes = Counter(token for token in _TEXT_ESCAPE.findall(translation) if token != r'\"')
    if source_codes != target_codes + Counter({r'\n': 1}) or source_codes[r'\n'] != 1:
        return translation
    if source.startswith(r'\n'):
        return r'\n' + translation
    if source.endswith(r'\n'):
        return translation + r'\n'
    before, after = source.split(r'\n', 1)
    if not before.rstrip().endswith(('.', '!', '?')) or not after.lstrip()[:1].isupper():
        return translation
    source_gaps = [match for match in _SENTENCE_GAP.finditer(source.replace(r'\n', ' '))
                   if match.string[match.end()].isupper()]
    gaps = [match for match in _SENTENCE_GAP.finditer(translation) if translation[match.end()].isupper()]
    if len(source_gaps) != 1 or len(gaps) != 1:
        return translation
    start, end = gaps[0].span()
    separator = before[len(before.rstrip()):] + r'\n' + after[:len(after) - len(after.lstrip())]
    return translation[:start] + separator + translation[end:]


def _repair_translation_text(source: str, translation: str) -> str:
    if not translation.strip() or ('"' not in translation and r'\n' not in source):
        return translation
    quote = r'\"'
    source_quotes = _TEXT_ESCAPE.findall(source).count(quote)
    if '"' in translation and source_quotes:
        escaped = _escape_renpy_inner_quotes(translation)
        translated_quotes = _TEXT_ESCAPE.findall(escaped).count(quote)
        if (translation.endswith('"') and not translation.endswith(quote) and not source.endswith(quote)
                and translated_quotes == source_quotes + 1):
            candidate = _escape_renpy_inner_quotes(translation[:-1])
            if (source.startswith(quote) == candidate.startswith(quote)
                    and not candidate.endswith(quote)
                    and _TEXT_ESCAPE.findall(candidate).count(quote) == source_quotes):
                translation = candidate
        elif (source.startswith('...' + quote) and source_quotes == 2 and translated_quotes == 1
              and translation.startswith('...') and not translation.startswith(('..."', '...' + quote))):
            closing = escaped.find(quote, 3)
            if closing > 3 and escaped[3:closing].strip() == escaped[3:closing] and escaped[closing + 2:closing + 3] in {',', '.', '!', '?', ':', ';'}:
                translation = escaped[:3] + quote + escaped[3:]
    translation = _restore_matching_quote_escapes(source, translation)
    return _restore_missing_line_break(source, translation) if r'\n' in source else translation


def _validate_translation_fragment(translation: str, placeholders: list[str]) -> list[str]:
    """Validate only the generated string, not arbitrary pre-existing Ren'Py code."""
    if any(ord(char) < 32 or ord(char) == 127 for char in translation):
        raise ValueError("a tradução contém quebra de linha ou caractere de controle inválido")
    restored = corrigir_aspas(restaurar_placeholders(translation, placeholders))
    if any(ord(char) < 32 or ord(char) == 127 for char in restored):
        raise ValueError("a fala restaurada contém caractere de controle inválido")
    fragment = f'"{restored}"'
    quotes = 0
    backslashes = 0
    for char in fragment:
        if char == '"' and backslashes % 2 == 0:
            quotes += 1
        backslashes = backslashes + 1 if char == "\\" else 0
    if quotes != 2:
        raise ValueError("aspas desbalanceadas na fala gerada")
    notices = []
    if _escape_renpy_inner_quotes(translation) != translation:
        notices.append("aspas internas foram escapadas automaticamente; confira o contexto")
    return notices


def _valid_memory_translation(source: str, translation: object, placeholders: list[str]) -> bool:
    if not isinstance(translation, str) or not translation.strip():
        return False
    if Counter(_PLACEHOLDER_CODE.findall(source)) != Counter(_PLACEHOLDER_CODE.findall(translation)):
        return False
    try:
        _validate_translation_fragment(translation, placeholders)
    except ValueError:
        return False
    return True


def _invalid_plan_memory(item: dict) -> bool:
    return item.get("status") == "memory" and not _valid_memory_translation(
        str(item.get("source") or ""), item.get("translation"), item.get("placeholders") or [],
    )


def _renpy_say_suffix(line: str, original: str, *, require_duplicate: bool = False) -> str:
    current = _QUOTED_LITERAL.search(line)
    if current is None:
        raise ValueError("Não encontrei uma fala entre aspas para substituir.")
    suffix = line[current.end():].rstrip("\r\n")
    # Earlier imports appended the remainder after the first escaped quote.
    for candidate in (current, _QUOTED_LITERAL.search(original)):
        if candidate is None:
            continue
        literal = candidate[0]
        first_escape = next((match for match in _QUOTE_ESCAPE.finditer(literal) if match[0] == r'\"'), None)
        if first_escape is not None:
            duplicate = literal[first_escape.end():]
            if duplicate != '"' and suffix.startswith(duplicate) and _SAY_SUFFIX_START.match(suffix[len(duplicate):]):
                return suffix[len(duplicate):]
    if require_duplicate or not _SAY_SUFFIX_START.match(suffix):
        raise ValueError("Há um trecho inesperado depois do fechamento das aspas da fala.")
    return suffix


def reintegrar(path: Path, traducoes: list[str], ph_map: list[list[str]], log: TextIO, *,
               output_path: Path | None = None, skipped: set[int] | None = None,
               title_slots: set[int] | None = None) -> None:
    name = path.name
    skipped = skipped or set()
    title_slots = title_slots or set()
    with path.open("r", encoding="utf-8-sig") as f:
        lines = f.readlines()

    new_lines: list[str] = []
    idx = 0
    i = 0

    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip()

        if stripped.startswith("#") and re.match(r"#\s*voice\b", stripped):
            new_lines.append(line)
            if idx < len(traducoes):
                idx += 1
            i += 1
            continue

        if stripped.startswith("voice ") and '"' in line:
            new_lines.append(line)
            i += 1
            continue

        if stripped.startswith("#") and '"' in stripped:
            matches = re.findall(r'"((?:\\.|[^"\\])*)"', stripped)
            qtd = len(matches)

            if qtd == 0:
                new_lines.append(line)
                i += 1
                continue

            if all(slot in skipped for slot in range(idx, idx + qtd)):
                new_lines.append(line)
                idx += qtd
                i += 1
                continue

            if qtd >= 2:
                new_lines.append(line)
                j = i + 1
                while j < len(lines) and (
                    lines[j].strip().startswith("voice ")
                    or lines[j].lstrip().startswith("# voice")
                ):
                    new_lines.append(lines[j])
                    j += 1

                indent = re.match(r"^(\s*)", lines[j]).group(1) if j < len(lines) else ""

                if idx + qtd <= len(traducoes):
                    tr_segments = []
                    original_segments = re.findall(r'"((?:\\.|[^"\\])*)"', lines[j]) if j < len(lines) else []
                    for k in range(qtd):
                        if idx + k in skipped:
                            if len(original_segments) != qtd:
                                raise ValueError(f"{name}, linha {j + 1}: não foi possível preservar um trecho vazio da fala.")
                            tr_segments.append(original_segments[k])
                            continue
                        tr = traducoes[idx + k]
                        tags = ph_map[idx + k] if idx + k < len(ph_map) else []
                        tr = restaurar_placeholders(tr, tags)
                        tr = corrigir_aspas(tr)
                        if "[PLACEHOLDER_" in tr:
                            log.write(f"[FALHA DE TAG] {name} | Multi | idx {idx + k}\n")
                        tr_segments.append(tr)

                    out = indent + " ".join(f'"{seg}"' for seg in tr_segments) + "\n"
                    new_lines.append(out)
                    if any(slot in skipped for slot in range(idx, idx + qtd)):
                        for slot in range(idx, idx + qtd):
                            if slot not in skipped:
                                log.write(f"[OK] {name} - multi-quote idx {slot}\n")
                    else:
                        log.write(f"[OK] {name} - multi-quote idx {idx}..{idx + qtd - 1}\n")
                    idx += qtd
                else:
                    if j < len(lines):
                        new_lines.append(lines[j])

                i = j + 1
                continue

            m_pure = re.match(r'^\s*#\s*"(?P<orig>.*)"', stripped)
            if m_pure:
                new_lines.append(line)
                if idx < len(traducoes):
                    next_line = lines[i + 1] if i + 1 < len(lines) else ""
                    indent = re.match(r"^(\s*)", next_line).group(1) if next_line else ""
                    tr = traducoes[idx]
                    tags = ph_map[idx] if idx < len(ph_map) else []
                    tr = restaurar_placeholders(tr, tags)
                    tr = corrigir_aspas(tr)
                    if "[PLACEHOLDER_" in tr:
                        log.write(f"[FALHA DE TAG] {name} | Fala Pura | idx {idx}\n")
                    new_lines.append(f'{indent}"{tr}"\n')
                    log.write(f"[OK] {name} - fala pura idx {idx}\n")
                    idx += 1
                    i += 2
                    continue
                i += 1
                continue

            m_cmd = re.match(r'^\s*#\s*(?P<cmd>[^"]+?)\s*".*"', stripped)
            if m_cmd:
                cmd = m_cmd.group("cmd").strip()
                new_lines.append(line)

                if idx < len(traducoes):
                    j = i + 1
                    while j < len(lines) and (
                        lines[j].strip().startswith("voice ")
                        or lines[j].lstrip().startswith("# voice")
                    ):
                        new_lines.append(lines[j])
                        j += 1

                    if j < len(lines):
                        next_line = lines[j]
                        indent = re.match(r"^(\s*)", next_line).group(1)
                        tr = traducoes[idx]
                        tags = ph_map[idx] if idx < len(ph_map) else []
                        tr = restaurar_placeholders(tr, tags)
                        tr = corrigir_aspas(tr)

                        if "[PLACEHOLDER_" in tr:
                            log.write(f"[FALHA DE TAG] {name} | Cmd | idx {idx}\n")

                        quote_start = next_line.find('"')
                        suffix = ""
                        if quote_start >= 0 and next_line[:quote_start].strip() == cmd:
                            try:
                                suffix = _renpy_say_suffix(next_line, line)
                            except ValueError as exc:
                                raise ValueError(f"{name}, linha {j + 1}: {exc}") from exc
                        new_lines.append(f'{indent}{cmd} "{tr}"{suffix}\n')

                        log.write(f"[OK] {name} - cmd idx {idx}\n")
                        idx += 1
                        i = j + 1
                        continue

            if idx + qtd <= len(traducoes):
                idx += qtd
            new_lines.append(line)
            i += 1
            continue

        oldm = re.match(r'^(?P<ind>\s*)old\s*".*"', line)
        if oldm and idx < len(traducoes):
            matches = re.findall(r'"((?:\\.|[^"\\])*)"', line)
            qtd = len(matches) if matches else 1

            new_lines.append(line)
            if idx in skipped:
                idx += qtd
                i += 1
                continue
            tr = traducoes[idx]
            tags = ph_map[idx] if idx < len(ph_map) else []
            tr = matches[0] if idx in title_slots else corrigir_aspas(restaurar_placeholders(tr, tags))

            if idx not in title_slots and "[PLACEHOLDER_" in tr:
                log.write(f"[FALHA DE TAG] {name} | Old | idx {idx}\n")

            if i + 1 < len(lines) and re.match(r'^\s*new\s*".*"', lines[i + 1]):
                ind2 = re.match(r"^(\s*)", lines[i + 1]).group(1)
                new_lines.append(f'{ind2}new "{tr}"\n')
                i += 2
            else:
                ind2 = oldm.group("ind") + "    "
                new_lines.append(f'{ind2}new "{tr}"\n')
                i += 1

            log.write(f"[OK] {name} - old/new idx {idx}\n")
            idx += qtd
            continue

        new_lines.append(line)
        i += 1

    while new_lines and new_lines[-1].strip() == "":
        new_lines.pop()

    with (output_path or path).open("w", encoding="utf-8-sig") as f:
        f.writelines(new_lines)


def exportar_renpy(
    project_dir: str | Path,
    workspace_dir: str | Path,
    *,
    use_translation_memory: bool = True,
    language: str = "portuguese",
    allow_identity_conflict: bool = False,
    excluded_folders: list[str] | None = None,
) -> JobResult:
    project = Path(project_dir)
    conflict = translation_memory_identity_conflict(project) if use_translation_memory else None
    if conflict and not allow_identity_conflict:
        return JobResult(success=False, message=conflict)
    workspace = ensure_directory(workspace_dir)

    try:
        arquivos_rpy = _collect_renpy_files(project, language, excluded_folders)
    except ValueError as exc:
        return JobResult(success=False, message=str(exc))

    if not arquivos_rpy:
        return JobResult(
            success=False,
            message="Nenhum arquivo .rpy encontrado para exportação. Confira a pasta de tradução e os filtros selecionados.",
        )

    export_entries: list[tuple[str, list[str], list[list[str]], list[str | None], dict[int, str], set[int]]] = []
    titles, title_candidates = _game_title_values(project), _game_title_candidates(project)

    for caminho in arquivos_rpy:
        ui_labels: dict[int, str] = {}
        title_slots: set[int] = set()
        textos, phs_list, speakers = _extract_text_slots(
            caminho, ui_labels=ui_labels, title_slots=title_slots, titles=titles, title_candidates=title_candidates,
        )
        if textos:
            relpath = caminho.relative_to(project).as_posix()
            export_entries.append((relpath, textos, phs_list, speakers, ui_labels, title_slots))

    mapa_arquivos: dict[str, str] = {}
    translations_path = workspace / TRANSLATIONS_FILENAME
    placeholders_path = workspace / PLACEHOLDERS_FILENAME
    map_path = workspace / MAP_FILENAME
    plan_path = workspace / EXPORT_PLAN_FILENAME
    memory = _load_translation_memory(project) if use_translation_memory else None
    protected_titles = sum(len(entry[-1]) for entry in export_entries)
    use_plan = use_translation_memory or bool(protected_titles) or any(
        text and not text.strip() for entry in export_entries for text in entry[1]
    )
    total_texts = sum(sum(bool(texto.strip()) for texto in entry[1]) - len(entry[-1]) for entry in export_entries)
    reused_count = 0
    new_count = 0
    plan_files: list[dict] = []
    ui_terms: dict[int, tuple[str, str, str, list[str]]] = {}
    txt_line = 0

    with translations_path.open("w", encoding="utf-8-sig") as f_txt, placeholders_path.open(
        "w", encoding="utf-8-sig"
    ) as f_ph:
        for i, (relpath, textos, placeholders, speakers, ui_labels, title_slots) in enumerate(export_entries):
            chave_arquivo = f"ARQUIVO_{i:03d}"
            mapa_arquivos[chave_arquivo] = relpath
            visible_texts: list[str] = []
            visible_placeholders: list[list[str]] = []
            visible_labels: dict[int, str] = {}
            plan_items: list[dict] = []

            for idx_t, texto in enumerate(textos):
                phs = placeholders[idx_t]
                if idx_t in title_slots:
                    plan_items.append({"status": GAME_TITLE_STATUS, "source": texto, "placeholders": phs})
                    continue
                # Voice comments and whitespace-only strings keep their original slot.
                if not texto.strip():
                    plan_items.append(
                        {
                            "status": "skip",
                            "source": texto,
                            "placeholders": phs,
                        }
                    )
                    continue
                label = ui_labels.get(idx_t)
                ui_label = label is not None
                hash_value = _source_hash(texto, ui_label=ui_label)
                speaker = speakers[idx_t]
                memory_entry = _memory_entry_for_source(
                    memory, texto, hash_value, speaker, phs, allow_speaker_memory=not conflict, ui_label=ui_label,
                ) if memory and not (ui_label and preserves_date(relpath, texto, phs)) else None
                if memory_entry is not None:
                    reused_count += 1
                    plan_items.append(
                        {
                            "status": "memory",
                            "source": texto,
                            "hash": hash_value,
                            "speaker": speaker,
                            "translation": memory_entry["translation"],
                            "placeholders": phs,
                            **({"ui_label": True} if ui_label else {}),
                        }
                    )
                    continue

                new_count += 1
                if label is not None:
                    visible_labels[len(visible_texts)] = label
                visible_texts.append(texto)
                visible_placeholders.append(phs)
                plan_items.append(
                    {
                        "status": "new",
                        "source": texto,
                        "hash": hash_value,
                        "speaker": speaker,
                        "new_index": len(visible_texts) - 1,
                        "placeholders": phs,
                        **({"ui_label": True} if ui_label else {}),
                    }
                )

            plan_files.append({"key": chave_arquivo, "relpath": relpath, "items": plan_items})
            output_texts = visible_texts if use_plan else textos
            output_placeholders = visible_placeholders if use_plan else placeholders
            output_labels = visible_labels if use_plan else ui_labels

            f_txt.write(f"=== {chave_arquivo} ===\n")
            txt_line += 1
            for idx_t, texto in enumerate(output_texts):
                if idx_t in output_labels:
                    ui_terms[txt_line] = (chave_arquivo, texto, output_labels[idx_t], output_placeholders[idx_t])
                f_txt.write(texto + "\n\n")
                txt_line += len((texto + "\n\n").splitlines())
            if not output_texts:
                f_txt.write("\n\n")
                txt_line += 2

            f_ph.write(f"=== {chave_arquivo} ===\n")
            for phs in output_placeholders:
                f_ph.write("|||".join(phs) + "\n")
            f_ph.write("\n")

    with map_path.open("w", encoding="utf-8") as f_map:
        json.dump(mapa_arquivos, f_map, indent=4, ensure_ascii=False)

    generated_files = [str(translations_path), str(placeholders_path), str(map_path)]
    terms_path = workspace / UI_TERMS_FILENAME
    if ui_terms:
        terms_path.write_text(json.dumps(ui_terms, ensure_ascii=False), encoding="utf-8")
        generated_files.append(str(terms_path))
    else:
        terms_path.unlink(missing_ok=True)
    warnings: list[str] = []
    if use_plan:
        plan = {
            "schema_version": 1,
            "game_key": _memory_game_key(project),
            "use_translation_memory": use_translation_memory,
            **({"memory_path": str(_memory_path_for_project(project))} if use_translation_memory else {}),
            "total_texts": total_texts,
            "reused_count": reused_count,
            "new_count": new_count,
            "created_at": _utc_now_iso(),
            "files": plan_files,
        }
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        generated_files.append(str(plan_path))
    else:
        _remove_export_plan(workspace)
    if use_translation_memory:
        warnings.append(f"Memória Ren'Py: {total_texts} fala(s), {reused_count} reaproveitada(s), {new_count} nova(s).")

    export_report = {
        "total": total_texts,
        "reused": reused_count,
        "new": new_count,
        "protected_titles": protected_titles,
        "files": [
            {"path": entry["relpath"], "new": sum(item["status"] == "new" for item in entry["items"])}
            for entry in plan_files
        ],
    }
    try:
        from .renpy_review import record_history
        record_history(workspace, project, "exportação", export_report)
    except OSError as exc:
        warnings.append(f"Não foi possível salvar o histórico: {exc}")
    return JobResult(
        success=True,
        message=f"Exportação Ren'Py concluída ({len(export_entries)} arquivos).",
        warnings=warnings,
        generated_files=generated_files,
        report=export_report,
    )


def new_sources_from_plan(workspace_dir: str | Path) -> dict[str, list[str]] | None:
    plan = _load_export_plan(Path(workspace_dir))
    if plan is None:
        return None
    sources: dict[str, list[str]] = {}
    for file_entry in plan.get("files", []):
        if not isinstance(file_entry, dict):
            continue
        key = str(file_entry.get("key") or "")
        items = file_entry.get("items")
        if not key or not isinstance(items, list):
            continue
        sources[key] = [str(item.get("source") or "") for item in items
                        if isinstance(item, dict) and item.get("status") == "new"]
    return sources


def expected_new_counts_from_plan(workspace_dir: str | Path) -> dict[str, int] | None:
    sources = new_sources_from_plan(workspace_dir)
    return {key: len(rows) for key, rows in sources.items()} if sources is not None else None


def _legacy_spacing_tail(sources: list[str], count: int) -> list[str]:
    """Recover old TXT slots trimmed by the reader, but never missing dialogue."""
    tail = sources[count:]
    return tail if all(source and not source.strip() for source in tail) else []


def _build_full_translations_from_plan(
    plan: dict,
    t_map: dict[str, list[str]],
) -> tuple[dict[str, list[str]], dict[str, list[list[str]]], list[str]]:
    full_translations: dict[str, list[str]] = {}
    full_placeholders: dict[str, list[list[str]]] = {}
    warnings: list[str] = []

    for file_entry in plan.get("files", []):
        if not isinstance(file_entry, dict):
            continue
        key = str(file_entry.get("key") or "")
        items = file_entry.get("items")
        if not key or not isinstance(items, list):
            continue

        new_translations = t_map.get(key, [])
        new_sources = [str(item.get("source") or "") for item in items
                       if isinstance(item, dict) and item.get("status") == "new"]
        new_translations = [*new_translations, *_legacy_spacing_tail(new_sources, len(new_translations))]
        new_cursor = 0
        full_translations[key] = []
        full_placeholders[key] = []

        for item in items:
            if not isinstance(item, dict):
                continue
            placeholders = item.get("placeholders")
            if not isinstance(placeholders, list):
                placeholders = []
            clean_placeholders = [str(ph) for ph in placeholders]
            status = item.get("status")

            if status in {"skip", GAME_TITLE_STATUS}:
                translation = str(item.get("source") or "")
            elif status == "memory":
                translation = str(item.get("source") or "") if _invalid_plan_memory(item) else item["translation"]
            else:
                if new_cursor >= len(new_translations):
                    translation = str(item.get("source") or "")
                    warnings.append(f"Chave {key}: tradução nova ausente no índice {new_cursor}; usando texto original.")
                else:
                    translation = new_translations[new_cursor]
                new_cursor += 1

            full_translations[key].append(_repair_translation_text(str(item.get("source") or ""), translation))
            full_placeholders[key].append(clean_placeholders)

        if new_cursor < len(new_translations):
            warnings.append(
                f"Chave {key}: {len(new_translations) - new_cursor} tradução(ões) extra(s) ignorada(s)."
            )

    return full_translations, full_placeholders, warnings


def _update_translation_memory_from_import(
    project: Path,
    plan: dict,
    full_translations: dict[str, list[str]],
) -> Path:
    memory = _load_translation_memory(project)
    entries = memory.setdefault("entries", {})
    now = _utc_now_iso()

    for file_entry in plan.get("files", []):
        if not isinstance(file_entry, dict):
            continue
        key = str(file_entry.get("key") or "")
        relpath = str(file_entry.get("relpath") or "")
        items = file_entry.get("items")
        translations = full_translations.get(key, [])
        if not key or not isinstance(items, list):
            continue

        for idx, item in enumerate(items):
            if not isinstance(item, dict) or idx >= len(translations):
                continue
            source = str(item.get("source") or "")
            if not source.strip() or item.get("status") == GAME_TITLE_STATUS or _invalid_plan_memory(item):
                continue
            ui_label = item.get("ui_label") is True
            if ui_label and preserves_date(relpath, source, item.get("placeholders") or []):
                continue
            entry_hash = _source_hash(source, ui_label=ui_label)
            variants = {} if ui_label else _speaker_variants(memory, entry_hash)
            if variants:
                approved = variants.get(item.get("speaker"))
                if (item.get("status") == "memory" and isinstance(approved, dict)
                        and approved.get("source") == source
                        and approved.get("translation") == translations[idx]
                        and approved.get("placeholders") == item.get("placeholders")):
                    approved["use_count"] = int(approved.get("use_count") or 0) + 1
                    approved["last_relpath"] = relpath
                    approved["updated_at"] = now
                continue
            previous = entries.get(entry_hash)
            if not isinstance(previous, dict):
                previous = {}
            created_at = str(previous.get("created_at") or now)
            raw_use_count = previous.get("use_count")
            use_count = raw_use_count if isinstance(raw_use_count, int) else 0
            placeholders = item.get("placeholders")
            if not isinstance(placeholders, list):
                placeholders = []
            entries[entry_hash] = {
                "source": source,
                "translation": translations[idx],
                "placeholders": [str(ph) for ph in placeholders],
                "last_relpath": relpath,
                "use_count": use_count + 1,
                "created_at": created_at,
                "updated_at": now,
            }

    memory["game_key"] = _memory_game_key(project)
    if not isinstance(memory.get("project_identity"), dict):
        memory["project_identity"] = _project_identity(project)
    memory["created_at"] = str(memory.get("created_at") or now)
    memory["updated_at"] = now
    return _save_translation_memory(project, memory)


def importar_renpy(
    project_dir: str | Path,
    workspace_dir: str | Path,
    translated_txt_path: str | Path,
    criar_backup: bool = False,
) -> JobResult:
    project = Path(project_dir)
    workspace = ensure_directory(workspace_dir)
    translated_path = Path(translated_txt_path)
    placeholders_path = workspace / PLACEHOLDERS_FILENAME
    map_path = workspace / MAP_FILENAME
    log_path = workspace / IMPORT_LOG_FILENAME

    if not translated_path.exists():
        return JobResult(success=False, message=f"Arquivo traduzido não encontrado: {translated_path}")
    if not placeholders_path.exists():
        return JobResult(success=False, message=f"Arquivo não encontrado: {placeholders_path}")
    if not map_path.exists():
        return JobResult(success=False, message=f"Arquivo não encontrado: {map_path}")

    t_map = carregar_traducoes_global(translated_path)
    p_map = carregar_placeholders_global(placeholders_path)
    plan = _load_export_plan(workspace)
    plan_warnings: list[str] = []
    if plan is not None:
        if plan.get("game_key") != _memory_game_key(project):
            return JobResult(
                success=False,
                message=(
                    "O plano de memória Ren'Py não pertence ao projeto selecionado. "
                    "Execute uma nova exportação antes de importar."
                ),
            )
        t_map, p_map, plan_warnings = _build_full_translations_from_plan(plan, t_map)

    with map_path.open("r", encoding="utf-8") as f_map:
        mapa_arquivos: dict[str, str] = json.load(f_map)

    if plan_warnings:
        return JobResult(success=False, message="Importação cancelada: o TXT não corresponde ao plano de exportação.\n" + "\n".join(plan_warnings))

    warnings: list[str] = []

    targets: list[Path] = []
    key_to_target: dict[str, Path] = {}
    for chave, relpath in mapa_arquivos.items():
        full = (project / relpath).resolve()
        if not full.is_relative_to(project.resolve()):
            return JobResult(success=False, message=f"Importação cancelada: caminho fora do projeto: {relpath}")
        if full.exists() and full.is_file():
            targets.append(full)
            key_to_target[chave] = full
        else:
            return JobResult(success=False, message=f"Importação cancelada: arquivo mapeado não encontrado: {relpath}")

    backup_dir: Path | None = None
    staged: list[tuple[Path, Path, bytes]] = []
    file_reports: list[dict] = []
    committed: list[str] = []
    plan_by_key = {entry.get("key"): entry for entry in plan.get("files", []) if isinstance(entry, dict)} if plan else {}
    titles, title_candidates = _game_title_values(project), _game_title_candidates(project)
    try:
        with log_path.open("w", encoding="utf-8") as log:
            for chave, full in key_to_target.items():
                if chave not in t_map or chave not in p_map:
                    raise ValueError(f"Faltam traduções ou placeholders para {mapa_arquivos[chave]} ({chave}).")
                # The legacy placeholder format has an extra empty separator at the end of each block.
                if plan is None and len(p_map[chave]) == len(t_map[chave]) + 1 and not p_map[chave][-1]:
                    p_map[chave].pop()
                if len(t_map[chave]) != len(p_map[chave]):
                    raise ValueError(f"{mapa_arquivos[chave]}: quantidade de traduções e placeholders não corresponde.")
                items = plan_by_key.get(chave, {}).get("items", [])
                title_slots: set[int] = set()
                sources, source_placeholders, speakers = _extract_text_slots(
                    full, title_slots=title_slots, titles=titles, title_candidates=title_candidates,
                )
                if plan is not None:
                    if (sources != [item.get("source", "") for item in items] or source_placeholders != p_map[chave]
                            or any("speaker" in item and item["speaker"] != speaker
                                   for item, speaker in zip(items, speakers))):
                        raise ValueError(f"{mapa_arquivos[chave]} mudou desde a exportação. Exporte novamente.")
                if len(sources) != len(t_map[chave]) or source_placeholders != p_map[chave]:
                    raise ValueError(f"Estrutura ou placeholders de {mapa_arquivos[chave]} não correspondem à exportação.")
                for item in items:
                    if item.get("status") == "new" and not item["source"].strip():
                        item["status"] = "skip"
                title_slots.update(index for index, item in enumerate(items) if item.get("status") == GAME_TITLE_STATUS)
                for index in title_slots:
                    t_map[chave][index] = sources[index]
                    if items:
                        items[index]["status"] = GAME_TITLE_STATUS
                file_warnings: list[str] = []
                invalid_memory = {index for index, item in enumerate(items) if _invalid_plan_memory(item)}
                file_warnings.extend(f"{mapa_arquivos[chave]}, item {index + 1}: {MEMORY_FALLBACK_NOTICE}"
                                     for index in sorted(invalid_memory))
                for index, (source, translation) in enumerate(zip(sources, t_map[chave])):
                    if index in title_slots or (items and items[index].get("status") == "skip"):
                        continue
                    if plan is None:
                        translation = t_map[chave][index] = _repair_translation_text(source, translation)
                    if Counter(_PLACEHOLDER_CODE.findall(source)) != Counter(_PLACEHOLDER_CODE.findall(translation)):
                        raise ValueError(f"Placeholders alterados em {mapa_arquivos[chave]}, item {index + 1}.")
                    try:
                        notices = _validate_translation_fragment(translation, p_map[chave][index])
                    except ValueError as exc:
                        raise ValueError(f"{mapa_arquivos[chave]}, item {index + 1}: {exc}.") from exc
                    for notice in notices:
                        file_warnings.append(f"{mapa_arquivos[chave]}, item {index + 1}: {notice}.")
                warnings.extend(file_warnings)
                for warning in file_warnings:
                    log.write(f"[AVISO] {warning}\n")
                original_hash = hashlib.sha256(full.read_bytes()).digest()
                with tempfile.NamedTemporaryFile(prefix=".tradutores_", suffix=".tmp", dir=full.parent, delete=False) as temp:
                    temporary = Path(temp.name)
                staged.append((full, temporary, original_hash))
                file_log = io.StringIO()
                skipped = {index for index, item in enumerate(items) if item.get("status") == "skip"}
                reintegrar(full, t_map[chave], p_map[chave], file_log, output_path=temporary,
                           skipped=skipped, title_slots=title_slots)
                output = file_log.getvalue()
                log.write(output)
                if "[FALHA DE TAG]" in output:
                    raise ValueError(f"Placeholder inválido em {mapa_arquivos[chave]}; consulte o log.")
                temporary.read_text(encoding="utf-8-sig")
                shutil.copymode(full, temporary)
                applied_indices: set[int] = set()
                for match in re.finditer(r"\[OK\].*?idx (\d+)(?:\.\.(\d+))?", output):
                    applied_indices.update(range(int(match.group(1)), int(match.group(2) or match.group(1)) + 1))
                if plan is not None:
                    expected = {index for index, item in enumerate(items) if item.get("status") != "skip"}
                    if expected != applied_indices:
                        missing = sorted(expected - applied_indices)
                        extra = sorted(applied_indices - expected)
                        log.write(f"[ERRO] {mapa_arquivos[chave]}: {len(missing)} índice(s) ausente(s) {missing[:20]}; "
                                  f"{len(extra)} inesperado(s) {extra[:20]} (índices começam em 0).\n")
                        raise ValueError(f"Nem todas as falas de {mapa_arquivos[chave]} puderam ser aplicadas; consulte o log.")
                reused = sum(1 for index in applied_indices - invalid_memory if index < len(items) and items[index].get("status") == "memory")
                file_reports.append({"path": mapa_arquivos[chave], "applied": len(applied_indices - title_slots), "reused": reused if plan is not None else None,
                                     "memory_fallbacks": len(invalid_memory), "warnings": file_warnings})
            if criar_backup and targets:
                backup_dir = create_backup_snapshot("renpy", project, workspace, targets)
            for full, _temporary, original_hash in staged:
                if hashlib.sha256(full.read_bytes()).digest() != original_hash:
                    raise ValueError(f"{full} foi alterado durante a importação. Exporte novamente.")
            for full, temporary, _original_hash in staged:
                os.replace(temporary, full)
                committed.append(str(full))
    except (OSError, ValueError, UnicodeError) as exc:
        partial = f" Arquivos já substituídos: {', '.join(committed)}." if committed else " Nenhum arquivo do jogo foi substituído."
        backup_note = f" Backup: {backup_dir}." if backup_dir else " Nenhum backup disponível."
        return JobResult(success=False, message=f"Importação cancelada: {exc}.{partial}{backup_note}", log_file=str(log_path))
    finally:
        for _full, temporary, _original_hash in staged:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    memory_path: Path | None = None
    if plan is not None and plan.get("use_translation_memory", True):
        try:
            memory_path = _update_translation_memory_from_import(project, plan, t_map)
        except OSError as exc:
            warnings.append(f"Não foi possível atualizar a memória Ren'Py: {exc}")

    message = "Importação Ren'Py concluída."
    fallback_count = sum(entry["memory_fallbacks"] for entry in file_reports)
    if fallback_count:
        message += f" {fallback_count} entrada(s) da memória inválida(s) ficaram no idioma original. Exporte novamente com a memória ligada para traduzi-las."
    if backup_dir:
        message += f" Backup criado em: {backup_dir}"
    if memory_path:
        message += f" Memória atualizada em: {memory_path}"

    report_path = workspace / "renpy_import_report.json"
    report = {"files": file_reports, "backup": str(backup_dir) if backup_dir else None, "warnings": warnings}
    try:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        warnings.append(f"Não foi possível salvar o relatório: {exc}")
    try:
        from .renpy_review import record_history
        record_history(workspace, project, "importação", report)
    except OSError as exc:
        warnings.append(f"Não foi possível salvar o histórico: {exc}")
    return JobResult(
        success=True,
        message=message,
        warnings=warnings,
        generated_files=[str(log_path), str(report_path)] if report_path.exists() else [str(log_path)],
        log_file=str(log_path),
        report=report,
    )
