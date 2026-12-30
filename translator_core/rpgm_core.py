from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, TextIO

from .models import JobResult
from . import rpgm_display, rpgm_memory, rpgm_plugin_schema
from .title_policy import is_game_title_key
from .utils import create_backup_snapshot, ensure_directory

IGNORAR_ARQUIVOS = ["System.json", "Tilesets.json", "Animations.json"]

TRANSLATIONS_FILENAME = "rpgm_translations.txt"
PLACEHOLDERS_FILENAME = "rpgm_placeholders.txt"
MAP_FILENAME = "rpgm_mapa_arquivos.json"
IMPORT_LOG_FILENAME = "rpgm_import_log.txt"
SAFE_EXPORT_FILENAME = "rpgm_safe_export.json"
VXACE_PLAN_FILENAME = "vxace_export_plan.json"
EXPORT_REPORT_FILENAME = "rpgm_export_report.json"
IMPORT_REPORT_FILENAME = "rpgm_import_report.json"
PLUGIN_LABELS_BLOCK = "js/plugins.js"
RPGM_DIALOGUE_WRAP_LIMIT = 78
_PLACEHOLDER_ROW_PREFIX = "JSON:"
_PLACEHOLDER_TOKEN_RE = re.compile(r"\[PLACEHOLDER_\d+\]")
_LEGACY_DATA = {".rxdata": "XP", ".rvdata": "VX", ".rvdata2": "VX Ace"}
_LEGACY_PROJECTS = {".rxproj": "XP", ".rvproj": "VX", ".rvproj2": "VX Ace"}
_LEGACY_PACKAGES = {".rgssad": "XP", ".rgss2a": "VX", ".rgss3a": "VX Ace"}
RGSS_VERSIONS = frozenset(_LEGACY_DATA.values())
_SAFE_DATA_FILES = frozenset({
    "Actors.json", "Armors.json", "Classes.json", "Enemies.json", "Items.json", "Skills.json",
    "States.json", "Weapons.json", "System.json", "CommonEvents.json", "Troops.json",
})

OVERLAY_PLUGIN_NAME = "InterfaceTradutoresOverlay"
OVERLAY_PLUGIN_FILENAME = f"{OVERLAY_PLUGIN_NAME}.js"

_SCRIPT_PHRASE_RE = re.compile(r'"([^"]{3,})"')
_TECHNICAL_FILE_EXT_RE = re.compile(
    r"\.(png|jpe?g|gif|webp|svg|bmp|ico|mp3|ogg|wav|m4a|webm|mp4|avi|mov|"
    r"json|js|css|ttf|otf|woff2?|rpgmvp|rpgmvm|rpgmvo|rpgmvv|exe|dll)(?:$|\?)",
    flags=re.IGNORECASE,
)
_URL_RE = re.compile(r"^(https?://|www\.)", flags=re.IGNORECASE)
_HEX_COLOR_RE = re.compile(r"^#?[0-9a-f]{6}(?:[0-9a-f]{2})?$", flags=re.IGNORECASE)
_HAS_LETTER_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]")
_PLUGIN_ASSIGN_RE = re.compile(r"\$plugins\s*=\s*(\[[\s\S]*\])\s*;?", flags=re.MULTILINE)
_RPGMAKER_VERSION_RE = re.compile(
    r"""^\s*Utils\.RPGMAKER_VERSION\s*=\s*["'](\d+(?:\.\d+){1,3})["']\s*;?\s*$""",
    flags=re.MULTILINE,
)

_GENERIC_TECHNICAL_KEYS = {
    "path",
    "filepath",
    "filename",
    "folder",
    "directory",
    "dir",
    "src",
    "url",
    "class",
    "type",
    "plugin",
    "pluginname",
    "script",
    "command",
    "eventid",
    "switchid",
    "variableid",
    "actorid",
    "enemyid",
    "id",
    "code",
    "hash",
    "uuid",
}

_ASSET_KEY_TOKENS = {
    "img",
    "image",
    "picture",
    "sprite",
    "icon",
    "face",
    "character",
    "battler",
    "tileset",
    "parallax",
    "background",
    "bg",
    "bgm",
    "bgs",
    "se",
    "me",
    "voice",
    "audio",
    "sound",
    "video",
    "movie",
    "windowskin",
    "filename",
    "filepath",
}

_GENERIC_ALLOWED_KEY_TOKENS = {
    "text",
    "title",
    "subtitle",
    "label",
    "caption",
    "message",
    "content",
    "description",
    "desc",
    "hint",
    "help",
    "prompt",
    "question",
    "answer",
    "option",
    "choice",
    "header",
    "body",
    "name",
    "display",
    "displayname",
    "displaytext",
    "appname",
    "username",
    "notification",
}

_GENERIC_BLOCKED_KEY_TOKENS = {
    "debug",
    "preset",
    "command",
    "condition",
    "event",
    "switch",
    "variable",
    "map",
    "scene",
    "container",
    "layout",
    "style",
    "animation",
    "duration",
    "opacity",
    "rotation",
    "margins",
    "corner",
    "fill",
    "stroke",
    "outline",
    "font",
    "weight",
    "size",
    "width",
    "height",
    "tint",
    "color",
    "alpha",
    "x",
    "y",
    "z",
    "root",
    "center",
    "left",
    "right",
    "top",
    "bottom",
    "shadow",
    "field",
    "keyframe",
    "script",
    "code",
}

_TECHNICAL_TEXT_RE = re.compile(
    r"("
    r"@pkd_|"
    r"galv\.|"
    r"foldername:|"
    r"imagename:|"
    r"fillcolor:|"
    r"strokewidth:|"
    r"strokecolor:|"
    r"strokealpha:|"
    r"keyframes:|"
    r"duration:|"
    r"field:|"
    r"clickse:|"
    r"keyboardkey:|"
    r"tint:|"
    r"overtint:|"
    r"activetint:|"
    r"margins:|"
    r"keepaspect|"
    r"\b\d+\s*(hdp|dp)\b|"
    r"^\s*\|\|\s*$|"
    r"^\s*>\s+|"
    r"^\s*=+|"
    r"^\s*(center|shadow|left|right|top|bottom|root)\s*$"
    r")",
    flags=re.IGNORECASE,
)


@dataclass
class _TextTarget:
    protected_text: str
    placeholders: list[str]
    apply: Callable[[str], None]
    context: tuple = ()
    choice: tuple = ()
    document: bool = False
    schema: bool = False


def expected_workspace_files() -> list[str]:
    return [TRANSLATIONS_FILENAME, PLACEHOLDERS_FILENAME, MAP_FILENAME]


def _iter_rpgm_json_files(data_dir: Path, *, system_terms: bool = False) -> list[Path]:
    return sorted(
        [
            path
            for path in data_dir.rglob("*.json")
            if path.is_file() and (path.name not in IGNORAR_ARQUIVOS
                                   or (system_terms and path == data_dir / "System.json"))
        ],
        key=lambda path: path.relative_to(data_dir).as_posix().lower(),
    )


def _portable_runtime_root(project: Path) -> Path | None:
    runtime = project / "Files"
    markers = (runtime / "index.html", runtime / "data" / "System.json")
    cores = (runtime / "js" / filename for filename in ("rmmz_core.js", "rpg_core.js"))
    root = project.resolve()

    def local_file(path: Path) -> bool:
        return path.is_file() and path.resolve().is_relative_to(root)

    if all(map(local_file, markers)) and any(map(local_file, cores)):
        return runtime
    return None


def rpgm_data_candidates(project: Path) -> tuple[Path, ...]:
    candidates = (project / "www" / "data", project / "data")
    if portable := _portable_runtime_root(project):
        candidates += (portable / "data",)
    return (*candidates, project)


def resolve_rpgm_data_dir(project_dir: str | Path) -> Path | None:
    project = Path(project_dir)
    if not project.exists() or not project.is_dir():
        return None

    for candidate in rpgm_data_candidates(project):
        if candidate.is_dir() and _iter_rpgm_json_files(candidate, system_terms=True):
            return candidate

    return None


def describe_rpgm_data_dir(project_dir: str | Path, data_dir: str | Path) -> str:
    project = Path(project_dir).resolve()
    data = Path(data_dir).resolve()

    try:
        relative = data.relative_to(project)
    except ValueError:
        return str(data)

    text = relative.as_posix()
    return text if text != "." else "(pasta selecionada)"


def resolve_rpgm_runtime_root(project_dir: str | Path) -> Path | None:
    project = Path(project_dir)
    data_dir = resolve_rpgm_data_dir(project)

    candidates: list[Path] = [project, project / "www"]
    if data_dir is not None:
        candidates.append(data_dir.parent)
        if data_dir.parent.name.lower() in ("www", "files"):
            candidates.append(data_dir.parent.parent)
    if project.name.lower() == "data":
        candidates.append(project.parent)

    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate.resolve()) if candidate.exists() else str(candidate)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)

    for candidate in unique:
        js_dir = candidate / "js"
        plugins_js = js_dir / "plugins.js"
        if js_dir.exists() and js_dir.is_dir() and plugins_js.exists() and plugins_js.is_file():
            return candidate

    return None


def detectar_runtime_rpgm(project_dir: str | Path) -> str | None:
    runtime_root = resolve_rpgm_runtime_root(project_dir)
    if runtime_root is None:
        return None

    js_dir = runtime_root / "js"
    if (js_dir / "rmmz_core.js").exists():
        return "mz"
    if (js_dir / "rpg_core.js").exists():
        return "mv"
    return None


def detectar_versao_rpgm(project_dir: str | Path) -> str | None:
    """Read the runtime identity from the game scripts without executing them."""
    project = Path(project_dir)
    roots = (project, project / "www", project.parent) if project.name.lower() == "data" else (project, project / "www")
    if portable := _portable_runtime_root(project):
        roots += (portable,)
    for runtime, filename in (("MZ", "rmmz_core.js"), ("MV", "rpg_core.js")):
        for root in roots:
            path = root / "js" / filename
            try:
                with path.open(encoding="utf-8-sig") as script:
                    version = _RPGMAKER_VERSION_RE.search(script.read(8192))
            except (OSError, UnicodeError):
                continue
            return f"{runtime} {version[1]}" if version else runtime
    root = project.parent if project.name.lower() == "data" else project
    for directory, extensions, only_standard in ((root, _LEGACY_PROJECTS, False),
                                                 (root / "Data", _LEGACY_DATA, True),
                                                 (project, _LEGACY_DATA, True),
                                                 (root, _LEGACY_PACKAGES, False)):
        try:
            versions = {extensions[path.suffix.lower()] for path in directory.iterdir()
                        if path.suffix.lower() in extensions and path.is_file()
                        and (not only_standard or path.stem.lower() in ("system", "scripts", "mapinfos"))}
        except OSError:
            continue
        if len(versions) == 1:
            return versions.pop()
        if len(versions) > 1:
            return None
    return None


def _write_report(workspace: Path, filename: str, report: dict, warnings: list[str]) -> Path | None:
    path = workspace / filename
    try:
        _write_rpgm_file(path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    except OSError as exc:
        warnings.append(f"Não foi possível gravar o relatório RPG Maker: {exc}")
        return None
    return path


def _export_report(project: Path, report_files: dict[str, dict], plugins: dict) -> dict:
    files = list(report_files.values())
    return {"project": str(project.resolve()), "files": files, "plugins": plugins,
            "schema_texts": sum(item.get("schema_texts", 0) for item in files),
            "unrecognized_plugin_commands": sum(item.get("unrecognized_plugin_commands", 0) for item in files),
            **{key: sum(item[key] for item in files) for key in ("total", "new", "reused")}}


def _planned_schemas(data_dir: Path, manifest: dict):
    if "plugin_schemas" not in manifest:
        return None
    expected = manifest["plugin_schemas"]
    if not isinstance(expected, dict):
        raise ValueError("Plano de esquemas de plugin inválido. Exporte novamente.")
    schemas = rpgm_plugin_schema.Schemas(data_dir, expected)
    schemas.verify()
    return schemas


def _overlay_plugin_source() -> str:
    return r"""/*:
 * @target MV MZ
 * @plugindesc Interface Tradutores - Overlay de texto para diálogo (MV/MZ)
 * @author Interface Tradutores
 */
(() => {
  "use strict";

  const STORAGE_KEY = "InterfaceTradutoresOverlay:v1";
  const DEFAULTS = {
    fontSize: 28,
    lineHeight: 36,
    wrapLimit: 78,
    visibleRows: 4,
    panelOpen: false
  };

  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const rtrim = (value) => String(value).replace(/\s+$/, "");
  const ltrim = (value) => String(value).replace(/^\s+/, "");

  const protectTokens = (text) => {
    const tokens = [];
    const safe = String(text).replace(
      /\\[A-Za-z_]+(?:\[[^\]]+\])?|\\[\\><\^._\|!\$\{\}\[\]]|<[^>]+>/g,
      (m) => {
        const idx = tokens.push(m) - 1;
        return `__ITPH_${idx}__`;
      }
    );
    return { safe, tokens };
  };

  const restoreTokens = (text, tokens) => {
    let result = String(text);
    tokens.forEach((token, idx) => {
      result = result.split(`__ITPH_${idx}__`).join(token);
    });
    return result;
  };

  const wrapTextByLimit = (text, limit) => {
    const numeric = Number(limit) || 0;
    if (!text || numeric <= 0) return text;

    const rows = String(text).split("\n");
    const wrapped = rows.map((row) => {
      if (row.length <= numeric) return row;

      const protectedRow = protectTokens(row);
      const parts = protectedRow.safe.split(/(\s+)/);
      const lines = [];
      let current = "";

      for (const part of parts) {
        if (!part) continue;
        const candidate = current ? current + part : part;
        if (current && !/^\s+$/.test(part) && candidate.length > numeric) {
          lines.push(rtrim(current));
          current = ltrim(part);
        } else {
          current = candidate;
        }
      }

      if (current.trim()) {
        lines.push(rtrim(current));
      }

      return restoreTokens(lines.join("\n"), protectedRow.tokens);
    });

    return wrapped.join("\n");
  };

  const loadSettings = () => {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return { ...DEFAULTS };
      const parsed = JSON.parse(raw);
      return {
        fontSize: clamp(Number(parsed.fontSize) || DEFAULTS.fontSize, 16, 64),
        lineHeight: clamp(Number(parsed.lineHeight) || DEFAULTS.lineHeight, 24, 96),
        wrapLimit: clamp(Number(parsed.wrapLimit) || DEFAULTS.wrapLimit, 28, 140),
        visibleRows: clamp(Number(parsed.visibleRows) || DEFAULTS.visibleRows, 2, 8),
        panelOpen: Boolean(parsed.panelOpen)
      };
    } catch (_err) {
      return { ...DEFAULTS };
    }
  };

  const saveSettings = (settings) => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
    } catch (_err) {
      // sem bloqueio
    }
  };

  const state = {
    settings: loadSettings(),
    uiCreated: false,
    pendingWindowRefresh: false
  };

  const messageWindow = () => {
    const scene = SceneManager._scene;
    if (!scene || !scene._messageWindow) return null;
    return scene._messageWindow;
  };

  const isMessageActive = () => {
    const win = messageWindow();
    if (!win) return false;
    if (win._textState && typeof win._textState.index === "number") return true;
    if (typeof $gameMessage !== "undefined" && $gameMessage && typeof $gameMessage.isBusy === "function") {
      try {
        if ($gameMessage.isBusy()) return true;
      } catch (_err) {
        // compatibilidade
      }
    }
    return false;
  };

  const refreshMessageWindow = () => {
    const win = messageWindow();
    if (!win) return false;
    if (isMessageActive()) {
      state.pendingWindowRefresh = true;
      return false;
    }
    state.pendingWindowRefresh = false;
    // Refresh seguro: evita recriar/reiniciar a mensagem atual, o que pode
    // apagar o texto em alguns runtimes (MV/MZ antigos/modificados).
    if (typeof win.resetFontSettings === "function") {
      try {
        win.resetFontSettings();
      } catch (_err) {
        // Mantém compatibilidade.
      }
    }
    if (typeof win.updatePlacement === "function") {
      win.updatePlacement();
    }
    // Em alguns runtimes, limpar e redesenhar durante mensagem ativa apaga o texto.
    // Por segurança, as mudanças ficam garantidas para o próximo diálogo.
    return true;
  };

  const applyChange = (key, value) => {
    state.settings[key] = value;
    saveSettings(state.settings);
    refreshMessageWindow();
  };

  const bindOverlayInputGuards = (element) => {
    if (!element) return;
    const events = [
      "mousedown",
      "mouseup",
      "click",
      "dblclick",
      "pointerdown",
      "pointerup",
      "touchstart",
      "touchend",
      "touchmove",
      "wheel",
      "contextmenu"
    ];
    events.forEach((eventName) => {
      element.addEventListener(eventName, (event) => {
        event.stopPropagation();
        if (typeof event.stopImmediatePropagation === "function") {
          event.stopImmediatePropagation();
        }
      });
    });
  };

  const createSliderRow = (panel, label, key, min, max, step) => {
    const row = document.createElement("div");
    row.style.marginBottom = "8px";

    const title = document.createElement("div");
    title.style.font = "12px sans-serif";
    title.style.marginBottom = "2px";
    title.textContent = `${label}: ${state.settings[key]}`;

    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = String(min);
    slider.max = String(max);
    slider.step = String(step);
    slider.value = String(state.settings[key]);
    slider.style.width = "170px";
    slider.addEventListener("input", () => {
      const numericValue = Number(slider.value);
      title.textContent = `${label}: ${numericValue}`;
      applyChange(key, numericValue);
    });

    row.appendChild(title);
    row.appendChild(slider);
    panel.appendChild(row);
  };

  const ensureUi = () => {
    if (state.uiCreated) return;
    state.uiCreated = true;

    const button = document.createElement("button");
    button.id = "it-overlay-toggle";
    button.type = "button";
    button.style.position = "fixed";
    button.style.width = "18px";
    button.style.height = "18px";
    button.style.padding = "0";
    button.style.border = "1px solid rgba(255,255,255,0.75)";
    button.style.borderRadius = "999px";
    button.style.background = "rgba(15,15,20,0.55)";
    button.style.cursor = "pointer";
    button.style.zIndex = "2147483647";
    button.style.display = "none";
    button.title = "Ajuste de texto";

    const panel = document.createElement("div");
    panel.id = "it-overlay-panel";
    panel.style.position = "fixed";
    panel.style.width = "190px";
    panel.style.padding = "8px 10px";
    panel.style.borderRadius = "8px";
    panel.style.background = "rgba(16,18,24,0.92)";
    panel.style.border = "1px solid rgba(255,255,255,0.18)";
    panel.style.color = "#f3f6ff";
    panel.style.zIndex = "2147483647";
    panel.style.display = state.settings.panelOpen ? "block" : "none";
    panel.style.userSelect = "none";

    createSliderRow(panel, "Fonte", "fontSize", 16, 64, 1);
    createSliderRow(panel, "Altura linha", "lineHeight", 24, 96, 1);
    createSliderRow(panel, "Quebra (wrap)", "wrapLimit", 28, 140, 1);
    createSliderRow(panel, "Linhas visíveis", "visibleRows", 2, 8, 1);

    button.addEventListener("click", () => {
      state.settings.panelOpen = !state.settings.panelOpen;
      saveSettings(state.settings);
      panel.style.display = state.settings.panelOpen ? "block" : "none";
    });

    bindOverlayInputGuards(button);
    bindOverlayInputGuards(panel);

    document.body.appendChild(button);
    document.body.appendChild(panel);
  };

  const positionUi = () => {
    ensureUi();
    if (state.pendingWindowRefresh && !isMessageActive()) {
      refreshMessageWindow();
    }
    const button = document.getElementById("it-overlay-toggle");
    const panel = document.getElementById("it-overlay-panel");
    const win = messageWindow();

    if (!button || !panel || !win || !win.visible || win.openness <= 0) {
      if (button) button.style.display = "none";
      if (panel && state.settings.panelOpen) panel.style.display = "none";
      return;
    }

    const canvas = Graphics._canvas || document.querySelector("canvas");
    const rect = canvas
      ? canvas.getBoundingClientRect()
      : { left: 0, top: 0, width: Graphics.boxWidth, height: Graphics.boxHeight };
    const scaleX = Graphics.boxWidth > 0 ? rect.width / Graphics.boxWidth : 1;
    const scaleY = Graphics.boxHeight > 0 ? rect.height / Graphics.boxHeight : 1;

    const bx = rect.left + (win.x + win.width - 20) * scaleX;
    const by = rect.top + (win.y + win.height - 20) * scaleY;

    button.style.left = `${Math.round(bx)}px`;
    button.style.top = `${Math.round(by)}px`;
    button.style.display = "block";

    const panelWidth = panel.offsetWidth || 190;
    const panelHeight = panel.offsetHeight || 200;
    const px = clamp(
      Math.round(bx - panelWidth + 18),
      Math.round(rect.left + 6),
      Math.round(rect.left + rect.width - panelWidth - 6)
    );
    const py = clamp(
      Math.round(by - panelHeight - 6),
      Math.round(rect.top + 6),
      Math.round(rect.top + rect.height - panelHeight - 6)
    );

    panel.style.left = `${px}px`;
    panel.style.top = `${py}px`;
    panel.style.display = state.settings.panelOpen ? "block" : "none";
  };

  const _Window_Message_standardFontSize = Window_Message.prototype.standardFontSize;
  Window_Message.prototype.standardFontSize = function() {
    return clamp(Number(state.settings.fontSize) || _Window_Message_standardFontSize.call(this), 16, 64);
  };

  const _Window_Message_lineHeight = Window_Message.prototype.lineHeight;
  Window_Message.prototype.lineHeight = function() {
    return clamp(Number(state.settings.lineHeight) || _Window_Message_lineHeight.call(this), 24, 96);
  };

  const _Window_Message_numVisibleRows = Window_Message.prototype.numVisibleRows;
  Window_Message.prototype.numVisibleRows = function() {
    return clamp(Number(state.settings.visibleRows) || _Window_Message_numVisibleRows.call(this), 2, 8);
  };

  const _Window_Message_startMessage = Window_Message.prototype.startMessage;
  Window_Message.prototype.startMessage = function() {
    _Window_Message_startMessage.call(this);
    if (this._textState && typeof this._textState.text === "string") {
      this._textState.text = wrapTextByLimit(this._textState.text, state.settings.wrapLimit);
    }
  };

  const hookSceneUpdate = (sceneClass) => {
    if (!sceneClass || !sceneClass.prototype || sceneClass.prototype._itOverlayHooked) return;
    sceneClass.prototype._itOverlayHooked = true;
    const _update = sceneClass.prototype.update;
    sceneClass.prototype.update = function() {
      _update.call(this);
      positionUi();
    };
  };

  const _Scene_Boot_start = Scene_Boot.prototype.start;
  Scene_Boot.prototype.start = function() {
    _Scene_Boot_start.call(this);
    ensureUi();
    hookSceneUpdate(Scene_Map);
    hookSceneUpdate(Scene_Battle);
  };
})();
"""


def _overlay_plugin_entry() -> dict[str, Any]:
    return {
        "name": OVERLAY_PLUGIN_NAME,
        "status": True,
        "description": "Interface Tradutores - Overlay de texto para diálogo (MV/MZ)",
        "parameters": {},
    }


def _load_plugins_entries(plugins_js_path: Path) -> list[dict[str, Any]] | None:
    try:
        content = plugins_js_path.read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return None

    match = _PLUGIN_ASSIGN_RE.search(content)
    if not match:
        return None

    try:
        parsed = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None

    if not isinstance(parsed, list):
        return None

    result: list[dict[str, Any]] = []
    for item in parsed:
        if isinstance(item, dict):
            result.append(item)
    return result


def _write_plugins_entries(plugins_js_path: Path, entries: list[dict[str, Any]]) -> None:
    plugins_js_path.write_text(
        f"var $plugins = {json.dumps(entries, ensure_ascii=False, indent=2)};\n",
        encoding="utf-8",
    )


def _upsert_overlay_plugin_in_plugins_js(plugins_js_path: Path) -> bool:
    entries = _load_plugins_entries(plugins_js_path)
    if entries is None:
        return False

    found = False
    for item in entries:
        if str(item.get("name", "")).strip() == OVERLAY_PLUGIN_NAME:
            item["status"] = True
            item["description"] = _overlay_plugin_entry()["description"]
            if not isinstance(item.get("parameters"), dict):
                item["parameters"] = {}
            found = True
            break

    if not found:
        entries.append(_overlay_plugin_entry())

    _write_plugins_entries(plugins_js_path, entries)
    return True


def instalar_overlay_rpgm(project_dir: str | Path) -> tuple[bool, str]:
    runtime_root = resolve_rpgm_runtime_root(project_dir)
    if runtime_root is None:
        return (
            False,
            "Overlay RPGM não instalado: não foi possível localizar a raiz de runtime (js/plugins.js).",
        )

    runtime = detectar_runtime_rpgm(project_dir)
    if runtime is None:
        return (
            False,
            "Overlay RPGM não instalado: runtime não reconhecido (esperado MV ou MZ).",
        )

    js_dir = runtime_root / "js"
    plugins_dir = ensure_directory(js_dir / "plugins")
    plugins_js_path = js_dir / "plugins.js"
    if not plugins_js_path.exists() or not plugins_js_path.is_file():
        return (
            False,
            f"Overlay RPGM não instalado: plugins.js não encontrado em {plugins_js_path}.",
        )

    plugin_path = plugins_dir / OVERLAY_PLUGIN_FILENAME
    try:
        plugin_path.write_text(_overlay_plugin_source(), encoding="utf-8")
    except OSError as exc:
        return (False, f"Overlay RPGM não instalado: falha ao gravar plugin JS ({exc}).")

    if not _upsert_overlay_plugin_in_plugins_js(plugins_js_path):
        return (
            False,
            "Overlay RPGM não instalado: não foi possível atualizar js/plugins.js automaticamente.",
        )

    return (True, f"Overlay RPGM instalado/atualizado ({runtime.upper()}) em {plugin_path}.")


def proteger_placeholders(texto: str) -> tuple[str, list[str]]:
    pattern = (
        r"(\\[A-Za-z_]+(?:\[[^\]]+\])?|"
        r"\\[\\><\^._\|!\$\{\}\[\]]|"
        r"%(?:\d+\$)?[-+#0 ]*\d*(?:\.\d+)?[sdifxX](?![A-Za-z_])|%%|"
        r"%\d+|%(?:weatherIcon|weekday|weather|month|year|day)\b|"
        r"[<>].*?[<>]|\r\n|[\r\n])"
    )
    placeholders: list[str] = []

    def repl(match: re.Match[str]) -> str:
        idx = len(placeholders)
        placeholders.append(match.group(0))
        return f"[PLACEHOLDER_{idx}]"

    protegido = re.sub(pattern, repl, texto, flags=re.IGNORECASE)
    return protegido, placeholders


def _looks_like_technical_asset_reference(text: str) -> bool:
    raw = text.strip()
    if not raw:
        return False
    if raw.startswith("!$"):
        return True
    if raw.startswith("$") and " " not in raw and len(raw) > 1:
        return True
    if _URL_RE.search(raw):
        return True
    if _HEX_COLOR_RE.fullmatch(raw):
        return True

    lower = raw.lower()
    if _TECHNICAL_FILE_EXT_RE.search(lower):
        if "/" in raw or "\\" in raw:
            return True
        if re.fullmatch(r"[a-z0-9_.\- ]+", lower):
            return True
    return False


def _is_probably_asset_key(key_name: str | int | None) -> bool:
    if not isinstance(key_name, str):
        return False

    raw_key = key_name.strip()
    key = raw_key.lower()
    if not key:
        return False
    if key in _GENERIC_TECHNICAL_KEYS:
        return True

    # Cobre chaves em camelCase/pascalCase, comuns em plugins.
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw_key)
    normalized = re.sub(r"[^a-zA-Z0-9]+", " ", expanded).lower()
    parts = [part for part in normalized.split() if part]
    if any(part in _ASSET_KEY_TOKENS for part in parts):
        return True

    # Fallback por substring para casos como "characterName" sem separadores.
    substring_tokens = [
        "image",
        "picture",
        "sprite",
        "icon",
        "face",
        "character",
        "battler",
        "tileset",
        "parallax",
        "background",
        "windowskin",
        "filename",
        "filepath",
        "texture",
        "portrait",
        "bitmap",
        "audio",
        "sound",
        "voice",
        "movie",
        "video",
    ]
    return any(token in key for token in substring_tokens)


def _tokenize_key_name(key_name: str | None) -> list[str]:
    if not key_name:
        return []
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", key_name.strip())
    normalized = re.sub(r"[^a-zA-Z0-9]+", " ", expanded).lower()
    return [part for part in normalized.split() if part]


def _resolve_effective_key_name(key_name: str | int | None, path: tuple[Any, ...]) -> str | None:
    if isinstance(key_name, str):
        return key_name

    for token in reversed(path[:-1]):
        if isinstance(token, str):
            return token
    return None


def _is_human_text_key(key_name: str | None) -> bool:
    if not key_name or is_game_title_key(key_name):
        return False
    if _is_probably_asset_key(key_name):
        return False

    key_tokens = _tokenize_key_name(key_name)
    if not key_tokens:
        return False
    if any(token in _GENERIC_BLOCKED_KEY_TOKENS for token in key_tokens):
        return False
    return any(token in _GENERIC_ALLOWED_KEY_TOKENS for token in key_tokens)


def _looks_like_technical_text(text: str) -> bool:
    raw = text.strip()
    if not raw:
        return True
    if _looks_like_technical_asset_reference(raw):
        return True
    if _TECHNICAL_TEXT_RE.search(raw):
        return True
    if re.search(r"[{};=@]", raw):
        return True
    return False


def _is_rpgm_event_parameters_path(path: tuple[Any, ...]) -> bool:
    if len(path) < 8:
        return False
    return (
        path[0] == "events"
        and isinstance(path[1], int)
        and path[2] == "pages"
        and isinstance(path[3], int)
        and path[4] == "list"
        and isinstance(path[5], int)
        and path[6] == "parameters"
    )


def _should_translate_generic_string(
    value: str,
    *,
    key_name: str | int | None,
    path: tuple[Any, ...],
) -> bool:
    text = value.strip()
    if len(text) < 2:
        return False
    if not _HAS_LETTER_RE.search(text):
        return False
    if _is_rpgm_event_parameters_path(path):
        return False
    effective_key = _resolve_effective_key_name(key_name, path)
    if not _is_human_text_key(effective_key):
        return False
    if _looks_like_technical_text(text):
        return False

    return True


def _is_translatable_script_phrase(phrase: str) -> bool:
    text = phrase.strip()
    if len(text) < 3:
        return False
    if text.startswith("$"):
        return False
    if not _HAS_LETTER_RE.search(text):
        return False
    if _looks_like_technical_text(text):
        return False
    if re.fullmatch(r"[A-Za-z0-9_\-]+", text):
        return False
    if text.isupper() and len(text) > 6:
        return False
    if "debug" in text.lower() or "container" in text.lower() or "preset" in text.lower():
        return False
    return True


def _extract_script_phrases(script_text: str) -> list[str]:
    phrases: list[str] = []
    for match in _SCRIPT_PHRASE_RE.finditer(script_text):
        quoted = match.group(1)
        if _is_translatable_script_phrase(quoted):
            phrases.append(quoted)
    return phrases


def _replace_script_phrase_at_index(script_text: str, phrase_index: int, replacement: str) -> str:
    safe_replacement = replacement.replace('"', '\\"')
    current_idx = 0

    def repl(match: re.Match[str]) -> str:
        nonlocal current_idx
        original = match.group(1)
        if not _is_translatable_script_phrase(original):
            return match.group(0)

        if current_idx == phrase_index:
            current_idx += 1
            return f'"{safe_replacement}"'

        current_idx += 1
        return match.group(0)

    return _SCRIPT_PHRASE_RE.sub(repl, script_text)


def _add_value_target(
    targets: list[_TextTarget],
    covered_paths: set[tuple[Any, ...]],
    container: Any,
    key: Any,
    path: tuple[Any, ...],
    *,
    wrap_dialogue: bool = False,
    context: tuple | None = None,
    choice: tuple = (),
) -> None:
    if is_game_title_key(key):
        return
    if isinstance(container, dict):
        value = container.get(key)
    elif isinstance(container, list) and isinstance(key, int) and 0 <= key < len(container):
        value = container[key]
    else:
        return

    if not isinstance(value, str) or not value.strip():
        return

    protected, placeholders = proteger_placeholders(value)

    def apply_value(translated: str, *, holder: Any = container, holder_key: Any = key) -> None:
        final_text = wrap_dialogue_text_for_rpgm(translated) if wrap_dialogue else translated
        if isinstance(holder, dict):
            holder[holder_key] = final_text
        elif isinstance(holder, list) and isinstance(holder_key, int) and 0 <= holder_key < len(holder):
            holder[holder_key] = final_text

    targets.append(
        _TextTarget(
            protected_text=protected,
            placeholders=placeholders,
            apply=apply_value,
            context=path if context is None else context,
            choice=choice,
        )
    )
    covered_paths.add(path)


def _schema_targets(slots, context=()):
    for value, apply, location in slots:
        protected, tags = proteger_placeholders(value)
        yield _TextTarget(protected, tags, apply, (*context, *location), schema=True)


def _collect_rpgm_commands(targets, covered_paths, commands, path, *, display_rules=True, documents=True,
                           schemas=None, coverage=None) -> None:
    choices = {}
    for index, cmd in enumerate(commands):
        if not isinstance(cmd, dict):
            continue
        code, params = cmd.get("code"), cmd.get("parameters")
        indent = cmd.get("indent")
        if code == 404:
            choices.pop(indent, None)
        if not isinstance(params, list) or not params:
            continue
        location = (*path, index, "parameters")
        if code in (401, 405):
            _add_value_target(targets, covered_paths, params, 0, (*location, 0), wrap_dialogue=True, context=path)
        elif code == 102 and isinstance(params[0], list):
            if isinstance(indent, int):
                choices[indent] = index
            for choice in range(len(params[0])):
                _add_value_target(targets, covered_paths, params[0], choice, (*location, 0, choice), context=path,
                                  choice=(*path, index, choice))
        elif code == 402:
            choice = (*path, choices[indent], params[0]) if isinstance(indent, int) and indent in choices and isinstance(params[0], int) else ()
            _add_value_target(targets, covered_paths, params, 1, (*location, 1), context=path, choice=choice)
        elif display_rules and code == 357 and len(params) == 4 and isinstance(params[3], dict):
            before = len(targets)
            plugin, command, _, args = params
            if (plugin, command) == ("ze/ui/ui-tutorial", "Show"):
                _add_value_target(targets, covered_paths, args, "Text", (*location, 3, "Text"), context=path)
            elif (plugin, command) == ("ze/ui/ui-chapter-splash", "Show"):
                for field in ("Chapter", "Title"):
                    _add_value_target(targets, covered_paths, args, field, (*location, 3, field), context=path)
            elif (plugin, command) == ("ze/ui/ui-examine-file", "File"):
                if documents:
                    _collect_document_text(targets, args, path)
            elif plugin in ("ze/ui/ui-examine-object", "examine-object") and command == "Object":
                _add_value_target(targets, covered_paths, args, "InteractionText", (*location, 3, "InteractionText"), context=path)
                _collect_tooltip_texts(targets, args, path)
            elif schemas is not None:
                targets.extend(_schema_targets(schemas.event(plugin, command, args), (*path, index, plugin, command)))
            if coverage is not None and len(targets) == before:
                coverage["unrecognized_plugin_commands"] = coverage.get("unrecognized_plugin_commands", 0) + 1
        elif display_rules and code == 355 and isinstance(params[0], str) and (
            index + 1 == len(commands) or not isinstance(commands[index + 1], dict) or commands[index + 1].get("code") != 655
        ):
            edits: dict[tuple[int, int], str] = {}
            for start, end, value in rpgm_display.event_slots(params[0]):
                protected, tags = proteger_placeholders(value)

                def apply(text, args=params, script=params[0], edits=edits, span=(start, end)):
                    edits[span] = text
                    args[0] = rpgm_display.replace_literals(script, edits)

                targets.append(_TextTarget(protected, tags, apply, context=path))


def _collect_document_text(targets, args, context) -> None:
    original = args.get("Text")
    value = args.get(rpgm_display.STORED_DOCUMENT, original)
    if not isinstance(original, str) or not isinstance(value, str) or not value.strip():
        return
    protected, tags = proteger_placeholders(value)

    def apply(text):
        # The gallery derives persistent IDs from the original Text and Model fields.
        args[rpgm_display.STORED_DOCUMENT] = text

    targets.append(_TextTarget(protected, tags, apply, context=context, document=True))


_TOOLTIP_ROW = re.compile(r"(\s*(?:-?\d+(?:\.\d+)?\s*,\s*){3}-?\d+(?:\.\d+)?\s*:\s*)(.+)")


def _collect_tooltip_texts(targets, args, context) -> None:
    raw = args.get("Tooltips")
    if not isinstance(raw, str) or not raw.strip() or raw.lstrip().startswith(("[", "{")):
        return
    parts = re.split(r"(\r\n|[\r\n;])", raw)
    for index in range(0, len(parts), 2):
        match = _TOOLTIP_ROW.fullmatch(parts[index])
        if not match or not match[2].strip():
            continue
        protected, tags = proteger_placeholders(match[2])

        def apply(text, index=index, prefix=match[1]):
            if any(char in text for char in ";\r\n"):
                raise ValueError("Dicas de objeto não aceitam ponto e vírgula nem quebras de linha.")
            parts[index] = prefix + text
            args["Tooltips"] = "".join(parts)

        targets.append(_TextTarget(protected, tags, apply, context=context))


def _safe_text_targets(data: Any, filename: str, *, display_rules=True, documents=True, schemas=None, coverage=None) -> list[_TextTarget]:
    targets: list[_TextTarget] = []
    covered: set[tuple[Any, ...]] = set()
    if filename == "System.json" and isinstance(data, dict):
        terms = data.get("terms")
        if isinstance(terms, dict):
            for key in ("basic", "commands", "params", "messages"):
                labels = terms.get(key)
                if isinstance(labels, (list, dict)):
                    indices = range(len(labels)) if isinstance(labels, list) else sorted(labels)
                    for index in indices:
                        _add_value_target(targets, covered, labels, index, ("terms", key, index))
    elif re.fullmatch(r"Map\d+\.json", filename) and isinstance(data, dict):
        for e, event in enumerate(data.get("events") or []):
            if not isinstance(event, dict):
                continue
            for p, page in enumerate(event.get("pages") or []):
                if isinstance(page, dict):
                    _collect_rpgm_commands(targets, covered, page.get("list") or [], ("events", e, "pages", p, "list"),
                                           display_rules=display_rules, documents=documents, schemas=schemas, coverage=coverage)
    elif isinstance(data, list):
        readable = {
            "Actors.json", "Armors.json", "Classes.json", "Enemies.json", "Items.json",
            "Skills.json", "States.json", "Weapons.json",
        }
        for i, item in enumerate(data):
            if not isinstance(item, dict):
                continue
            if filename == "CommonEvents.json":
                _collect_rpgm_commands(targets, covered, item.get("list") or [], (i, "list"),
                                       display_rules=display_rules, documents=documents, schemas=schemas, coverage=coverage)
            elif filename == "Troops.json":
                for p, page in enumerate(item.get("pages") or []):
                    if isinstance(page, dict):
                        _collect_rpgm_commands(targets, covered, page.get("list") or [], (i, "pages", p, "list"),
                                               display_rules=display_rules, documents=documents, schemas=schemas, coverage=coverage)
            elif filename in readable:
                for key in ("name", "description"):
                    _add_value_target(targets, covered, item, key, (i, key))
    return targets


def validate_safe_translation(source: str, translated: str) -> None:
    if not translated.strip() or any(ord(c) < 32 or c in "\x7f\x85\u2028\u2029" for c in translated):
        raise ValueError("informe um texto em uma única linha")
    if "=== " in translated:
        raise ValueError("o texto contém um cabeçalho de exportação")
    expected = _PLACEHOLDER_TOKEN_RE.findall(source)
    actual = _PLACEHOLDER_TOKEN_RE.findall(translated)
    extra = proteger_placeholders(translated)[1]
    if actual == expected and not extra:
        return
    expected_counts, actual_counts = Counter(expected), Counter(actual)
    missing = list((expected_counts - actual_counts).elements())
    extra.extend((actual_counts - expected_counts).elements())
    problems = []
    if missing:
        problems.append("códigos ausentes: " + ", ".join(missing))
    if extra:
        problems.append("códigos adicionais: " + ", ".join(extra))
    if not problems and actual != expected:
        problems.append("códigos fora da ordem original: " + ", ".join(expected))
    if problems:
        raise ValueError("; ".join(problems))


def _safe_source_path(project: Path, data_dir: Path, name: str) -> Path:
    if name == PLUGIN_LABELS_BLOCK:
        path = _plugin_config_path(project, data_dir)
        if path is not None:
            return path
        raise ValueError("A configuração dos plugins não foi encontrada. Exporte novamente.")
    if name in rpgm_display.display_files():
        path = data_dir.parent / name
        if (path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(project.resolve())
                and path.resolve().is_relative_to(data_dir.parent.resolve())):
            return path
        raise ValueError(f"Plugin de interface não encontrado no projeto: {name}")
    if not isinstance(name, str) or name != Path(name).name:
        raise ValueError("O plano contém um caminho inválido. Exporte novamente.")
    path = data_dir / name
    if not path.resolve().is_relative_to(data_dir.resolve()) or not path.resolve().is_relative_to(project.resolve()):
        raise ValueError("O plano contém um caminho fora do projeto. Exporte novamente.")
    return path


def _plugin_config_path(project: Path, data_dir: Path) -> Path | None:
    path = data_dir.parent / "js" / "plugins.js"
    try:
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(project.resolve()):
            return path
    except (OSError, ValueError):
        pass
    return None


def _read_plugin_config(original: bytes) -> tuple[str, list, str]:
    content = original.decode("utf-8")
    match = re.match(r"\ufeff?(?:(?://[^\r\n]*(?:\r\n|\r|\n))|\s)*var\s+\$plugins\s*=\s*", content)
    if not match:
        raise ValueError("plugins.js não contém a configuração padrão esperada.")
    data, end = json.JSONDecoder().raw_decode(content, match.end())
    if not isinstance(data, list) or not re.fullmatch(r"\s*;?\s*", content[end:]):
        raise ValueError("plugins.js contém instruções adicionais ou dados inválidos.")
    return content[:match.end()], data, content[end:]


_SIMPLE_PLUGIN_LABELS = {
    "DSI-ActionableToolingSystem": ("staminaLabel:str",),
    "WD_FactionsTraits_Premium": ("ButtonName",),
    "CGMZ_QuestSystem": ("Quest Tracker Text",),
}
_ITEM_STATUS_LABELS = re.compile(
    r"(?:Label(?:Consume|Speed|SuccessRate|Repeats|HitType|Element|RecoverHP|RecoverMP|"
    r"RecoverTP|SelfGainTP|DamageHP|DamageMP|DamageTP|Apply|Remove)|"
    r"Occasion[0-3]|Scope(?:\d+|RandomAny|RandomEnemies|RandomAllies|AlliesButUser|AllyOrEnemy|EnemyOrAlly)|"
    r"Speed(?:Neg)?\d+|HitType[0-2]|Element(?:Weapon|None)|DamageType[1-6]|WeaponType|ArmorType):str"
)


_NESTED_PLUGIN_LABELS = {
    "VisuMZ_3_MessageLog": ("MainMenu:struct", dict, ("Name:str",)),
    "VisuMZ_1_ItemsEquipsCore": ("StatusWindow:struct", dict, _ITEM_STATUS_LABELS),
    "DSI-WorldCore": ("weatherConfigs:arr_struct", list, "weatherName:str"),
    "DSI-WorldCore-SimpleTimeHudAddon": ("extraInfo:note", str, None),
    "CGMZ_MenuCommandWindow": ("Commands", list, "Command Name"),
}


def _plugin_text_targets(name: str, params: dict) -> list[_TextTarget]:
    targets: list[_TextTarget] = []

    def nested(param: str, expected_type: type, select: Callable) -> None:
        if not isinstance(params.get(param), str):
            raise ValueError("Parâmetro ausente ou incompatível.")
        obj = json.loads(params[param])
        if not isinstance(obj, expected_type):
            raise ValueError("Formato de parâmetro incompatível.")
        for source, setter in select(obj):
            if not isinstance(source, str):
                raise ValueError("Rótulo não é texto.")
            if not source.strip():
                continue
            protected, tags = proteger_placeholders(source)

            def apply(value: str, *, update=setter, obj=obj, param=param, params=params) -> None:
                encoded = update(value)
                params[param] = json.dumps(obj if encoded is None else encoded, ensure_ascii=False, separators=(",", ":"))

            targets.append(_TextTarget(protected, tags, apply))

    def fields(obj, keys):
        if isinstance(keys, re.Pattern):
            keys = sorted(key for key in obj if keys.fullmatch(key))
        for key in keys:
            if key in obj:
                yield obj[key], lambda value, key=key: obj.__setitem__(key, value)

    def array_field(obj, key):
        if isinstance(obj, list):
            for index, item in enumerate(obj):
                value = json.loads(item) if isinstance(item, str) else None
                if not isinstance(value, dict):
                    raise ValueError("Estrutura de parâmetro desconhecida.")
                if key in value:
                    def update(text, value=value, index=index, key=key):
                        value[key] = text
                        obj[index] = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                    yield value[key], update

    for key in _SIMPLE_PLUGIN_LABELS.get(name, ()):
        if key in params and not isinstance(params[key], str):
            raise ValueError("Rótulo não é texto.")
        _add_value_target(targets, set(), params, key, (key,))
    rule = _NESTED_PLUGIN_LABELS.get(name)
    if rule:
        param, expected_type, keys = rule
        if expected_type is dict:
            nested(param, dict, lambda obj: fields(obj, keys))
        elif expected_type is list:
            nested(param, list, lambda obj: array_field(obj, keys))
        else:
            nested(param, str, lambda obj: ((obj, lambda text: text),))
    return targets


@dataclass(frozen=True)
class PluginLabelCoverage:
    supported: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    warning: str = ""


def _collect_plugin_labels(data: list, schemas=None) -> tuple[list[_TextTarget], PluginLabelCoverage]:
    targets: list[_TextTarget] = []
    supported: list[str] = []
    skipped: list[str] = []
    for plugin in data:
        if not isinstance(plugin, dict) or plugin.get("status") is not True:
            continue
        name, params = plugin.get("name"), plugin.get("parameters")
        if not isinstance(name, str) or not name:
            continue
        try:
            labels = _plugin_text_targets(name, params) if isinstance(params, dict) else []
            if schemas is not None and isinstance(params, dict) and name not in _SIMPLE_PLUGIN_LABELS and name not in _NESTED_PLUGIN_LABELS:
                labels.extend(_schema_targets(schemas.parameters(name, params), (name,)))
        except (ValueError, RecursionError):
            labels = []
        if labels:
            supported.append(name)
            targets.extend(labels)
        else:
            skipped.append(name)
    return targets, PluginLabelCoverage(tuple(supported), tuple(skipped))


def inspect_rpgm_plugin_labels(project_dir: str | Path) -> PluginLabelCoverage:
    project = Path(project_dir)
    for data_dir in rpgm_data_candidates(project):
        if not (data_dir / "System.json").is_file():
            continue
        config = _plugin_config_path(project, data_dir)
        if config is not None:
            try:
                _, plugins, _ = _read_plugin_config(config.read_bytes())
                return _collect_plugin_labels(plugins, rpgm_plugin_schema.Schemas(data_dir))[1]
            except (OSError, ValueError, RecursionError):
                return PluginLabelCoverage(warning="Configuração de plugins não reconhecida. Ela ficará intacta.")
    return PluginLabelCoverage()


def _collect_structured_targets(data: Any) -> tuple[list[_TextTarget], set[tuple[Any, ...]], set[tuple[Any, ...]]]:
    targets: list[_TextTarget] = []
    covered_paths: set[tuple[Any, ...]] = set()
    script_source_paths: set[tuple[Any, ...]] = set()

    if isinstance(data, list):
        for item_idx, item in enumerate(data):
            if not isinstance(item, dict):
                continue
            if "name" in item and isinstance(item.get("name"), str) and item["name"].strip():
                _add_value_target(targets, covered_paths, item, "name", (item_idx, "name"))
            if (
                "description" in item
                and isinstance(item.get("description"), str)
                and item["description"].strip()
            ):
                _add_value_target(
                    targets,
                    covered_paths,
                    item,
                    "description",
                    (item_idx, "description"),
                )

    if isinstance(data, dict):
        events = data.get("events", [])
        if isinstance(events, list):
            for event_idx, event in enumerate(events):
                if not isinstance(event, dict):
                    continue

                pages = event.get("pages", [])
                if not isinstance(pages, list):
                    continue

                for page_idx, page in enumerate(pages):
                    if not isinstance(page, dict):
                        continue

                    commands = page.get("list", [])
                    if not isinstance(commands, list):
                        continue

                    for command_idx, cmd in enumerate(commands):
                        if not isinstance(cmd, dict):
                            continue

                        code = cmd.get("code")
                        params = cmd.get("parameters")
                        if not isinstance(params, list) or not params:
                            continue

                        cmd_path = ("events", event_idx, "pages", page_idx, "list", command_idx)

                        if code in [401, 405] and len(params) > 0 and isinstance(params[0], str):
                            _add_value_target(
                                targets,
                                covered_paths,
                                params,
                                0,
                                (*cmd_path, "parameters", 0),
                                wrap_dialogue=True,
                            )
                        elif code == 102 and len(params) > 0 and isinstance(params[0], list):
                            for choice_idx, choice in enumerate(params[0]):
                                if not isinstance(choice, str):
                                    continue
                                _add_value_target(
                                    targets,
                                    covered_paths,
                                    params[0],
                                    choice_idx,
                                    (*cmd_path, "parameters", 0, choice_idx),
                                    wrap_dialogue=True,
                                )
                        elif code == 402 and len(params) > 1 and isinstance(params[1], str):
                            _add_value_target(
                                targets,
                                covered_paths,
                                params,
                                1,
                                (*cmd_path, "parameters", 1),
                                wrap_dialogue=True,
                            )
                        elif code in [355, 655] and len(params) > 0 and isinstance(params[0], str):
                            script_text = params[0]
                            phrases = _extract_script_phrases(script_text)
                            if not phrases:
                                continue

                            script_path = (*cmd_path, "parameters", 0)
                            script_source_paths.add(script_path)

                            for phrase_idx, phrase in enumerate(phrases):
                                protected, placeholders = proteger_placeholders(phrase)

                                def apply_script(
                                    translated: str,
                                    *,
                                    holder: list[Any] = params,
                                    target_phrase_idx: int = phrase_idx,
                                ) -> None:
                                    if not holder or not isinstance(holder[0], str):
                                        return
                                    holder[0] = _replace_script_phrase_at_index(
                                        str(holder[0]), target_phrase_idx, translated
                                    )

                                targets.append(
                                    _TextTarget(
                                        protected_text=protected,
                                        placeholders=placeholders,
                                        apply=apply_script,
                                    )
                                )

    return targets, covered_paths, script_source_paths


def _collect_generic_targets(
    data: Any,
    targets: list[_TextTarget],
    covered_paths: set[tuple[Any, ...]],
    script_source_paths: set[tuple[Any, ...]],
) -> None:
    def walk(node: Any, *, parent: Any, key: Any, path: tuple[Any, ...]) -> None:
        if is_game_title_key(key):
            return
        if isinstance(node, dict):
            for child_key, child_value in node.items():
                walk(child_value, parent=node, key=child_key, path=(*path, child_key))
            return

        if isinstance(node, list):
            for idx, child_value in enumerate(node):
                walk(child_value, parent=node, key=idx, path=(*path, idx))
            return

        if not isinstance(node, str):
            return
        if path in covered_paths or path in script_source_paths:
            return
        if not _should_translate_generic_string(node, key_name=key, path=path):
            return

        protected, placeholders = proteger_placeholders(node)

        def apply_generic(
            translated: str,
            *,
            holder: Any = parent,
            holder_key: Any = key,
        ) -> None:
            if isinstance(holder, dict):
                holder[holder_key] = translated
            elif isinstance(holder, list) and isinstance(holder_key, int) and 0 <= holder_key < len(holder):
                holder[holder_key] = translated

        targets.append(
            _TextTarget(
                protected_text=protected,
                placeholders=placeholders,
                apply=apply_generic,
            )
        )
        covered_paths.add(path)

    if isinstance(data, dict):
        for top_key, top_value in data.items():
            walk(top_value, parent=data, key=top_key, path=(top_key,))
    elif isinstance(data, list):
        for idx, top_value in enumerate(data):
            walk(top_value, parent=data, key=idx, path=(idx,))


def _collect_text_targets(data: Any) -> list[_TextTarget]:
    targets, covered_paths, script_source_paths = _collect_structured_targets(data)
    _collect_generic_targets(data, targets, covered_paths, script_source_paths)
    return targets


def extrair_textos_json(caminho: Path) -> tuple[list[str], list[list[str]]]:
    with caminho.open("r", encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError:
            return [], []

    targets = _collect_text_targets(data)
    textos = [target.protected_text for target in targets]
    placeholders_list = [target.placeholders for target in targets]
    return textos, placeholders_list


def carregar_dados_globais(nome_txt: str | Path) -> dict[str, list[str]]:
    mapa: dict[str, list[str]] = {}
    path = Path(nome_txt)
    if not path.exists():
        return mapa

    with path.open("r", encoding="utf-8-sig") as f:
        content = f.read().replace("\r\n", "\n").replace("\r", "\n")

    partes = [sec for sec in content.split("=== ") if sec.strip()]
    for sec in partes:
        if " ===\n" not in sec:
            continue
        filename, body = sec.split(" ===\n", 1)
        filename = filename.strip()
        linhas = body.split("\n")
        while linhas and linhas[-1] == "":
            linhas.pop()
        mapa[filename] = linhas
    return mapa


def carregar_placeholders(nome_ph: str | Path) -> dict[str, list[list[str]]]:
    mapa: dict[str, list[list[str]]] = {}
    path = Path(nome_ph)
    if not path.exists():
        return mapa

    with path.open("r", encoding="utf-8-sig") as f:
        content = f.read().replace("\r\n", "\n").replace("\r", "\n")

    partes = [sec for sec in content.split("=== ") if sec.strip()]
    for sec in partes:
        if " ===\n" not in sec:
            continue
        filename, body = sec.split(" ===\n", 1)
        filename = filename.strip()
        linhas = body.split("\n")
        while linhas and linhas[-1] == "":
            linhas.pop()

        lista_phs: list[list[str]] = []
        for l in linhas:
            if l.strip() == "":
                lista_phs.append([])
            elif l.startswith(_PLACEHOLDER_ROW_PREFIX):
                row = json.loads(l[len(_PLACEHOLDER_ROW_PREFIX):])
                if not isinstance(row, list) or any(not isinstance(tag, str) for tag in row):
                    raise ValueError(f"Placeholders RPGM inválidos: {filename}")
                lista_phs.append(row)
            else:
                lista_phs.append(l.strip().split("|||"))
        mapa[filename] = lista_phs
    return mapa


def restaurar_placeholders(text: str, phs: list[str]) -> str:
    for _ in range(len(phs) + 1):
        before = text
        for i in range(len(phs) - 1, -1, -1):
            text = text.replace(f"[PLACEHOLDER_{i}]", phs[i])
        if text == before or "[PLACEHOLDER_" not in text:
            break
    return text


def _wrap_dialogue_segment(segment: str, limit: int = RPGM_DIALOGUE_WRAP_LIMIT) -> str:
    if not segment or len(segment) <= limit:
        return segment

    protected, placeholders = proteger_placeholders(segment)
    parts = re.split(r"(\s+)", protected)

    lines: list[str] = []
    current = ""

    for part in parts:
        if part == "":
            continue

        candidate = f"{current}{part}" if current else part
        if current and not part.isspace() and len(candidate) > limit:
            lines.append(current.rstrip())
            current = part.lstrip()
        else:
            current = candidate

    if current.strip():
        lines.append(current.rstrip())

    if not lines:
        return segment

    # Evita a quebra "feia" quando sobra uma palavra muito curta na última linha.
    if len(lines) >= 2 and len(lines[-1].strip()) <= 10:
        previous = lines[-2].rstrip()
        tail = lines[-1].lstrip()
        if len(f"{previous} {tail}".strip()) <= limit + 12:
            lines[-2] = f"{previous} {tail}".strip()
            lines.pop()

    restored_lines = [restaurar_placeholders(line, placeholders) for line in lines]
    return "\n".join(restored_lines)


def wrap_dialogue_text_for_rpgm(text: str, limit: int = RPGM_DIALOGUE_WRAP_LIMIT) -> str:
    if not text or len(text) <= limit:
        return text

    chunks = text.split("\n")
    wrapped_chunks = [_wrap_dialogue_segment(chunk, limit=limit) for chunk in chunks]
    return "\n".join(wrapped_chunks)


def reintegrar_json(
    caminho: Path,
    traducoes: list[str],
    ph_map: list[list[str]],
    log: TextIO,
    *,
    display_name: str | None = None,
    validate_only: bool = False,
    safe_only: bool = False,
    memory_rows: list | None = None,
    display_rules: bool = True,
    documents: bool = True,
    schemas=None,
) -> int:
    name = display_name or caminho.name
    with caminho.open("r", encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{name} não é um JSON válido.") from exc

    targets = _safe_text_targets(data, name, display_rules=display_rules, documents=documents, schemas=schemas) if safe_only else _collect_text_targets(data)
    changed = _apply_text_targets(name, targets, traducoes, ph_map, safe_only=safe_only, memory_rows=memory_rows)
    if validate_only:
        return changed
    _write_rpgm_file(caminho, json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    log.write(f"[OK] {name} processado. ({len(traducoes)} textos conferidos)\n")
    return changed


def _write_rpgm_file(path: Path, content: str) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent,
                                     prefix=".tradutores_", suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            os.replace(temporary, path)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)


def _apply_text_targets(name, targets, traducoes, ph_map, *, safe_only: bool,
                        memory_rows: list | None = None) -> int:
    if len(traducoes) != len(targets) or len(ph_map) > len(targets):
        raise ValueError(f"{name}: {len(traducoes)} traduções para {len(targets)} textos. Exporte novamente ou confira o TXT.")
    if memory_rows is not None and len(memory_rows) != len(targets):
        raise ValueError(f"{name}: plano da memória incompleto. Exporte novamente.")
    # Older exports omitted placeholders at the end when those rows had no tags.
    changed = 0
    for idx, (target, translated) in enumerate(zip(targets, traducoes, strict=True)):
        if memory_rows is not None and target.protected_text != memory_rows[idx][0]:
            raise ValueError(f"{name}, item {idx + 1}: o texto original não corresponde ao plano. Exporte novamente.")
        tags = ph_map[idx] if idx < len(ph_map) else []
        if (tags != target.placeholders or (not safe_only
                and Counter(_PLACEHOLDER_TOKEN_RE.findall(translated)) != Counter(_PLACEHOLDER_TOKEN_RE.findall(target.protected_text)))):
            raise ValueError(f"{name}, item {idx + 1}: placeholders incompatíveis. Confira o TXT ou exporte novamente.")
        if safe_only:
            try:
                validate_safe_translation(target.protected_text, translated)
            except ValueError as exc:
                raise ValueError(f"{name}, item {idx + 1}: {exc}.") from exc
        if translated != target.protected_text:
            changed += 1
            target.apply(restaurar_placeholders(translated, tags))
    return changed


def _reintegrar_plugin_labels(path: Path, translations: list[str], placeholders: list[list[str]], *,
                              validate_only: bool, memory_rows: list | None = None, schemas=None) -> int:
    prefix, data, suffix = _read_plugin_config(path.read_bytes())
    targets, _ = _collect_plugin_labels(data, schemas)
    changed = _apply_text_targets(PLUGIN_LABELS_BLOCK, targets, translations, placeholders, safe_only=True, memory_rows=memory_rows)
    if not validate_only and changed:
        payload = json.dumps(data, ensure_ascii=False, indent=2).replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")
        _write_rpgm_file(path, prefix + payload + suffix)
    return changed


def _display_plugin_targets(name: str, raw: bytes):
    script = raw.decode("utf-8-sig")
    edits: dict[tuple[int, int], str] = {}
    targets = []
    for start, end, value in rpgm_display.plugin_slots(name, script):
        protected, tags = proteger_placeholders(value)
        if value.startswith(" ") or value.endswith(" "):
            left = value[:len(value) - len(value.lstrip(" "))]
            right = value[len(value.rstrip(" ")):]
            if left:
                protected = f"[PLACEHOLDER_{len(tags)}]" + protected[len(left):]
                tags.append(left)
            if right:
                protected = protected[:-len(right)] + f"[PLACEHOLDER_{len(tags)}]"
                tags.append(right)

        def apply(text, span=(start, end)):
            edits[span] = text

        targets.append(_TextTarget(protected, tags, apply, (script.count("\n", 0, start) + 1,)))
    return (script, edits), targets


def _serialize_display_plugin(parsed, original: bytes, *, document_reader=False) -> str:
    script = rpgm_display.replace_literals(*parsed)
    if document_reader:
        script = rpgm_display.enable_document_display(script)
    return ("\ufeff" if original.startswith(b"\xef\xbb\xbf") else "") + script


def _reintegrar_display_plugin(path, name, translations, placeholders, *, validate_only, memory_rows=None, document_reader=False):
    original = path.read_bytes()
    parsed, targets = _display_plugin_targets(name, original)
    changed = _apply_text_targets(name, targets, translations, placeholders, safe_only=True, memory_rows=memory_rows)
    updated = _serialize_display_plugin(parsed, original, document_reader=document_reader)
    if not validate_only and updated.encode("utf-8") != original:
        _write_rpgm_file(path, updated)
    return changed


def _find_recursive_name_matches(data_dir: Path, filename: str) -> list[Path]:
    lowered = filename.lower()
    return sorted(
        [
            path
            for path in data_dir.rglob(filename)
            if path.is_file() and path.name.lower() == lowered
        ],
        key=lambda p: p.relative_to(data_dir).as_posix().lower(),
    )


def _resolve_rpgm_mapped_file(data_dir: Path, stored_path: str) -> tuple[Path | None, str | None]:
    normalized = str(stored_path or "").replace("\\", "/").strip().lstrip("/")
    if not normalized:
        return None, "Entrada vazia no mapa de arquivos RPGM."

    candidate = data_dir / Path(normalized)
    if candidate.exists() and candidate.is_file():
        return candidate, None

    original_had_separator = "/" in normalized
    filename = Path(normalized).name
    if original_had_separator:
        return None, None

    root_candidate = data_dir / filename
    if root_candidate.exists() and root_candidate.is_file():
        return root_candidate, None

    matches = _find_recursive_name_matches(data_dir, filename)
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return (
            None,
            f"Mapa legado ambíguo para '{filename}': múltiplos arquivos encontrados na pasta de dados RPGM.",
        )

    return None, None


def exportar_rpgm(project_dir: str | Path, workspace_dir: str | Path, *, safe_only: bool = False,
                 plugin_labels: bool = False, use_translation_memory: bool = False) -> JobResult:
    project = Path(project_dir)
    version = detectar_versao_rpgm(project)
    if version in RGSS_VERSIONS:
        from .vxace_core import export

        return export(project, Path(workspace_dir), use_translation_memory=use_translation_memory, script_labels=plugin_labels)
    workspace = ensure_directory(workspace_dir)

    if not project.exists():
        return JobResult(success=False, message=f"Pasta não encontrada: {project}")

    data_dir = resolve_rpgm_data_dir(project)
    if data_dir is None:
        return JobResult(
            success=False,
            message="Nenhum arquivo .json de RPGM encontrado em www/data, data, Files/data ou na pasta selecionada.",
        )

    arquivos_json = _iter_rpgm_json_files(data_dir, system_terms=safe_only)
    if not arquivos_json:
        return JobResult(
            success=False,
            message="Nenhum arquivo .json de RPGM encontrado na pasta selecionada.",
        )

    dict_txt: dict[str, list[str]] = {}
    dict_placeh: dict[str, list[list[str]]] = {}
    contexts: dict[str, list[str]] = {}
    source_hashes: dict[str, str] = {}
    warnings: list[str] = []
    report_files: dict[str, dict] = {}
    plugins_report = {"enabled": plugin_labels, "included": [], "skipped": []}
    plugin_summary = ""
    include_document_reader = False
    can_translate_documents = False
    schemas = rpgm_plugin_schema.Schemas(data_dir) if safe_only else None
    if safe_only:
        try:
            reader = _safe_source_path(project, data_dir, rpgm_display.DOCUMENT_PLUGIN)
            reader_data, reader_targets = _display_plugin_targets(rpgm_display.DOCUMENT_PLUGIN, reader.read_bytes())
            rpgm_display.enable_document_display(reader_data[0])
            can_translate_documents = bool(reader_targets)
        except (OSError, ValueError):
            pass
    for caminho in arquivos_json:
        relative_key = caminho.relative_to(data_dir).as_posix()
        if safe_only:
            entry = report_files.setdefault(relative_key, {"path": relative_key, "total": 0, "new": 0, "reused": 0})
            if caminho.is_symlink() or not caminho.resolve().is_relative_to(data_dir.resolve()):
                entry["status"] = "Caminho vinculado ou fora da pasta de dados"
                continue
            if caminho.parent != data_dir:
                entry["status"] = "Subpasta fora da extração segura"
                continue
            if caminho.name not in _SAFE_DATA_FILES and not re.fullmatch(r"Map\d+\.json", caminho.name):
                entry["status"] = "Tipo de arquivo fora da extração segura"
                continue
            try:
                original = caminho.read_bytes()
                data = json.loads(original)
            except (OSError, ValueError, RecursionError):
                entry["status"] = "JSON não reconhecido ou inacessível"
                continue
            targets = _safe_text_targets(data, caminho.name, schemas=schemas, coverage=entry, documents=can_translate_documents)
            include_document_reader |= any(target.document for target in targets)
            textos = [target.protected_text for target in targets]
            phs_list = [target.placeholders for target in targets]
            entry["schema_texts"] = sum(target.schema for target in targets)
            entry["status"] = "Incluído" if textos else "Nenhum texto reconhecido"
            if textos:
                source_hashes[relative_key] = hashlib.sha256(original).hexdigest()
                contexts[relative_key] = [
                    json.dumps([relative_key, target.context], ensure_ascii=False) if target.context else ""
                    for target in targets
                ]
        else:
            textos, phs_list = extrair_textos_json(caminho)
        if textos:
            dict_txt[relative_key] = textos
            dict_placeh[relative_key] = phs_list
    if safe_only:
        for name in ("Animations.json", "Tilesets.json"):
            if (data_dir / name).is_file():
                report_files[name] = {"path": name, "total": 0, "new": 0, "reused": 0,
                                      "status": "Arquivo técnico excluído"}
        config = _plugin_config_path(project, data_dir)
        plugins_report["status"] = "Configuração não localizada"
        if config is not None:
            try:
                original = config.read_bytes()
                _, plugins, _ = _read_plugin_config(original)
                targets, coverage = _collect_plugin_labels(plugins, schemas)
                plugins_report.update(status="Opção desmarcada" if not plugin_labels else "Analisado",
                                      included=list(coverage.supported) if plugin_labels else [],
                                      skipped=list(coverage.skipped), eligible_not_selected=list(coverage.supported) if not plugin_labels else [])
                report_files[PLUGIN_LABELS_BLOCK] = {
                    "path": PLUGIN_LABELS_BLOCK, "total": 0, "new": 0, "reused": 0,
                    "status": ("Incluído" if targets else "Nenhum rótulo reconhecido") if plugin_labels else "Opção desmarcada",
                    "schema_texts": sum(target.schema for target in targets) if plugin_labels else 0,
                }
                if plugin_labels and targets:
                    dict_txt[PLUGIN_LABELS_BLOCK] = [target.protected_text for target in targets]
                    dict_placeh[PLUGIN_LABELS_BLOCK] = [target.placeholders for target in targets]
                    source_hashes[PLUGIN_LABELS_BLOCK] = hashlib.sha256(original).hexdigest()
                    contexts[PLUGIN_LABELS_BLOCK] = [
                        json.dumps([PLUGIN_LABELS_BLOCK, target.context], ensure_ascii=False) if target.context else ""
                        for target in targets
                    ]
                    plugin_summary = f" TXT inclui {len(targets)} rótulo(s) de {len(coverage.supported)} plugin(s)."
                if plugin_labels and coverage.skipped:
                    warnings.append(f"{len(coverage.skipped)} plugin(s) ativo(s) sem campos reconhecidos ficaram intactos.")
            except (OSError, ValueError, RecursionError):
                plugins_report["status"] = "Configuração não reconhecida"
                if plugin_labels:
                    warnings.append("Configuração de plugins não reconhecida. Ela ficará intacta.")
        elif plugin_labels:
            warnings.append("Configuração de plugins não localizada. A exportação inclui apenas dados do jogo.")
        if not plugin_labels and config is not None:
            plugin_summary = " TXT sem textos de plugins: opção desmarcada."
        elif plugin_labels and not plugin_summary:
            plugin_summary = " Nenhum texto de plugin incluído no TXT."
        display_count = 0
        for name in rpgm_display.display_files():
            try:
                path = _safe_source_path(project, data_dir, name)
                original = path.read_bytes()
                _, targets = _display_plugin_targets(name, original)
            except (OSError, ValueError):
                continue
            if not targets:
                continue
            dict_txt[name] = [target.protected_text for target in targets]
            dict_placeh[name] = [target.placeholders for target in targets]
            source_hashes[name] = hashlib.sha256(original).hexdigest()
            contexts[name] = [""] * len(targets)
            report_files[name] = {"path": name, "total": 0, "new": 0, "reused": 0, "status": "Textos de interface reconhecidos"}
            display_count += len(targets)
        if display_count:
            plugin_summary = plugin_summary.replace("TXT sem textos de plugins: opção desmarcada.", "Rótulos de plugins opcionais desmarcados.")
            plugin_summary += f" Interface personalizada: {display_count} texto(s) reconhecido(s)."
    if safe_only and not dict_txt:
        report = _export_report(project, report_files, plugins_report)
        report_file = _write_report(workspace, EXPORT_REPORT_FILENAME, report, warnings)
        return JobResult(False, "Nenhum texto compatível encontrado nos arquivos padrão do RPG Maker MV/MZ.",
                         warnings, [str(report_file)] if report_file else [], report=report)

    mapa_arquivos: dict[str, str] = {}
    memory_path = rpgm_memory.memory_path(project, data_dir) if safe_only and use_translation_memory else None
    memory, blocks = {}, {}
    unique_translations: dict[str, str | None] = {}
    if memory_path is not None:
        try:
            memory = rpgm_memory.load_memory(memory_path)
        except (OSError, ValueError):
            warnings.append("A memória RPG Maker não pôde ser lida. Nenhum texto foi reaproveitado; a memória foi preservada.")
            memory_path = None
    elif safe_only and use_translation_memory:
        warnings.append("Memória RPG Maker indisponível: o jogo não tem um título identificável em System.json.")
    translations_path = workspace / TRANSLATIONS_FILENAME
    placeholders_path = workspace / PLACEHOLDERS_FILENAME
    map_path = workspace / MAP_FILENAME

    with translations_path.open("w", encoding="utf-8") as f_txt, placeholders_path.open(
        "w", encoding="utf-8"
    ) as f_ph:
        for i, (arq, textos) in enumerate(dict_txt.items()):
            chave_arquivo = f"ARQUIVO_{i:03d}"
            mapa_arquivos[chave_arquivo] = arq
            ph_rows = dict_placeh[arq]
            if safe_only:
                report_files[arq].update(total=len(textos), new=len(textos))
            if memory_path is not None:
                rows = []
                visibles = []
                for source, tags, context in zip(textos, ph_rows, contexts[arq], strict=True):
                    translation = rpgm_memory.match(memory, source, tags, context, unique_translations)
                    if translation is not None:
                        try:
                            validate_safe_translation(source, translation)
                        except ValueError:
                            translation = None
                    rows.append([source, tags, context, translation])
                    if translation is None:
                        visibles.append((source, tags))
                report_files[arq].update(new=len(visibles), reused=len(rows) - len(visibles))
                blocks[chave_arquivo] = rows
                if not visibles:
                    continue
                textos, ph_rows = zip(*visibles, strict=True)

            f_txt.write(f"=== {chave_arquivo} ===\n")
            for t in textos:
                f_txt.write(t + "\n")
            f_txt.write("\n")

            f_ph.write(f"=== {chave_arquivo} ===\n")
            for phs in ph_rows:
                f_ph.write(_PLACEHOLDER_ROW_PREFIX + json.dumps(phs, ensure_ascii=False) + "\n")
            f_ph.write("\n")

    with map_path.open("w", encoding="utf-8") as f_map:
        json.dump(mapa_arquivos, f_map, indent=4, ensure_ascii=False)

    manifest = workspace / SAFE_EXPORT_FILENAME
    (workspace / VXACE_PLAN_FILENAME).unlink(missing_ok=True)
    generated = [translations_path, placeholders_path, map_path]
    report = None
    if safe_only:
        plan = {"project": str(project.resolve()), "files": source_hashes}
        plan["display_rules"] = True
        plan["plugin_schemas"] = schemas.hashes
        if include_document_reader:
            plan["document_reader"] = True
        if memory_path is not None:
            plan["memory"] = {"key": memory_path.name, "blocks": blocks}
        report = _export_report(project, report_files, plugins_report)
        report_file = _write_report(workspace, EXPORT_REPORT_FILENAME, report, warnings)
        if report_file:
            generated.append(report_file)
        manifest.write_text(json.dumps(plan, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        generated.append(manifest)
    else:
        manifest.unlink(missing_ok=True)
    data_desc = describe_rpgm_data_dir(project, data_dir)
    return JobResult(
        success=True,
        message=f"Exportação RPGM concluída ({len(dict_txt)} arquivos). Pasta de dados usada: {data_desc}.{plugin_summary}",
        warnings=warnings,
        generated_files=[str(path) for path in generated],
        report=report,
    )


def rpgm_export_uses_only_memory(workspace: Path) -> bool:
    try:
        plan = workspace / VXACE_PLAN_FILENAME
        if not plan.is_file():
            plan = workspace / SAFE_EXPORT_FILENAME
        blocks = json.loads(plan.read_bytes())["memory"]["blocks"]
        return bool(blocks) and all(row[3] is not None for rows in blocks.values() for row in rows)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return False


def importar_rpgm(
    project_dir: str | Path,
    workspace_dir: str | Path,
    translated_txt_path: str | Path,
    criar_backup: bool = False,
    *,
    install_overlay: bool = False,
) -> JobResult:
    project = Path(project_dir)
    version = detectar_versao_rpgm(project)
    if version in RGSS_VERSIONS:
        from .vxace_core import import_file

        return import_file(project, Path(workspace_dir), Path(translated_txt_path), install_overlay=install_overlay)
    workspace = ensure_directory(workspace_dir)
    translated_path = Path(translated_txt_path)
    placeholders_path = workspace / PLACEHOLDERS_FILENAME
    map_path = workspace / MAP_FILENAME
    log_path = workspace / IMPORT_LOG_FILENAME

    data_dir = resolve_rpgm_data_dir(project)
    if data_dir is None:
        return JobResult(
            success=False,
            message="Nenhum arquivo .json de RPGM encontrado em www/data, data, Files/data ou na pasta selecionada.",
        )

    if not translated_path.exists():
        return JobResult(success=False, message=f"Arquivo traduzido não encontrado: {translated_path}")
    if not placeholders_path.exists():
        return JobResult(success=False, message=f"Arquivo não encontrado: {placeholders_path}")
    if not map_path.exists():
        return JobResult(success=False, message=f"Arquivo não encontrado: {map_path}")

    t_map = carregar_dados_globais(translated_path)
    p_map = carregar_placeholders(placeholders_path)

    with map_path.open("r", encoding="utf-8") as f_map:
        mapa_arquivos: dict[str, str] = json.load(f_map)

    safe_manifest = workspace / SAFE_EXPORT_FILENAME
    if (workspace / VXACE_PLAN_FILENAME).is_file():
        return JobResult(False, "O workspace RPG Maker contém uma exportação XP/VX/VX Ace. Exporte novamente o projeto atual.")
    safe_only = safe_manifest.is_file()
    display_rules = document_reader = False
    schemas = None
    plugin_config = None
    memory_plan = None
    memory_path = None
    if safe_only:
        try:
            manifest = json.loads(safe_manifest.read_bytes())
            if manifest["project"] != str(project.resolve()) or t_map.keys() - mapa_arquivos.keys():
                raise ValueError("O TXT ou o plano não pertence a este projeto. Exporte novamente.")
            display_rules = manifest.get("display_rules") is True
            schemas = _planned_schemas(data_dir, manifest)
            document_reader = manifest.get("document_reader") is True
            if document_reader and rpgm_display.DOCUMENT_PLUGIN not in mapa_arquivos.values():
                raise ValueError("O leitor de documentos está ausente no plano. Exporte novamente.")
            memory_plan = manifest.get("memory")
            if memory_plan is not None:
                memory_path = rpgm_memory.memory_path(project, data_dir)
                if memory_path is None or memory_path.name != memory_plan["key"] or memory_plan["blocks"].keys() != mapa_arquivos.keys():
                    raise ValueError("O plano da memória RPG Maker não corresponde ao jogo. Exporte novamente.")
                if not memory_path.is_file() and any(row[3] is not None for rows in memory_plan["blocks"].values() for row in rows):
                    raise ValueError("A memória RPG Maker usada na exportação foi removida. Exporte novamente.")
                t_map, p_map = rpgm_memory.expand_plan(memory_plan, t_map, p_map)
            if t_map.keys() != mapa_arquivos.keys():
                raise ValueError("Faltam blocos de arquivos no TXT. Confira a tradução antes de importar.")
            for key in t_map:
                name = mapa_arquivos[key]
                path = _safe_source_path(project, data_dir, name)
                if name == PLUGIN_LABELS_BLOCK:
                    plugin_config = path
                if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["files"][name]:
                    raise ValueError(f"{name} mudou desde a exportação. Exporte novamente.")
        except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
            return JobResult(False, f"Importação RPGM cancelada antes de gravar: {exc}")

    warnings: list[str] = []
    resolved_targets: dict[str, Path] = {}
    review_originals: dict[str, bytes] = {}
    resolution_warnings_by_key: dict[str, str] = {}
    report_files: dict[str, dict] = {}

    def finish_report(success: bool, message: str) -> JobResult:
        entries = list(report_files.values())
        report = {"project": str(project.resolve()), "success": success, "backup": str(backup_dir) if backup_dir else None,
                  "warnings": list(warnings), "files": entries,
                  **{key: sum(entry[key] for entry in entries) for key in ("applied", "changed", "reused")}}
        path = _write_report(workspace, IMPORT_REPORT_FILENAME, report, warnings)
        generated = [str(log_path)] + ([str(path)] if path else [])
        return JobResult(success, message, warnings, generated, str(log_path), report)

    backup_dir: Path | None = None
    for chave_arquivo, arq_original in mapa_arquivos.items():
        entry = report_files[chave_arquivo] = {"path": arq_original, "status": "Pendente",
                                              "applied": 0, "changed": 0, "reused": 0, "warnings": []}
        if chave_arquivo not in t_map:
            entry["status"] = "Não aplicado"
            entry["warnings"].append("Bloco ausente no TXT.")
            continue
        if arq_original == PLUGIN_LABELS_BLOCK and plugin_config is not None:
            resolved_targets[chave_arquivo] = plugin_config
            continue
        if display_rules and arq_original in rpgm_display.display_files():
            resolved_targets[chave_arquivo] = _safe_source_path(project, data_dir, arq_original)
            continue
        resolved_path, resolve_warning = _resolve_rpgm_mapped_file(data_dir, arq_original)
        if resolve_warning:
            resolution_warnings_by_key[chave_arquivo] = resolve_warning
        if resolved_path is not None:
            resolved_targets[chave_arquivo] = resolved_path

    validation_key = None
    try:
        with log_path.open("w", encoding="utf-8") as log:
            for key, target in resolved_targets.items():
                validation_key = key
                if safe_only:
                    review_originals[mapa_arquivos[key]] = target.read_bytes()
                rows = memory_plan["blocks"][key] if memory_plan is not None else None
                if target == plugin_config:
                    _reintegrar_plugin_labels(target, t_map[key], p_map.get(key, []), validate_only=True, memory_rows=rows,
                                              schemas=schemas)
                elif display_rules and mapa_arquivos[key] in rpgm_display.display_files():
                    name = mapa_arquivos[key]
                    _reintegrar_display_plugin(target, name, t_map[key], p_map.get(key, []), validate_only=True,
                                               memory_rows=rows, document_reader=document_reader and name == rpgm_display.DOCUMENT_PLUGIN)
                else:
                    reintegrar_json(target, t_map[key], p_map.get(key, []), log,
                                    display_name=mapa_arquivos[key], validate_only=True, safe_only=safe_only, memory_rows=rows,
                                    display_rules=display_rules, documents=document_reader, schemas=schemas)
    except (OSError, ValueError) as exc:
        if validation_key is not None:
            report_files[validation_key]["status"] = "Falha na validação"
            report_files[validation_key]["warnings"].append(str(exc))
        warnings.append(str(exc))
        return finish_report(False, f"Importação RPGM cancelada antes de gravar: {exc}")

    if criar_backup or plugin_config is not None or (display_rules and any(name in rpgm_display.display_files() for name in mapa_arquivos.values())):
        targets = {path.resolve() for path in resolved_targets.values()}
        if install_overlay:
            runtime_root = resolve_rpgm_runtime_root(project)
            if runtime_root is not None:
                js = runtime_root / "js"
                for source in (js / "plugins.js", js / "plugins" / OVERLAY_PLUGIN_FILENAME):
                    if source.is_file() and source.resolve().is_relative_to(project.resolve()):
                        targets.add(source.resolve())
        if targets:
            backup_dir = create_backup_snapshot("rpgm", project, workspace, sorted(targets))

    data_desc = describe_rpgm_data_dir(project, data_dir)
    overlay_ok = False
    with log_path.open("w", encoding="utf-8") as log:
        for chave_arquivo, arq_original in mapa_arquivos.items():
            entry = report_files[chave_arquivo]
            if chave_arquivo not in t_map:
                continue

            warning_for_key = resolution_warnings_by_key.get(chave_arquivo)
            if warning_for_key:
                warning = warning_for_key
                warnings.append(warning)
                entry["warnings"].append(warning)
                log.write(f"[AVISO] {warning}\n")

            caminho = resolved_targets.get(chave_arquivo)
            if caminho is not None:
                phs = p_map.get(chave_arquivo, [])
                try:
                    if caminho == plugin_config:
                        changed = _reintegrar_plugin_labels(caminho, t_map[chave_arquivo], phs, validate_only=False, schemas=schemas)
                        log.write(f"[OK] {PLUGIN_LABELS_BLOCK}: rótulos de plugins compatíveis conferidos.\n")
                    elif display_rules and arq_original in rpgm_display.display_files():
                        changed = _reintegrar_display_plugin(caminho, arq_original, t_map[chave_arquivo], phs, validate_only=False,
                                                           document_reader=document_reader and arq_original == rpgm_display.DOCUMENT_PLUGIN)
                    else:
                        changed = reintegrar_json(caminho, t_map[chave_arquivo], phs, log,
                                                  display_name=arq_original, safe_only=safe_only,
                                                  display_rules=display_rules, documents=document_reader, schemas=schemas)
                except (OSError, ValueError) as exc:
                    warning = f"{arq_original}: {exc}"
                    entry["warnings"].append(warning)
                    entry["status"] = "Falha ao gravar"
                    warnings.append(warning)
                    log.write(f"[ERRO] {warning}\n")
                    return finish_report(False, "Não foi possível concluir a importação. Confira o relatório para ver o que foi aplicado.")
                reused = sum(row[3] is not None for row in memory_plan["blocks"][chave_arquivo]) if memory_plan else 0
                entry.update(status="Conferido", applied=len(t_map[chave_arquivo]), changed=changed, reused=reused)
            else:
                entry["status"] = "Não aplicado"
                if warning_for_key and "ambíguo" in warning_for_key:
                    continue
                if "/" not in str(arq_original) and "\\" not in str(arq_original):
                    aviso = (
                        f"Arquivo {arq_original} não encontrado na pasta de dados RPGM ({data_desc})."
                    )
                else:
                    aviso = (
                        f"Arquivo {arq_original} não encontrado dentro da pasta de dados RPGM ({data_desc})."
                    )
                warnings.append(aviso)
                entry["warnings"].append(aviso)
                log.write(f"[AVISO] {aviso}\n")

        if install_overlay:
            overlay_ok, overlay_message = instalar_overlay_rpgm(project)
            if overlay_ok:
                log.write(f"[OK] {overlay_message}\n")
            else:
                warnings.append(overlay_message)
                log.write(f"[AVISO] {overlay_message}\n")

    message = f"Importação RPGM concluída. Pasta de dados usada: {data_desc}."
    if backup_dir:
        message += f" Backup criado em: {backup_dir}"
    if overlay_ok:
        message += " Overlay RPGM instalado."
    if review_originals:
        from .rpgm_editor import capture_import_references
        try:
            capture_import_references(project, workspace, {mapa_arquivos[key]: path for key, path in resolved_targets.items()},
                                      review_originals, schemas=schemas, display_rules=display_rules, documents=document_reader)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            warnings.append(f"Não foi possível guardar o original para a revisão RPG Maker: {exc}")
    if memory_path is not None:
        try:
            system = parse_json_safely(data_dir / "System.json")
            title = system.get("gameTitle", "") if isinstance(system, dict) else ""
            saved = rpgm_memory.update_memory(memory_path, memory_plan["blocks"],
                                              {key: t_map[key] for key in resolved_targets}, title=title)
            if saved:
                message += f" Memória RPG Maker atualizada ({saved} novas traduções)."
        except (OSError, ValueError, KeyError, TypeError) as exc:
            warnings.append(f"Tradução aplicada, mas não foi possível atualizar a memória RPG Maker: {exc}")

    return finish_report(True, message)


def parse_json_safely(path: Path) -> dict[str, Any] | list[Any] | None:
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return None
