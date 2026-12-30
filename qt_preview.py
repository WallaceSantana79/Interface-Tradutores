from __future__ import annotations

import os
import hashlib
import json
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QFile, QFileInfo, QObject, QProcess, QSettings, QThread, QTimer, Signal, Slot, Qt, QUrl, QSize, QRect
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPalette, QIcon, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFileIconProvider,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QListWidget,
    QListWidgetItem,
    QStyledItemDelegate,
    QStyle,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from translator_core.renpy_core import (
    RenpyTranslationMemoryInfo,
    EXPORT_PLAN_FILENAME as RENPY_EXPORT_PLAN,
    MAP_FILENAME as RENPY_EXPORT_MAP,
    PLACEHOLDERS_FILENAME as RENPY_EXPORT_PLACEHOLDERS,
    backup_translation_memory,
    delete_translation_memory,
    list_translation_memories,
    translation_memory_root,
    _memory_game_key,
    translation_memory_identity_conflict,
    resolve_renpy_portuguese_dir,
)
from translator_core.orchestrator import exportar, importar, pre_validar_importacao, engine_workspace_dir, translation_filename_for_engine
from translator_core.text_parts import split_text_file, merge_parts_into_target, MANIFEST_FILENAME
from translator_core.local_translate import LocalTranslateConfig, translate_document_local, DEFAULT_MODEL
from translator_core.argos_translate import ArgosTranslateConfig, MODEL_ID, model_ready, translate_renpy_argos
from translator_core.chrome_translate import ChromeTranslateConfig, translate_renpy_chrome
from translator_core.models import JobResult
from translator_core.unofficial_translate import (
    ARGOS_LOCAL,
    CHROME_LOCAL,
    GOOGLE_JSON,
    UnofficialTranslateConfig,
    checkpoint_path_for,
    export_pending_renpy,
    import_pending_renpy,
    output_path_for,
    translate_renpy_unofficial,
)
from translator_core.user_paths import downloads_directory
from translator_core.rpgm_core import (
    SAFE_EXPORT_FILENAME as RPGM_SAFE_EXPORT, detectar_versao_rpgm, inspect_rpgm_plugin_labels,
    EXPORT_REPORT_FILENAME as RPGM_EXPORT_REPORT, IMPORT_REPORT_FILENAME as RPGM_IMPORT_REPORT,
    rpgm_export_uses_only_memory, RGSS_VERSIONS, VXACE_PLAN_FILENAME as RPGM_RGSS_EXPORT,
)
from translator_core import rpgm_memory
from translator_core import rpgm_backups, rpgm_editor
from translator_core.vxace_core import (
    NOTICE as VXACE_NOTICE, inspect_scripts as inspect_rgss_scripts,
    set_overlay as set_rgss_overlay, validation_message as vxace_validation_message,
)
from translator_core.unity_core import detectar_tabelas_idioma_unity, set_unity_selected_table_for_project
from translator_core.renpy_core import expected_new_counts_from_plan
from translator_core.renpy_review import list_backups, list_history, record_history, restore_backup
from translator_core.renpy_editor import ReviewIssue, load_txt, review_helper_state
from translator_core.renpy_language_menu import apply_menu_patches, find_menu_patches
from translator_core.renpy_diagnostics import console_state, lint_invocation, lint_reports_folder, set_console
from renpy_review_page import ReviewPage, choose_issue
from translator_core import godot_core, godot_editor, godot_memory
from translator_core.renpy_mods import MODS, RenpyMod, mod_state, renpy_game_folder, set_mod_enabled
from translator_core.renpy_prepare import detectar_versao_renpy, detectar_executavel_jogo, abrir_processo_jogo, executar_unren_em_pasta, listar_launchers, selecionar_launcher_compativel, aplicar_force_language


APP_NAME = "Interface Tradutores"
APP_VERSION = "PySide6"
THEME_KEY = "appearance/theme"
LIGHT_THEME = "light"
DARK_THEME = "dark"
PAGE_PROJECT = 1
PAGE_EXPORT = 2
PAGE_TRANSLATE = 3
PAGE_IMPORT = 4
PAGE_MEMORY = 5
PAGE_SETTINGS = 6
PAGE_REVIEW = 7
PAGE_RPGM_REVIEW = 8
PAGE_GODOT_REVIEW = 9
CHECKPOINT_PROVIDERS = (GOOGLE_JSON, ARGOS_LOCAL, CHROME_LOCAL)
ENGINE_PROVIDERS = {"renpy": ("ollama", *CHECKPOINT_PROVIDERS), "rpgm": (ARGOS_LOCAL,), "unity": ("ollama",), "godot": (ARGOS_LOCAL,)}


def default_unren_folder() -> Path | None:
    roots = [Path(__file__).resolve().parent, Path.cwd()]
    if getattr(sys, "frozen", False):
        bundled = getattr(sys, "_MEIPASS", None)
        if bundled:
            roots.insert(0, Path(bundled))
        roots.extend(Path(sys.executable).resolve().parents)
    for root in roots:
        tools = root / "FERRAMENTAS - TRADUZIR - RENPY"
        if tools.is_dir():
            for folder in sorted(tools.glob("UnRen-forall-*"), reverse=True):
                if (folder / "UnRen-forall.bat").is_file():
                    return folder
    return None


def default_renpy_mods_folder() -> Path | None:
    roots = [Path.cwd(), Path(__file__).resolve().parent]
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        roots = [*exe.parents] + roots
    for root in roots:
        folder = root / "FERRAMENTAS - TRADUZIR - RENPY" / "Ferramentas"
        if folder.is_dir():
            return folder
    return None


def preview_workspace_root() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    return base / "InterfaceTradutores" / "workspace"


def argos_model_path() -> Path:
    return preview_workspace_root().parent / "models" / "argos" / MODEL_ID


def detect_project_engine(project: Path) -> str | None:
    if (project / "renpy").is_dir() and (project / "game").is_dir():
        return "renpy"
    if ((project / "www" / "data" / "System.json").is_file()
            or (project / "data" / "System.json").is_file() or detectar_versao_rpgm(project)):
        return "rpgm"
    if any(p.is_dir() and p.name.lower().endswith("_data") for p in project.iterdir()):
        return "unity"
    try:
        godot_core.describe(project)
    except ValueError:
        return None
    return "godot"


def scan_game_folders(folders: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    found: list[tuple[str, str]] = []
    warnings: list[str] = []
    for raw in folders:
        root = Path(raw)
        try:
            children = list(root.iterdir())
        except OSError as exc:
            warnings.append(f"{root}: {exc}")
            continue
        for child in children:
            try:
                if not child.is_dir() or child.is_symlink():
                    continue
                if engine := detect_project_engine(child):
                    found.append((str(child.resolve()), engine))
            except OSError as exc:
                warnings.append(f"{child}: {exc}")
    return found, warnings


class LibraryScanWorker(QObject):
    finished = Signal(object)

    def __init__(self, folders: list[str]) -> None:
        super().__init__()
        self.folders = folders

    def run(self) -> None:
        try:
            self.finished.emit(scan_game_folders(self.folders))
        except Exception as exc:
            self.finished.emit(([], [str(exc)]))


class ExportWorker(QObject):
    finished = Signal(object)

    def __init__(self, engine: str, project: str, reuse: bool, language: str = "portuguese", allow_identity_conflict: bool = False, excluded_folders: list[str] | None = None, *, plugin_labels: bool = False, godot_seed: Path | None = None) -> None:
        super().__init__()
        self.engine, self.project, self.reuse = engine, project, reuse
        self.language = language
        self.allow_identity_conflict = allow_identity_conflict
        self.excluded_folders = excluded_folders or []
        self.plugin_labels = plugin_labels
        self.godot_seed = godot_seed

    def run(self) -> None:
        try:
            seed_note = None
            if self.godot_seed is not None:
                try:
                    count = godot_core.seed_memory_from_copy(Path(self.project), self.godot_seed)
                    seed_note = f"Traduções recuperadas da cópia anterior: {count}."
                except (OSError, ValueError, KeyError, TypeError, IndexError, RecursionError, godot_core.struct.error) as exc:
                    seed_note = f"A cópia anterior não pôde alimentar a memória: {exc}"
            result = exportar(self.engine, self.project, preview_workspace_root(), use_translation_memory=self.reuse,
                              renpy_language=self.language, allow_identity_conflict=self.allow_identity_conflict,
                              renpy_excluded_folders=self.excluded_folders, rpgm_safe_only=self.engine == "rpgm",
                              rpgm_plugin_labels=self.plugin_labels, rpgm_use_translation_memory=self.reuse)
            if seed_note:
                result.warnings.insert(0, seed_note)
        except Exception as exc:
            from translator_core.models import JobResult
            result = JobResult(False, f"Falha na exportação: {exc}")
        self.finished.emit(result)


class ImportWorker(QObject):
    finished = Signal(object)

    def __init__(self, engine: str, project: str, translated: str, backup: bool, language: str = "portuguese", *,
                 rpgm_install_overlay: bool = False) -> None:
        super().__init__()
        self.engine, self.project, self.translated, self.backup = engine, project, translated, backup
        self.language = language
        self.rpgm_install_overlay = rpgm_install_overlay

    def run(self) -> None:
        try:
            result = importar(self.engine, self.project, preview_workspace_root(), self.translated, self.backup,
                              renpy_language=self.language, rpgm_install_overlay=self.rpgm_install_overlay)
        except Exception as exc:
            from translator_core.models import JobResult
            result = JobResult(False, f"Falha na importação: {exc}")
        self.finished.emit(result)


class LocalTranslationWorker(QObject):
    finished = Signal(object)
    progress = Signal(int, int)

    def __init__(self, source: Path, model: str, cancel: threading.Event) -> None:
        super().__init__()
        self.source, self.model, self.cancel = source, model, cancel

    def run(self) -> None:
        last_progress = 0.0
        def report_progress(done: int, total: int) -> None:
            nonlocal last_progress
            now = time.monotonic()
            if done == total or now - last_progress >= 0.1:
                self.progress.emit(done, total)
                last_progress = now
        try:
            result = translate_document_local(LocalTranslateConfig(
                input_path=self.source, output_dir=self.source.parent, model=self.model,
                cancel_event=self.cancel, progress_callback=report_progress,
            ))
        except Exception as exc:
            from translator_core.models import JobResult
            result = JobResult(False, f"Falha na tradução local: {exc}")
        self.finished.emit(result)


class ArgosTranslationWorker(QObject):
    finished = Signal(object)
    progress = Signal(int, int)
    download = Signal(int, int)

    def __init__(self, config: ArgosTranslateConfig) -> None:
        super().__init__()
        self.config = config

    def run(self) -> None:
        def throttle(signal):
            last_update = float("-inf")

            def report(done: int, total: int) -> None:
                nonlocal last_update
                now = time.monotonic()
                if not done or done == total or now - last_update >= 0.1:
                    signal.emit(done, total)
                    last_update = now
            return report

        try:
            result = translate_renpy_argos(replace(
                self.config, progress_callback=throttle(self.progress),
                download_callback=throttle(self.download),
            ))
        except Exception as exc:
            result = JobResult(False, f"Falha na tradução Argos: {exc}")
        self.finished.emit(result)


class ChromeTranslationWorker(QObject):
    finished = Signal(object)
    progress = Signal(int, int)
    setup = Signal(int)

    def __init__(self, config: ChromeTranslateConfig) -> None:
        super().__init__()
        self.config = config

    def run(self) -> None:
        last_progress = float("-inf")

        def report(done: int, total: int) -> None:
            nonlocal last_progress
            now = time.monotonic()
            if done == total or now - last_progress >= 0.1:
                self.progress.emit(done, total)
                last_progress = now

        try:
            result = translate_renpy_chrome(replace(
                self.config, progress_callback=report, setup_callback=self.setup.emit,
            ))
        except Exception as exc:
            result = JobResult(False, f"Falha na tradução Chrome: {exc}")
        self.finished.emit(result)


class UnofficialTranslationWorker(QObject):
    finished = Signal(object)
    progress = Signal(int, int)
    paused = Signal(int)

    def __init__(self, source: Path, cancel: threading.Event, economical: bool = False, scope: str = "") -> None:
        super().__init__()
        self.source, self.cancel = source, cancel
        self.economical = economical
        self.scope = scope

    def run(self) -> None:
        last_progress = 0.0
        def report_progress(done: int, total: int) -> None:
            nonlocal last_progress
            now = time.monotonic()
            if done == total or now - last_progress >= 0.1:
                self.progress.emit(done, total)
                last_progress = now
        try:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(
                self.source, self.cancel, report_progress,
                max_workers=1 if self.economical else 3,
                minimum_request_interval=1.0 if self.economical else 0.0,
                rate_limit_retries=2, pause_callback=self.paused.emit, source_scope=self.scope,
            ))
        except Exception as exc:
            from translator_core.models import JobResult
            result = JobResult(False, f"Falha na tradução: {exc}")
        self.finished.emit(result)


def format_size(size_bytes: int) -> str:
    size = max(0, size_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def format_timestamp(value: str) -> str:
    if not value:
        return "-"
    return value.replace("T", " ").replace("+00:00", " UTC")


def theme_stylesheet(theme: str) -> str:
    if theme == DARK_THEME:
        colors = {
            "background": "#151a1b",
            "surface": "#202829",
            "surface_alt": "#293435",
            "text": "#eff2ea",
            "muted": "#aeb8b0",
            "border": "#3d4b49",
            "accent": "#e49b4a",
            "accent_hover": "#f0ae60",
            "accent_text": "#1b1510",
            "selection": "#3f5c58",
        }
    else:
        colors = {
            "background": "#f3f0e7",
            "surface": "#fffdf7",
            "surface_alt": "#e8e4d8",
            "text": "#233033",
            "muted": "#657275",
            "border": "#c8c6bc",
            "accent": "#c56c2e",
            "accent_hover": "#a9541e",
            "accent_text": "#fffaf2",
            "selection": "#d8e8df",
        }
    return f"""
        QWidget {{
            background: {colors['background']};
            color: {colors['text']};
            font-family: Bahnschrift, Aptos, "Segoe UI";
            font-size: 14px;
        }}
        QFrame#sidebar {{ background: {colors['surface_alt']}; border-right: 1px solid {colors['border']}; }}
        QFrame#topbar {{ background: {colors['surface']}; border-bottom: 1px solid {colors['border']}; }}
        QFrame#card {{ background: {colors['surface']}; border: 1px solid {colors['border']}; border-radius: 12px; }}
        QLabel {{ background: transparent; }}
        QLabel#brand {{ font-size: 21px; font-weight: 700; letter-spacing: 0.5px; }}
        QLabel#eyebrow {{ color: {colors['accent']}; font-size: 11px; font-weight: 700; letter-spacing: 1.2px; }}
        QLabel#pageTitle {{ font-size: 28px; font-weight: 700; }}
        QLabel#subtitle, QLabel#muted {{ color: {colors['muted']}; }}
        QLabel#metric {{ color: {colors['accent']}; font-size: 29px; font-weight: 700; }}
        QPushButton {{
            background: transparent; border: 1px solid transparent; border-radius: 8px;
            padding: 9px 12px; text-align: left;
        }}
        QPushButton:hover {{ background: {colors['selection']}; }}
        QPushButton:disabled {{ color: {colors['muted']}; background: transparent; border-color: transparent; }}
        QPushButton:checked {{ background: {colors['accent']}; color: {colors['accent_text']}; font-weight: 700; }}
        QPushButton#primary {{ background: {colors['accent']}; color: {colors['accent_text']}; font-weight: 700; }}
        QPushButton#primary:hover {{ background: {colors['accent_hover']}; }}
        QPushButton#primary:disabled {{ background: {colors['surface_alt']}; color: {colors['muted']}; }}
        QPushButton#danger {{ border-color: {colors['accent']}; color: {colors['accent']}; }}
        QPushButton#danger:hover {{ background: {colors['selection']}; }}
        QPushButton#modToggle {{
            background: {colors['surface_alt']}; border: 1px solid {colors['border']};
            border-radius: 16px; padding: 5px 12px; text-align: center; min-width: 105px;
        }}
        QPushButton#modToggle:checked {{ background: {colors['accent']}; color: {colors['accent_text']}; }}
        QPushButton#modToggle:disabled {{ background: {colors['surface_alt']}; color: {colors['muted']}; }}
        QPushButton#modToggle:hover:enabled, QPushButton#modToggle:focus {{ border-color: {colors['accent']}; }}
        QComboBox, QLineEdit, QSpinBox {{
            background: {colors['surface']}; color: {colors['text']};
            border: 1px solid {colors['border']}; border-radius: 7px; padding: 8px 10px;
            selection-background-color: {colors['selection']};
        }}
        QComboBox:hover, QLineEdit:hover, QSpinBox:hover {{ border-color: {colors['accent']}; }}
        QComboBox:focus, QLineEdit:focus, QSpinBox:focus {{ border: 1px solid {colors['accent']}; }}
        QComboBox::drop-down {{ border: 0; width: 30px; }}
        QComboBox QAbstractItemView {{
            background: {colors['surface']}; color: {colors['text']};
            border: 1px solid {colors['border']}; outline: 0;
            selection-background-color: {colors['selection']}; selection-color: {colors['text']};
            padding: 4px;
        }}
        QComboBox QAbstractItemView::item {{ min-height: 30px; padding: 4px 8px; }}
        QComboBox QAbstractItemView::item:hover {{ background: {colors['selection']}; color: {colors['text']}; }}
        QCheckBox {{ background: transparent; spacing: 9px; padding: 6px; border-radius: 6px; }}
        QCheckBox:hover {{ background: {colors['selection']}; }}
        QTableWidget {{ background: {colors['surface']}; border: 1px solid {colors['border']}; border-radius: 8px; gridline-color: {colors['border']}; }}
        QHeaderView::section {{ background: {colors['surface_alt']}; border: 0; border-bottom: 1px solid {colors['border']}; padding: 8px; font-weight: 700; }}
        QTableWidget::item {{ padding: 8px; }}
        QTableWidget::item:selected {{ background: {colors['selection']}; color: {colors['text']}; }}
        QTabWidget#importResultTabs::pane {{ border: 1px solid {colors['border']}; }}
        QTabWidget#importResultTabs QTabBar::tab {{
            background: {colors['surface']}; border: 1px solid {colors['border']}; padding: 8px 12px;
        }}
        QTabWidget#importResultTabs QTabBar::tab:selected {{
            background: {colors['surface_alt']}; border-bottom: 2px solid {colors['accent']};
        }}
    """


class Card(QFrame):
    def __init__(self, title: str, value: str, description: str) -> None:
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(5)
        title_label = QLabel(title)
        title_label.setObjectName("muted")
        value_label = QLabel(value)
        value_label.setObjectName("metric")
        description_label = QLabel(description)
        description_label.setObjectName("muted")
        description_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(value_label)
        layout.addWidget(description_label)
        layout.addStretch()


class ProjectPathInput(QLineEdit):
    project_dropped = Signal(str)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        selected = next((path for path in paths if path.is_dir()), None)
        if selected is None:
            selected = next((path.parent for path in paths if path.is_file()), None)
        if selected is not None:
            self.project_dropped.emit(str(selected))
            event.acceptProposedAction()
        else:
            event.ignore()


class ProjectDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        view = self.parent()
        return QSize(216, 165) if view.viewMode() == QListWidget.IconMode else QSize(500, 68)

    def paint(self, painter, option, index) -> None:
        data = index.data(Qt.UserRole + 1) or {}
        grid = self.parent().viewMode() == QListWidget.IconMode
        selected = bool(option.state & QStyle.State_Selected)
        dark = self.parent().window().theme == DARK_THEME
        surface = QColor("#293435" if dark else "#fffdf7")
        border = QColor("#e49b4a" if selected else ("#455553" if dark else "#d2cec3"))
        text = QColor("#eff2ea" if dark else "#233033")
        muted = QColor("#aeb8b0" if dark else "#657275")
        accent = QColor(data.get("color", "#bd79a1"))
        rect = option.rect.adjusted(5, 5, -5, -5)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(border)
        painter.setBrush(surface)
        painter.drawRoundedRect(rect, 8, 8)
        painter.fillRect(QRect(rect.left() + 1, rect.top() + 9, 4, max(0, rect.height() - 18)), accent)
        icon = index.data(Qt.DecorationRole)
        icon_size = 46 if grid else 38
        icon_x = rect.left() + 16
        icon_y = rect.top() + (14 if grid else (rect.height() - icon_size) // 2)
        if isinstance(icon, QIcon) and not icon.isNull():
            icon.paint(painter, QRect(icon_x, icon_y, icon_size, icon_size))
        title_font = QFont(option.font)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(text)
        name = str(data.get("name", "Projeto"))
        if grid:
            title_rect = QRect(rect.left() + 16, rect.top() + 66, rect.width() - 30, 23)
            painter.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter, painter.fontMetrics().elidedText(name, Qt.ElideRight, title_rect.width()))
            painter.setFont(option.font)
            painter.setPen(muted)
            painter.drawText(QRect(rect.left() + 16, rect.top() + 91, rect.width() - 30, 20), Qt.AlignLeft | Qt.AlignVCenter, str(data.get("engine", "")))
            painter.drawText(QRect(rect.left() + 16, rect.top() + 114, rect.width() - 30, 20), Qt.AlignLeft | Qt.AlignVCenter, str(data.get("status", "")))
            painter.drawText(QRect(rect.left() + 16, rect.top() + 136, rect.width() - 30, 18), Qt.AlignLeft | Qt.AlignVCenter, str(data.get("memory", "")))
        else:
            left = rect.left() + 68
            available = max(80, rect.width() - 80)
            title_rect = QRect(left, rect.top() + 8, available, 22)
            painter.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter, painter.fontMetrics().elidedText(name, Qt.ElideRight, available))
            painter.setFont(option.font)
            painter.setPen(muted)
            details = "   |   ".join(str(data.get(k, "")) for k in ("engine", "status", "memory"))
            details_rect = QRect(left, rect.top() + 32, available, 21)
            painter.drawText(details_rect, Qt.AlignLeft | Qt.AlignVCenter, painter.fontMetrics().elidedText(details, Qt.ElideRight, available))
        painter.restore()


class MainWindow(QMainWindow):
    lint_changed = Signal(object, str, object)

    def __init__(self) -> None:
        super().__init__()
        self.settings = QSettings("InterfaceTradutores", "PySide6Preview")
        self.theme = str(self.settings.value(THEME_KEY, LIGHT_THEME))
        self.memory_rows: list[RenpyTranslationMemoryInfo] = []
        self.nav_buttons: list[QPushButton] = []
        self.review_acknowledged = {}
        self.review_txt_versions = {}
        self.review_import_key = None
        try:
            self.projects = json.loads(str(self.settings.value("library/projects", "[]")))
            if not isinstance(self.projects, list):
                self.projects = []
        except (ValueError, TypeError):
            self.projects = []
        try:
            self.game_folders = json.loads(str(self.settings.value("library/folders", "[]")))
            if not isinstance(self.game_folders, list):
                self.game_folders = []
            self.game_folders = [p for p in self.game_folders if isinstance(p, str)]
        except (ValueError, TypeError):
            self.game_folders = []
        self.scan_thread: QThread | None = None
        self.export_thread: QThread | None = None
        self.import_thread: QThread | None = None
        self.translation_thread: QThread | None = None
        self.lint_process: QProcess | None = None
        self.lint_cancelled = False
        self.translation_cancel = threading.Event()
        self.import_after_translation = False
        self.automatic_flow = False
        self.generated_path: Path | None = None
        self.pending_txt: tuple[str, str, Path] | None = None
        self.export_project: str | None = None
        self.export_engine: str | None = None
        self.export_language = "portuguese"
        self.last_import_scope: str | None = None
        self.game_process = None
        self.game_project: Path | None = None
        self.game_started_at = 0.0
        self.game_timer = QTimer(self)
        self.game_timer.setInterval(1000)
        self.game_timer.timeout.connect(self.check_preparation_game)

        self.setWindowTitle(f"{APP_NAME} - {APP_VERSION}")
        self.resize(1180, 760)
        self.setMinimumSize(960, 620)
        self.setAcceptDrops(True)
        self._build_ui()
        self.apply_theme(self.theme)
        self.refresh_memory_data()
        self.refresh_library()
        self.start_library_scan()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(236)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(18, 20, 18, 18)
        sidebar_layout.setSpacing(6)
        brand = QLabel("INTERFACE\nTRADUTORES")
        brand.setObjectName("brand")
        sidebar_layout.addWidget(brand)
        caption = QLabel("APLICATIVO DE TRADUÇÃO")
        caption.setObjectName("eyebrow")
        sidebar_layout.addWidget(caption)
        sidebar_layout.addSpacing(20)

        self.stack = QStackedWidget()
        pages = [
            ("Visão geral", self._build_overview_page()),
            ("Projeto", self._build_project_page()),
            ("Exportar", self._build_export_page()),
            ("Tradução automática", self._build_translation_page()),
            ("Importar", self._build_import_page()),
            ("Memórias", self._build_memory_page()),
            ("Configurações", self._build_settings_page()),
            ("Revisão Ren'Py", self._build_review_page()),
            ("Revisão RPG Maker", self._build_rpgm_review_page()),
            ("Revisão Godot", self._build_godot_review_page()),
        ]
        for index, (label, page) in enumerate(pages):
            button = QPushButton(label)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, item=index: self.show_page(item))
            sidebar_layout.addWidget(button)
            self.nav_buttons.append(button)
            self.stack.addWidget(page)
        sidebar_layout.insertWidget(sidebar_layout.indexOf(self.nav_buttons[5]), self.nav_buttons[PAGE_REVIEW])
        sidebar_layout.insertWidget(sidebar_layout.indexOf(self.nav_buttons[5]), self.nav_buttons[PAGE_RPGM_REVIEW])
        sidebar_layout.insertWidget(sidebar_layout.indexOf(self.nav_buttons[5]), self.nav_buttons[PAGE_GODOT_REVIEW])
        sidebar_layout.addStretch()
        preview_note = QLabel("Ren'Py · RPG Maker · Unity · Godot")
        preview_note.setObjectName("muted")
        preview_note.setWordWrap(True)
        sidebar_layout.addWidget(preview_note)
        layout.addWidget(sidebar)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        topbar = QFrame()
        topbar.setObjectName("topbar")
        topbar_layout = QHBoxLayout(topbar)
        topbar_layout.setContentsMargins(26, 13, 26, 13)
        self.breadcrumb = QLabel("VISÃO GERAL")
        self.breadcrumb.setObjectName("eyebrow")
        topbar_layout.addWidget(self.breadcrumb)
        topbar_layout.addStretch()
        self.theme_button = QPushButton()
        self.theme_button.setAccessibleName("Alternar tema claro e escuro")
        self.theme_button.clicked.connect(self.toggle_theme)
        topbar_layout.addWidget(self.theme_button)
        content_layout.addWidget(topbar)
        content_layout.addWidget(self.stack, 1)
        layout.addWidget(content, 1)
        self.engine_combo.currentIndexChanged.connect(self.refresh_engine_workflow)
        self.project_input.textChanged.connect(lambda: self.translated_input.clear() if self.engine_combo.currentData() == "godot" else None)
        self.project_input.textChanged.connect(self.refresh_export_context)
        self.refresh_engine_workflow()
        self.show_page(0)

    def _page_shell(self, title: str, subtitle: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(34, 28, 34, 30)
        layout.setSpacing(16)
        title_label = QLabel(title)
        title_label.setObjectName("pageTitle")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("subtitle")
        subtitle_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(subtitle_label)
        return page, layout

    def _build_overview_page(self) -> QWidget:
        page, layout = self._page_shell("Seu estúdio de tradução.", "Escolha um jogo da biblioteca para começar.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        self.memory_count_card = Card("MEMÓRIAS REN'PY", "-", "Memórias persistentes disponíveis.")
        self.phrase_count_card = Card("FALAS SALVAS", "-", "Traduções disponíveis para reaproveitamento.")
        grid.addWidget(self.memory_count_card, 0, 0)
        grid.addWidget(self.phrase_count_card, 0, 1)
        layout.addLayout(grid)
        toolbar = QHBoxLayout()
        library_title = QLabel("PROJETOS")
        library_title.setObjectName("eyebrow")
        toolbar.addWidget(library_title)
        toolbar.addStretch()
        self.scan_button = QPushButton("Atualizar jogos")
        self.scan_button.clicked.connect(self.start_library_scan)
        toolbar.addWidget(self.scan_button)
        add_project = QPushButton("+ Adicionar projeto")
        add_project.clicked.connect(lambda: self.show_page(1))
        toolbar.addWidget(add_project)
        grid_button = QPushButton("▦")
        grid_button.setToolTip("Exibir projetos em grade")
        grid_button.clicked.connect(lambda: self.set_library_view(True))
        toolbar.addWidget(grid_button)
        list_button = QPushButton("☰")
        list_button.setToolTip("Exibir projetos em lista")
        list_button.clicked.connect(lambda: self.set_library_view(False))
        toolbar.addWidget(list_button)
        layout.addLayout(toolbar)
        self.library_status = QLabel("Adicione pastas de jogos em Configurações para descobri-los automaticamente.")
        self.library_status.setObjectName("muted")
        self.library_status.setWordWrap(True)
        layout.addWidget(self.library_status)
        self.library = QListWidget()
        self.library.setItemDelegate(ProjectDelegate(self.library))
        self.library.setContextMenuPolicy(Qt.CustomContextMenu)
        self.library.customContextMenuRequested.connect(self.library_context_menu)
        self.library.itemDoubleClicked.connect(self.launch_library_game)
        self.library.setSelectionMode(QAbstractItemView.SingleSelection)
        layout.addWidget(self.library, 1)
        self.set_library_view(str(self.settings.value("library/view", "grid")) == "grid")
        next_card = QFrame()
        next_card.setObjectName("card")
        next_layout = QVBoxLayout(next_card)
        next_layout.setContentsMargins(20, 18, 20, 18)
        heading = QLabel("PRIMEIRO MARCO DA MIGRAÇÃO")
        heading.setObjectName("eyebrow")
        text = QLabel(
            "A tela de Memórias Ren'Py já usa os dados reais do aplicativo. "
            "Selecione-a no menu para testar a listagem, backup e exclusão segura."
        )
        text.setWordWrap(True)
        next_layout.addWidget(heading)
        next_layout.addWidget(text)
        # The project list is the main action area on the overview screen.
        quick_button = QPushButton("Selecionar projeto e exportar")
        quick_button.setObjectName("primary")
        quick_button.clicked.connect(lambda: self.show_page(2))
        layout.addWidget(quick_button, alignment=Qt.AlignLeft)
        return page

    def set_library_view(self, grid: bool) -> None:
        self.library.setViewMode(QListWidget.IconMode if grid else QListWidget.ListMode)
        self.library.setIconSize(QSize(64, 64) if grid else QSize(32, 32))
        self.library.setGridSize(QSize(226, 180) if grid else QSize())
        self.library.setResizeMode(QListWidget.Adjust)
        self.library.setWordWrap(True)
        self.library.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.library.verticalScrollBar().setSingleStep(24)
        self.settings.setValue("library/view", "grid" if grid else "list")

    def start_library_scan(self) -> None:
        if self.scan_thread is not None:
            return
        if not self.game_folders:
            self.library_status.setText("Adicione pastas de jogos em Configurações para descobri-los automaticamente.")
            self.refresh_library()
            return
        self.scan_button.setEnabled(False)
        self.library_status.setText("Procurando jogos nas pastas configuradas...")
        self.scan_thread = QThread(self)
        self.scan_worker = LibraryScanWorker(list(self.game_folders))
        self.scan_worker.moveToThread(self.scan_thread)
        self.scan_thread.started.connect(self.scan_worker.run)
        self.scan_worker.finished.connect(self.library_scan_complete)
        self.scan_worker.finished.connect(self.scan_thread.quit)
        self.scan_worker.finished.connect(self.scan_worker.deleteLater)
        self.scan_thread.finished.connect(lambda: setattr(self, "scan_thread", None))
        self.scan_thread.finished.connect(self.scan_thread.deleteLater)
        self.scan_thread.start()

    @Slot(object)
    def library_scan_complete(self, result: object) -> None:
        found, warnings = result
        known = {os.path.normcase(str(entry.get("path", ""))) for entry in self.projects if isinstance(entry, dict)}
        added = 0
        for path, engine in found:
            key = os.path.normcase(path)
            if key not in known:
                self.projects.append({"path": path, "engine": engine, "translated": False})
                known.add(key)
                added += 1
        if added:
            self.settings.setValue("library/projects", json.dumps(self.projects, ensure_ascii=False))
        self.refresh_library()
        self.scan_button.setEnabled(True)
        summary = f"Busca concluída: {len(found)} jogo(s) encontrado(s), {added} adicionado(s)."
        if warnings:
            summary += f" Não foi possível acessar {len(warnings)} pasta(s)."
            self.library_status.setToolTip("\n".join(warnings))
        else:
            self.library_status.setToolTip("")
        self.library_status.setText(summary)

    def remember_project(self, path: str, engine: str, translated: bool = False) -> None:
        resolved = str(Path(path).resolve())
        entry = next((p for p in self.projects if isinstance(p, dict) and p.get("path") == resolved), None)
        if entry is None:
            entry = {"path": resolved, "engine": engine, "translated": False}
            self.projects.append(entry)
        entry["engine"] = engine
        if translated:
            entry["translated"] = True
        self.settings.setValue("library/projects", json.dumps(self.projects, ensure_ascii=False))
        self.refresh_library()

    def refresh_library(self) -> None:
        self.library.clear()
        provider = QFileIconProvider()
        for entry in self.projects:
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                continue
            path = Path(entry["path"])
            engine = str(entry.get("engine", "renpy"))
            version = None
            if engine == "renpy" and path.is_dir():
                version = detectar_versao_renpy(path)
            elif engine == "rpgm" and path.is_dir():
                version = detectar_versao_rpgm(path)
            elif engine == "godot" and path.is_dir():
                try:
                    version = godot_core.describe(path)
                except (OSError, ValueError):
                    pass
            memory = (translation_memory_root() / f"{_memory_game_key(path)}.json").is_file() if engine == "renpy" else False
            if engine == "rpgm":
                memory = rpgm_memory.has_memory(path)
            elif engine == "godot":
                memory = godot_memory.has_memory(path)
            status = "Traduzido neste app" if entry.get("translated") else "Tradução não confirmada"
            if engine == "godot":
                status = "Cópia piloto disponível" if godot_core.latest_copy(path, self.godot_workspace()) else "Tradução experimental"
            if engine == "rpgm" and version in RGSS_VERSIONS and vxace_validation_message(path, version):
                status = "Detectado · requer dados soltos"
            item = QListWidgetItem(path.name)
            item.setData(Qt.UserRole, entry)
            item.setData(Qt.UserRole + 1, {
                "name": path.name,
                "engine": f"{engine.upper()}  {version or ''}".strip(),
                "status": status,
                "memory": f"Memória: {'sim' if memory else 'não'}",
                "color": {"renpy": "#cf70a7", "rpgm": "#5c95c9", "unity": "#df8a43"}.get(engine, "#999999"),
            })
            item.setToolTip(str(path))
            item.setForeground(QColor({"renpy": "#cf70a7", "rpgm": "#5c95c9", "unity": "#df8a43"}.get(engine, "#999999")))
            exe = detectar_executavel_jogo(path) if path.is_dir() else None
            if exe:
                item.setIcon(provider.icon(QFileInfo(str(exe))))
            self.library.addItem(item)

    def select_library_project(self, item: QListWidgetItem) -> None:
        entry = item.data(Qt.UserRole)
        path = Path(entry["path"])
        if not path.is_dir():
            QMessageBox.warning(self, "Projeto", f"Pasta não encontrada:\n{path}")
            return
        if not self.show_page(PAGE_PROJECT):
            return
        self.project_input.setText(str(path))
        index = self.engine_combo.findData(entry.get("engine"))
        if index >= 0:
            self.engine_combo.setCurrentIndex(index)

    def launch_library_game(self, item: QListWidgetItem) -> None:
        entry = item.data(Qt.UserRole)
        project = Path(entry["path"])
        if not project.is_dir():
            QMessageBox.warning(self, "Abrir jogo", f"Pasta do projeto não encontrada:\n{project}")
            return
        try:
            executable = detectar_executavel_jogo(project)
            if executable is None:
                selected, _ = QFileDialog.getOpenFileName(self, "Selecione o executável do jogo", str(project))
                if not selected:
                    return
                executable = Path(selected)
            abrir_processo_jogo(executable, project)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Abrir jogo", f"Não foi possível iniciar o jogo:\n{exc}")

    def library_context_menu(self, position) -> None:
        item = self.library.itemAt(position)
        if item is None:
            return
        entry = item.data(Qt.UserRole)
        path = Path(entry["path"])
        menu = QMenu(self)
        select = menu.addAction("Abrir projeto no aplicativo")
        folder = menu.addAction("Abrir pasta")
        remove = menu.addAction("Remover da biblioteca")
        trash = menu.addAction("Mover pasta do projeto para a lixeira")
        action = menu.exec(self.library.mapToGlobal(position))
        if action == select:
            self.select_library_project(item)
        elif action == folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        elif action == trash:
            if not path.is_dir() or path.is_symlink() or path == Path(path.anchor) or path == Path.home():
                QMessageBox.warning(self, "Excluir projeto", "Não é possível mover esta pasta para a lixeira.")
                return
            if QMessageBox.warning(self, "Mover projeto para a lixeira", f"Mover a pasta inteira e todo o seu conteúdo para a lixeira?\n\n{path}\n\nA memória de tradução será mantida.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            if not QFile.moveToTrash(str(path)):
                QMessageBox.warning(self, "Excluir projeto", "Não foi possível mover a pasta para a lixeira. Nenhuma exclusão permanente foi tentada.")
                return
            self.projects.remove(entry)
        elif action == remove:
            self.projects.remove(entry)
        else:
            return
        self.settings.setValue("library/projects", json.dumps(self.projects, ensure_ascii=False))
        self.refresh_library()

    def _build_project_page(self) -> QWidget:
        page, layout = self._page_shell("Projeto", "Escolha a engine e a pasta do jogo para começar.")
        layout.addWidget(QLabel("Engine"))
        self.engine_combo = QComboBox()
        for label, value in (("Ren'Py", "renpy"), ("RPG Maker", "rpgm"), ("Unity", "unity"), ("Godot (experimental)", "godot")):
            self.engine_combo.addItem(label, value)
        layout.addWidget(self.engine_combo)
        self.unity_controls = QWidget()
        unity_layout = QVBoxLayout(self.unity_controls)
        unity_layout.setContentsMargins(0, 0, 0, 0)
        self.unity_tables = QComboBox()
        self.unity_tables.addItem("Unity: arquivos textuais, sem tabela", "")
        unity_layout.addWidget(self.unity_tables)
        detect_tables = QPushButton("Detectar tabelas de idioma Unity")
        detect_tables.clicked.connect(self.detect_unity_tables)
        unity_layout.addWidget(detect_tables, alignment=Qt.AlignLeft)
        layout.addWidget(self.unity_controls)
        layout.addWidget(QLabel("Pasta do projeto"))
        row = QHBoxLayout()
        self.project_input = ProjectPathInput()
        self.project_input.setPlaceholderText("Arraste a pasta do jogo aqui ou selecione-a")
        self.project_input.project_dropped.connect(self.set_dropped_project)
        row.addWidget(self.project_input, 1)
        browse = QPushButton("Selecionar pasta")
        browse.clicked.connect(self.pick_project)
        row.addWidget(browse)
        layout.addLayout(row)
        self.project_folder_button = QPushButton("Abrir pasta do projeto")
        self.project_folder_button.clicked.connect(self.open_project_folder)
        layout.addWidget(self.project_folder_button, alignment=Qt.AlignLeft)
        self.renpy_controls = QWidget()
        renpy_layout = QVBoxLayout(self.renpy_controls)
        renpy_layout.setContentsMargins(0, 0, 0, 0)
        guide = QLabel("Para gerar os arquivos de tradução: abra o launcher Ren'Py, selecione o jogo e use Generate Translations. Informe o mesmo nome configurado neste aplicativo (padrão: portuguese). O launcher criará a pasta em game/tl/.")
        guide.setWordWrap(True)
        renpy_layout.addWidget(guide)
        prep = QHBoxLayout()
        for label, action in (("Detectar versão Ren'Py", self.detect_renpy_version), ("Executar UnRen", self.run_unren_folder), ("Abrir launcher Ren'Py", self.open_renpy_launcher)):
            button = QPushButton(label)
            button.clicked.connect(action)
            prep.addWidget(button)
        renpy_layout.addLayout(prep)
        self.preparation_status = QLabel("Preparação Ren'Py: selecione o projeto.")
        self.preparation_status.setObjectName("muted")
        self.preparation_status.setWordWrap(True)
        renpy_layout.addWidget(self.preparation_status)
        game_actions = QHBoxLayout()
        for label, action in (("Abrir jogo para preparação", self.open_game_for_preparation), ("Launcher manual", self.open_manual_launcher)):
            button = QPushButton(label)
            button.clicked.connect(action)
            game_actions.addWidget(button)
        game_actions.addStretch()
        renpy_layout.addLayout(game_actions)
        self.renpy_mods_button = QPushButton("Ferramentas Ren'Py")
        self.renpy_mods_button.setToolTip("Ativar ou desativar o URM e os desbloqueadores de galeria neste jogo")
        self.renpy_mods_button.clicked.connect(self.open_renpy_mods)
        project_tools = QHBoxLayout()
        project_tools.addWidget(self.renpy_mods_button)
        self.renpy_diagnostics_button = QPushButton("Diagnóstico Ren'Py")
        self.renpy_diagnostics_button.setToolTip("Verificar scripts com Lint, ler logs e acessar o console do jogo")
        self.renpy_diagnostics_button.clicked.connect(self.open_renpy_diagnostics)
        project_tools.addWidget(self.renpy_diagnostics_button)
        project_tools.addStretch()
        renpy_layout.addLayout(project_tools)
        layout.addWidget(self.renpy_controls)
        self.rpgm_version_status = QLabel()
        self.rpgm_version_status.setWordWrap(True)
        self.rpgm_version_status.setObjectName("muted")
        layout.addWidget(self.rpgm_version_status)
        self.godot_project_status = QLabel()
        self.godot_project_status.setWordWrap(True)
        layout.addWidget(self.godot_project_status)
        self.engine_combo.currentIndexChanged.connect(self.refresh_project_engine_controls)
        self.refresh_project_engine_controls()
        go = QPushButton("Continuar para exportação")
        go.setObjectName("primary")
        go.clicked.connect(lambda: self.show_page(2))
        layout.addWidget(go, alignment=Qt.AlignLeft)
        layout.addStretch()
        return page

    def refresh_project_engine_controls(self) -> None:
        engine = self.engine_combo.currentData()
        self.renpy_controls.setVisible(engine == "renpy")
        self.unity_controls.setVisible(engine == "unity")

    def _build_export_page(self) -> QWidget:
        page, layout = self._page_shell("Exportar textos", "Gere o TXT para tradução usando o projeto selecionado.")
        self.project_summary = QLabel()
        self.project_summary.setWordWrap(True)
        layout.addWidget(self.project_summary)
        choose = QPushButton("Escolher ou alterar projeto")
        choose.clicked.connect(lambda: self.show_page(1))
        layout.addWidget(choose, alignment=Qt.AlignLeft)
        self.reuse_check = QCheckBox("Reaproveitar traduções anteriores (Ren'Py)")
        self.reuse_check.setChecked(True)
        self.reuse_check.toggled.connect(self.save_rpgm_memory_preference)
        memory_actions = QHBoxLayout()
        memory_actions.addWidget(self.reuse_check)
        self.rpgm_memory_button = QPushButton("Gerenciar memórias RPG Maker")
        self.rpgm_memory_button.clicked.connect(lambda: self.open_memory_manager("rpgm"))
        memory_actions.addWidget(self.rpgm_memory_button)
        self.godot_memory_button = QPushButton("Gerenciar memórias Godot")
        self.godot_memory_button.clicked.connect(lambda: self.open_memory_manager("godot"))
        memory_actions.addWidget(self.godot_memory_button)
        memory_actions.addStretch()
        layout.addLayout(memory_actions)
        self.rpgm_memory_status = QLabel()
        self.rpgm_memory_status.setObjectName("muted")
        self.rpgm_memory_status.setWordWrap(True)
        layout.addWidget(self.rpgm_memory_status)
        self.memory_preference_project: str | None = None
        self.rpgm_memory_available = False
        self.renpy_reuse_preference = True
        self.rpgm_export_hint = QLabel("RPG Maker MV/MZ: exporta diálogos, escolhas, termos padrão da interface e campos conhecidos.")
        self.rpgm_export_hint.setWordWrap(True)
        self.rpgm_export_hint.setObjectName("muted")
        layout.addWidget(self.rpgm_export_hint)
        self.plugin_labels_check = QCheckBox("Incluir textos de plugins compatíveis")
        self.plugin_labels_check.setToolTip("Exporta só os campos de exibição reconhecidos nos plugins do jogo. A importação cria backup.")
        self.plugin_labels_check.toggled.connect(self.save_plugin_label_preference)
        plugin_row = QHBoxLayout()
        plugin_row.addWidget(self.plugin_labels_check)
        self.plugin_labels_details = QPushButton("Ver cobertura dos plugins")
        self.plugin_labels_details.clicked.connect(self.show_plugin_label_coverage)
        plugin_row.addWidget(self.plugin_labels_details)
        plugin_row.addStretch()
        layout.addLayout(plugin_row)
        self.plugin_labels_status = QLabel()
        self.plugin_labels_status.setObjectName("muted")
        self.plugin_labels_status.setWordWrap(True)
        layout.addWidget(self.plugin_labels_status)
        self.plugin_labels_project: str | None = None
        self.plugin_label_coverage = None
        self.folder_filter_button = QPushButton("Escolher pastas Ren'Py a ignorar")
        self.folder_filter_button.clicked.connect(self.choose_renpy_excluded_folders)
        self.folder_filter_button.setVisible(self.engine_combo.currentData() == "renpy")
        self.engine_combo.currentIndexChanged.connect(lambda: self.folder_filter_button.setVisible(self.engine_combo.currentData() == "renpy"))
        layout.addWidget(self.folder_filter_button, alignment=Qt.AlignLeft)
        self.folder_filter_status = QLabel()
        self.folder_filter_status.setObjectName("muted")
        self.folder_filter_status.setWordWrap(True)
        self.folder_filter_status.setVisible(self.engine_combo.currentData() == "renpy")
        self.engine_combo.currentIndexChanged.connect(lambda: self.folder_filter_status.setVisible(self.engine_combo.currentData() == "renpy"))
        self.project_input.textChanged.connect(self.update_renpy_folder_filter_status)
        self.update_renpy_folder_filter_status()
        layout.addWidget(self.folder_filter_status)
        self.export_button = QPushButton("Exportar textos")
        self.export_button.setObjectName("primary")
        self.export_button.clicked.connect(self.start_export)
        layout.addWidget(self.export_button, alignment=Qt.AlignLeft)
        self.export_status = QLabel("O TXT será salvo no workspace da engine.")
        self.export_status.setObjectName("muted")
        self.export_status.setWordWrap(True)
        self.export_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.export_status)
        self.rpgm_export_report_button = QPushButton("Ver cobertura da exportação")
        self.rpgm_export_report_button.clicked.connect(lambda: self.show_rpgm_report(importing=False))
        layout.addWidget(self.rpgm_export_report_button, alignment=Qt.AlignLeft)
        self.godot_export_report_button = QPushButton("Ver cobertura Godot")
        self.godot_export_report_button.clicked.connect(lambda: self.show_godot_report(importing=False))
        layout.addWidget(self.godot_export_report_button, alignment=Qt.AlignLeft)
        self.open_export_button = QPushButton("Abrir TXT gerado")
        self.open_export_button.setEnabled(False)
        self.open_export_button.clicked.connect(self.open_export)
        layout.addWidget(self.open_export_button, alignment=Qt.AlignLeft)
        self.open_export_folder_button = QPushButton("Abrir pasta do TXT")
        self.open_export_folder_button.setEnabled(False)
        self.open_export_folder_button.clicked.connect(self.open_export_folder)
        layout.addWidget(self.open_export_folder_button, alignment=Qt.AlignLeft)
        split_row = QHBoxLayout()
        split_row.addWidget(QLabel("Partes:"))
        self.parts_count = QSpinBox()
        self.parts_count.setRange(2, 999)
        self.parts_count.setValue(4)
        split_row.addWidget(self.parts_count)
        self.split_button = QPushButton("Dividir TXT")
        self.split_button.clicked.connect(self.split_export)
        split_row.addWidget(self.split_button)
        self.join_button = QPushButton("Juntar partes traduzidas")
        self.join_button.clicked.connect(self.join_export)
        split_row.addWidget(self.join_button)
        split_row.addStretch()
        layout.addLayout(split_row)
        self.keep_parts_check = QCheckBox("Manter partes após juntar")
        layout.addWidget(self.keep_parts_check)
        go_import = QPushButton("Continuar para importação manual")
        go_import.clicked.connect(lambda: self.show_page(PAGE_IMPORT))
        layout.addWidget(go_import, alignment=Qt.AlignLeft)
        go_translate = QPushButton("Continuar para tradução automática")
        go_translate.clicked.connect(lambda: self.show_page(PAGE_TRANSLATE))
        layout.addWidget(go_translate, alignment=Qt.AlignLeft)
        layout.addStretch()
        return page

    def _build_translation_page(self) -> QWidget:
        page, layout = self._page_shell("Tradução automática", "Traduza o TXT exportado usando o serviço escolhido.")
        self.translation_summary = QLabel("Exporte um projeto antes de traduzir.")
        self.translation_summary.setWordWrap(True)
        self.translation_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.translation_summary)
        layout.addWidget(QLabel("Serviço de tradução"))
        self.translation_provider = QComboBox()
        self.translation_provider.addItem("Ollama (local)", "ollama")
        self.translation_provider.addItem("Google não oficial (experimental)", GOOGLE_JSON)
        self.translation_provider.addItem("Argos (local, experimental)", ARGOS_LOCAL)
        self.translation_provider.addItem("Chrome Translator (local, experimental)", CHROME_LOCAL)
        saved_provider = str(self.settings.value("translation/provider", "ollama"))
        if saved_provider == "google-mobile":
            saved_provider = GOOGLE_JSON
        self.translation_provider.setCurrentIndex(max(0, self.translation_provider.findData(saved_provider)))
        layout.addWidget(self.translation_provider)
        self.provider_details = QStackedWidget()
        ollama_panel = QWidget()
        ollama_layout = QVBoxLayout(ollama_panel)
        ollama_layout.setContentsMargins(0, 0, 0, 0)
        ollama_layout.addWidget(QLabel("Modelo Ollama"))
        self.ollama_model = QLineEdit(str(self.settings.value("ollama/model", DEFAULT_MODEL)))
        self.ollama_model.setPlaceholderText("Modelo Ollama")
        ollama_layout.addWidget(self.ollama_model)
        local_hint = QLabel("A tradução é processada localmente; o Ollama e o modelo precisam estar disponíveis.")
        local_hint.setObjectName("muted")
        local_hint.setWordWrap(True)
        ollama_layout.addWidget(local_hint)
        self.provider_details.addWidget(ollama_panel)
        online_panel = QWidget()
        online_layout = QVBoxLayout(online_panel)
        online_layout.setContentsMargins(0, 0, 0, 0)
        online_hint = QLabel("Experimental e somente Ren'Py. As falas são enviadas pela internet; o serviço pode impor limites ou deixar de funcionar.")
        online_hint.setObjectName("muted")
        online_hint.setWordWrap(True)
        online_layout.addWidget(online_hint)
        self.google_economy_check = QCheckBox("Ritmo econômico (mais lento; recomendado para jogos grandes)")
        self.google_economy_check.setChecked(self.settings.value("translation/google_economy", False, type=bool))
        self.google_economy_check.toggled.connect(lambda checked: self.settings.setValue("translation/google_economy", checked))
        self.google_economy_check.setToolTip("Usa um lote por vez e aguarda pelo menos um segundo entre requisições. Não garante evitar limites.")
        online_layout.addWidget(self.google_economy_check)
        self.provider_details.addWidget(online_panel)
        argos_panel = QWidget()
        argos_layout = QVBoxLayout(argos_panel)
        argos_layout.setContentsMargins(0, 0, 0, 0)
        argos_hint = QLabel("Inglês → português brasileiro. Após baixar o modelo, roda na CPU sem enviar o texto pela internet.")
        argos_hint.setObjectName("muted")
        argos_hint.setWordWrap(True)
        argos_layout.addWidget(argos_hint)
        self.argos_reuse_google = QCheckBox("Aproveitar as falas já validadas no progresso do Google")
        self.argos_reuse_google.setChecked(True)
        self.argos_reuse_google.setToolTip("Usa somente o progresso desta exportação, sem alterá-lo.")
        self.argos_reuse_google.setEnabled(False)
        argos_layout.addWidget(self.argos_reuse_google)
        self.provider_details.addWidget(argos_panel)
        chrome_panel = QWidget()
        chrome_layout = QVBoxLayout(chrome_panel)
        chrome_layout.setContentsMargins(0, 0, 0, 0)
        chrome_hint = QLabel("Somente Ren'Py, inglês → português. Requer o Google Chrome instalado e atualizado. O app usa um perfil separado e a tradução roda no navegador, sem enviar as falas.")
        chrome_hint.setObjectName("muted")
        chrome_hint.setWordWrap(True)
        chrome_layout.addWidget(chrome_hint)
        self.provider_details.addWidget(chrome_panel)
        layout.addWidget(self.provider_details)
        self.translation_provider.currentIndexChanged.connect(self.update_translation_provider)
        self.update_translation_provider()
        actions = QHBoxLayout()
        self.translate_button = QPushButton("Traduzir TXT exportado")
        self.translate_button.setObjectName("primary")
        self.translate_button.clicked.connect(self.start_local_translation)
        actions.addWidget(self.translate_button)
        self.cancel_translate_button = QPushButton("Cancelar tradução")
        self.cancel_translate_button.setEnabled(False)
        self.cancel_translate_button.clicked.connect(self.cancel_local_translation)
        actions.addWidget(self.cancel_translate_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.auto_button = QPushButton("Exportar + traduzir + importar automaticamente")
        self.auto_button.clicked.connect(self.start_automatic_flow)
        layout.addWidget(self.auto_button, alignment=Qt.AlignLeft)
        self.translation_status = QLabel("")
        self.translation_status.setObjectName("muted")
        self.translation_status.setWordWrap(True)
        self.translation_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.translation_status)
        pending_actions = QHBoxLayout()
        self.restore_translation_button = QPushButton("Abrir exportação salva")
        self.restore_translation_button.clicked.connect(self.restore_translation_export)
        pending_actions.addWidget(self.restore_translation_button)
        self.export_pending_button = QPushButton("Exportar pendências")
        self.export_pending_button.clicked.connect(self.export_translation_pending)
        pending_actions.addWidget(self.export_pending_button)
        self.import_pending_button = QPushButton("Carregar pendências traduzidas")
        self.import_pending_button.clicked.connect(self.import_translation_pending)
        pending_actions.addWidget(self.import_pending_button)
        pending_actions.addStretch()
        layout.addLayout(pending_actions)
        pending_links = QHBoxLayout()
        self.open_pending_txt_button = QPushButton("Abrir TXT das pendências")
        self.open_pending_txt_button.clicked.connect(lambda: self.open_pending_export(folder=False))
        pending_links.addWidget(self.open_pending_txt_button)
        self.open_pending_folder_button = QPushButton("Abrir pasta das pendências")
        self.open_pending_folder_button.clicked.connect(lambda: self.open_pending_export(folder=True))
        pending_links.addWidget(self.open_pending_folder_button)
        pending_links.addStretch()
        layout.addLayout(pending_links)
        self.update_translation_recovery()
        go_import = QPushButton("Continuar para importação")
        go_import.clicked.connect(lambda: self.show_page(PAGE_IMPORT))
        layout.addWidget(go_import, alignment=Qt.AlignLeft)
        layout.addStretch()
        return page

    def renpy_excluded_folders(self, project: str) -> list[str]:
        raw = self.settings.value(f"renpy/excluded_folders/{_memory_game_key(project)}", "[]")
        try:
            folders = json.loads(str(raw))
        except (ValueError, TypeError):
            return []
        return [value for value in folders if isinstance(value, str)] if isinstance(folders, list) else []

    def update_renpy_folder_filter_status(self, *_args: object) -> None:
        project = self.project_input.text().strip()
        excluded = self.renpy_excluded_folders(project) if project else []
        self.folder_filter_status.setText("Pastas ignoradas: " + (", ".join(excluded) if excluded else "nenhuma"))

    def choose_renpy_excluded_folders(self) -> None:
        project = self.project_input.text().strip()
        root = resolve_renpy_portuguese_dir(Path(project), self.language_input.text().strip()) if project else None
        if not root or not root.is_dir():
            QMessageBox.warning(self, "Pastas Ren'Py", "Selecione um projeto Ren'Py com a pasta de tradução gerada pelo launcher.")
            return
        saved = set(self.renpy_excluded_folders(project))
        dialog = QDialog(self)
        dialog.setWindowTitle("Pastas Ren'Py a ignorar")
        dialog.resize(600, 460)
        layout = QVBoxLayout(dialog)
        hint = QLabel("Marque as pastas que não deseja exportar. As subpastas também serão ignoradas. Nenhum arquivo será apagado.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        folder_list = QListWidget()
        found = set()
        for folder in sorted((path for path in root.rglob("*") if path.is_dir() and not path.is_symlink()), key=lambda path: str(path).casefold()):
            relative = folder.relative_to(root).as_posix()
            found.add(relative)
            item = QListWidgetItem(relative)
            item.setData(Qt.UserRole, relative)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if relative in saved else Qt.Unchecked)
            folder_list.addItem(item)
        for relative in sorted(saved - found):
            item = QListWidgetItem(f"{relative} (não encontrada nesta versão)")
            item.setData(Qt.UserRole, relative)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            folder_list.addItem(item)
        layout.addWidget(folder_list)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            selected = {folder_list.item(i).data(Qt.UserRole) for i in range(folder_list.count()) if folder_list.item(i).checkState() == Qt.Checked}
            self.settings.setValue(f"renpy/excluded_folders/{_memory_game_key(project)}", json.dumps(sorted(selected), ensure_ascii=False))
            self.update_renpy_folder_filter_status()

    def update_translation_provider(self, *_args: object) -> None:
        provider = self.translation_provider.currentData()
        engine = self.engine_combo.currentData()
        if provider in ENGINE_PROVIDERS.get(engine, ()):
            key = "translation/provider" if engine == "renpy" else f"translation/provider/{engine}"
            self.settings.setValue(key, provider)
        self.ollama_model.setEnabled(provider == "ollama")
        self.provider_details.setCurrentIndex({GOOGLE_JSON: 1, ARGOS_LOCAL: 2, CHROME_LOCAL: 3}.get(provider, 0))
        if hasattr(self, "restore_translation_button"):
            self.update_translation_recovery()

    def _recovery_provider(self) -> str:
        provider = self.translation_provider.currentData()
        return provider if provider in CHECKPOINT_PROVIDERS else GOOGLE_JSON

    def _translation_scope(self) -> str:
        if not self.export_project:
            return ""
        engine = self.export_engine or self.engine_combo.currentData()
        return json.dumps([str(Path(self.export_project).resolve()), self.export_language if engine == "renpy" else engine],
                          ensure_ascii=False)

    def _matches_export_project(self) -> bool:
        project = self.project_input.text().strip()
        return bool(project and self.export_project and getattr(self, "export_engine", None) == self.engine_combo.currentData()
                    and Path(project).resolve() == Path(self.export_project).resolve())

    def _has_current_export(self) -> bool:
        return bool(self.generated_path and self.generated_path.is_file() and self._matches_export_project())

    def update_translation_recovery(self) -> None:
        busy = any((self.export_thread, self.import_thread, self.translation_thread, self.lint_process))
        engine = self.engine_combo.currentData()
        raw = self.project_input.text().strip()
        version = detectar_versao_rpgm(raw) if raw and engine == "rpgm" else None
        unavailable = version in RGSS_VERSIONS and bool(vxace_validation_message(Path(raw), version))
        current = self._has_current_export() and not unavailable
        renpy_export = current and engine == "renpy"
        has_progress = current and engine in ("renpy", "rpgm", "godot") and checkpoint_path_for(self.generated_path, self._recovery_provider()).is_file()
        self.argos_reuse_google.setEnabled(not busy and bool(renpy_export and checkpoint_path_for(self.generated_path).is_file()))
        self.restore_translation_button.setEnabled(not busy and not unavailable and not current and bool(self.settings.value(f"translation/last_{engine}_export")))
        self.export_pending_button.setEnabled(not busy and has_progress)
        self.import_pending_button.setEnabled(not busy and has_progress)
        pending = self.current_pending_txt() if has_progress else None
        for button in (self.open_pending_txt_button, self.open_pending_folder_button):
            button.setVisible(bool(pending and pending.is_file()))
            button.setEnabled(not busy)
        self.translate_button.setEnabled(not busy and current and not self._rpgm_memory_only() and not self._godot_memory_only())
        self.auto_button.setEnabled(not busy and not unavailable and bool(raw))

    def restore_translation_export(self) -> None:
        if any((self.export_thread, self.import_thread, self.translation_thread, self.lint_process)) or self._has_current_export():
            return
        engine = self.engine_combo.currentData()
        source = engine_workspace_dir(engine, preview_workspace_root()) / translation_filename_for_engine(engine)
        try:
            project, language = json.loads(str(self.settings.value(f"translation/last_{engine}_export", "[]")))
            if not isinstance(project, str) or not project or not isinstance(language, str) or not language:
                raise ValueError
            if not Path(project).is_dir() or not source.is_file():
                raise ValueError
            if engine == "godot":
                godot_core.read_plan(Path(project), source.parent)
            provider = next((candidate for candidate in (self._recovery_provider(), *CHECKPOINT_PROVIDERS)
                             if candidate in ENGINE_PROVIDERS[engine] and checkpoint_path_for(source, candidate).is_file()), None)
            if provider is None:
                raise ValueError
        except (OSError, KeyError, TypeError, ValueError):
            QMessageBox.warning(self, "Exportação salva", "Não encontrei o projeto, o TXT ou o progresso salvo. Selecione o jogo e exporte novamente.")
            return
        self.project_input.setText(project)
        self.export_engine, self.export_project, self.export_language = engine, project, "" if engine == "godot" else language
        self.generated_path = source
        self.translated_input.clear()
        self.automatic_flow = False
        self.translation_provider.setCurrentIndex(self.translation_provider.findData(provider))
        self.translation_status.setText("Exportação recuperada. Retome com o serviço selecionado ou trabalhe só com as falas pendentes.")
        self.show_page(PAGE_TRANSLATE)

    def _source_for_pending(self) -> Path | None:
        if any((self.export_thread, self.import_thread, self.translation_thread, self.lint_process)):
            QMessageBox.warning(self, "Operação em andamento", "Aguarde a operação atual terminar ou cancele a tradução para gerenciar as pendências.")
            return None
        if not self._has_current_export() or not checkpoint_path_for(self.generated_path, self._recovery_provider()).is_file():
            QMessageBox.warning(self, "Pendências", "Não há progresso salvo para este serviço na exportação atual.")
            return None
        return self.generated_path

    def current_pending_txt(self) -> Path | None:
        if self.pending_txt and self._has_current_export():
            scope, provider, path = self.pending_txt
            if scope == self._translation_scope() and provider == self._recovery_provider():
                return path
        return None

    def open_pending_export(self, *, folder: bool) -> None:
        path = self.current_pending_txt()
        if path is None or not path.is_file():
            self.update_translation_recovery()
            QMessageBox.warning(self, "Pendências", "Não encontrei o TXT das pendências. Exporte as pendências novamente.")
            return
        target = path.parent if folder else path
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            QMessageBox.warning(self, "Pendências", f"Não foi possível abrir:\n{target}")

    def export_translation_pending(self) -> None:
        source = self._source_for_pending()
        if source is None:
            return
        result = export_pending_renpy(source, scope=self._translation_scope(), provider=self._recovery_provider())
        self.translation_status.setText(result.message)
        if result.success:
            self.pending_txt = (self._translation_scope(), self._recovery_provider(), Path(result.generated_files[0]))
            self.update_translation_recovery()
            QMessageBox.information(self, "Pendências exportadas", result.message + "\n\nTraduza esse arquivo e use «Carregar pendências traduzidas». Se gerar outra cópia, use somente a mais recente.")
        else:
            QMessageBox.warning(self, "Pendências", result.message)

    def import_translation_pending(self) -> None:
        source = self._source_for_pending()
        if source is None:
            return
        pending = self.current_pending_txt()
        path, _ = QFileDialog.getOpenFileName(self, "Selecione o TXT de pendências traduzidas", str(pending.parent if pending else source.parent), "Arquivos de texto (*.txt)")
        if not path:
            return
        provider = self._recovery_provider()
        destination = output_path_for(source, provider)
        if destination.exists() and QMessageBox.question(self, "TXT existente", f"Substituir {destination.name} somente se as pendências passarem na validação?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        result = import_pending_renpy(source, Path(path), scope=self._translation_scope(), provider=provider)
        summary = "\n".join([result.message, *result.warnings])
        self.translation_status.setText(summary)
        if result.success:
            self.automatic_flow = False
            self.pending_txt = None
            self.translated_input.setText(result.generated_files[0])
            self.remember_godot_review_txt(result.generated_files[0])
            QMessageBox.information(self, "TXT preparado", summary + "\n\nO arquivo já está selecionado na tela Importar.")
        else:
            QMessageBox.warning(self, "Pendências", result.message)
        self.update_translation_recovery()

    def start_local_translation(self) -> None:
        if self.export_thread is not None or self.import_thread is not None or self.translation_thread is not None or self.lint_process is not None:
            QMessageBox.warning(self, "Operação em andamento", "Aguarde a operação atual terminar.")
            return
        if not self._has_current_export():
            self.automatic_flow = False
            QMessageBox.warning(self, "Tradução local", "Exporte os textos do projeto selecionado antes de iniciar a tradução.")
            return
        if self._rpgm_memory_only() or self._godot_memory_only():
            self.show_page(PAGE_IMPORT)
            return
        provider = self.translation_provider.currentData()
        model = self.ollama_model.text().strip()
        if provider == "ollama" and not model:
            QMessageBox.warning(self, "Tradução local", "Informe o nome do modelo Ollama.")
            return
        if provider not in ENGINE_PROVIDERS.get(self.export_engine, ()):
            self.automatic_flow = False
            QMessageBox.warning(self, "Tradução", "Exporte o projeto e a engine selecionados com um serviço compatível.")
            return
        if self.export_engine == "rpgm" and not self.has_rpgm_review_plan(self.export_project):
            self.automatic_flow = False
            QMessageBox.warning(self, "Tradução", "Gere uma nova exportação RPG Maker antes de usar o Argos.")
            return
        if provider == GOOGLE_JSON:
            warning = ("As falas serão enviadas pela internet ao Google por um serviço não oficial, sem garantia de funcionamento ou ausência de limites. "
                       "Não envie conteúdo que você não queira compartilhar. Erros podem exigir revisão manual.\n\nContinuar?")
            if QMessageBox.question(self, "Google não oficial", warning, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self.automatic_flow = False
                return
        if provider in CHECKPOINT_PROVIDERS:
            destination = output_path_for(self.generated_path, provider)
            if destination.exists() and QMessageBox.question(self, "TXT existente", f"Uma tradução já existe em:\n{destination}\n\nSubstituí-la somente após a nova tradução terminar?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self.automatic_flow = False
                return
        if provider == "ollama":
            self.settings.setValue("ollama/model", model)
        if provider == ARGOS_LOCAL:
            reuse_google = self.argos_reuse_google.isEnabled() and self.argos_reuse_google.isChecked()
            allow_download = not model_ready(argos_model_path())
            if allow_download and QMessageBox.question(
                self, "Modelo Argos", "Baixar o modelo inglês → português brasileiro (aprox. 66 MB)? "
                "Somente o modelo é baixado; nenhuma fala será enviada. Depois, a tradução funciona offline.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                self.automatic_flow = False
                return
            self.active_argos_config = ArgosTranslateConfig(
                self.generated_path, argos_model_path(), self.translation_cancel,
                source_scope=self._translation_scope(), reuse_google=reuse_google, allow_download=allow_download,
            )
        self._launch_translation(provider, model)

    def _launch_translation(self, provider: str, model: str) -> None:
        self.active_translation_provider = provider
        self.import_after_translation = False
        if provider == CHROME_LOCAL and self.translated_input.text() == str(self.generated_path):
            # The original export is not the result of this translation.
            self.translated_input.clear()
        self.translation_cancel.clear()
        self.translate_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.translation_provider.setEnabled(False)
        self.google_economy_check.setEnabled(False)
        self.cancel_translate_button.setEnabled(True)
        self.translation_status.setText("Traduzindo. Aguarde...")
        self.translation_thread = QThread(self)
        if provider == GOOGLE_JSON:
            self.translation_worker = UnofficialTranslationWorker(
                self.generated_path, self.translation_cancel, self.google_economy_check.isChecked(), self._translation_scope(),
            )
        elif provider == ARGOS_LOCAL:
            self.translation_worker = ArgosTranslationWorker(self.active_argos_config)
            self.translation_worker.download.connect(self.update_argos_download, Qt.QueuedConnection)
        elif provider == CHROME_LOCAL:
            self.translation_worker = ChromeTranslationWorker(ChromeTranslateConfig(
                self.generated_path, preview_workspace_root().parent / "chrome-translator-profile",
                self.translation_cancel, source_scope=self._translation_scope(),
            ))
            self.translation_worker.setup.connect(self.update_chrome_setup, Qt.QueuedConnection)
        else:
            self.translation_worker = LocalTranslationWorker(self.generated_path, model, self.translation_cancel)
        self.translation_worker.moveToThread(self.translation_thread)
        self.translation_thread.started.connect(self.translation_worker.run)
        self.translation_worker.progress.connect(self.update_translation_progress, Qt.QueuedConnection)
        if provider == GOOGLE_JSON:
            self.translation_worker.paused.connect(self.update_translation_pause, Qt.QueuedConnection)
        self.translation_worker.finished.connect(self.local_translation_complete, Qt.QueuedConnection)
        self.translation_worker.finished.connect(self.translation_thread.quit)
        self.translation_worker.finished.connect(self.translation_worker.deleteLater)
        self.translation_thread.finished.connect(self.translation_worker_stopped)
        self.translation_thread.finished.connect(self.translation_thread.deleteLater)
        self.update_translation_recovery()
        self.translation_thread.start()

    @Slot()
    def translation_worker_stopped(self) -> None:
        self.translation_thread = None
        self.update_translation_recovery()
        if self.import_after_translation:
            self.import_after_translation = False
            QTimer.singleShot(0, self.start_import)

    def cancel_local_translation(self) -> None:
        self.translation_cancel.set()
        self.translation_status.setText("Cancelamento solicitado. Aguarde o bloco atual terminar.")

    @Slot(int, int)
    def update_translation_progress(self, done: int, total: int) -> None:
        if not self.translation_cancel.is_set():
            unit = "falas" if getattr(self, "active_translation_provider", None) in CHECKPOINT_PROVIDERS else "linhas"
            self.translation_status.setText(f"Traduzindo: {done}/{total} {unit}")

    @Slot(int)
    def update_translation_pause(self, seconds: int) -> None:
        if not self.translation_cancel.is_set():
            self.translation_status.setText(
                f"Google pausado por limite (HTTP 429). Retomada em {seconds} s, em ritmo reduzido. "
                "Cancele se preferir exportar só as falas pendentes."
            )

    @Slot(int, int)
    def update_argos_download(self, done: int, total: int) -> None:
        if not self.translation_cancel.is_set():
            self.translation_status.setText(f"Baixando o modelo Argos: {done * 100 // total}%.")

    @Slot(int)
    def update_chrome_setup(self, percent: int) -> None:
        if not self.translation_cancel.is_set():
            progress = f" ({percent}%)" if percent >= 0 else ""
            self.translation_status.setText(f"Preparando o modelo local do Chrome{progress}.")

    @Slot(object)
    def local_translation_complete(self, result: object) -> None:
        self.translate_button.setEnabled(True)
        self.export_button.setEnabled(True)
        self.translation_provider.setEnabled(True)
        self.google_economy_check.setEnabled(True)
        self.cancel_translate_button.setEnabled(False)
        self.translation_status.setText("\n".join([result.message, *result.warnings]))
        if result.success and result.generated_files:
            self.translated_input.setText(result.generated_files[0])
            self.remember_godot_review_txt(result.generated_files[0])
            if self.automatic_flow:
                provider = getattr(self, "active_translation_provider", None)
                if provider in (ARGOS_LOCAL, CHROME_LOCAL):
                    question = ("\n\nGerar a cópia jogável agora? Se escolher Não, o TXT fica disponível para revisão."
                                if self.export_engine == "godot" else
                                "\n\nContinuar para a importação? Se escolher Não, o TXT fica selecionado para revisão.")
                    answer = QMessageBox.question(
                        self, "Tradução local concluída",
                        "\n".join([result.message, *result.warnings]) + question,
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                    )
                    if answer != QMessageBox.Yes:
                        self.automatic_flow = False
                        self.update_translation_recovery()
                        return
                if self.translation_thread is None:
                    QTimer.singleShot(0, self.start_import)
                else:
                    self.import_after_translation = True
            else:
                QMessageBox.information(self, "Tradução", "\n".join([result.message, *result.warnings]) + "\n\nO TXT traduzido foi selecionado na tela Importar.")
        elif not result.success:
            if result.report and result.report.get("kind") == "checkpoint_conflict" and self.generated_path:
                source = self.generated_path
                provider = getattr(self, "active_translation_provider", GOOGLE_JSON)
                expected = checkpoint_path_for(source, provider)
                if Path(str(result.report.get("checkpoint", ""))) == expected:
                    answer = QMessageBox.question(
                        self, "Progresso de outra tradução",
                        f"{result.message}\n\nApagar somente esse progresso e começar a tradução do TXT atual? "
                        "O progresso antigo será perdido; o TXT original e traduções concluídas serão mantidos.",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                    )
                    if answer == QMessageBox.Yes:
                        try:
                            expected.unlink(missing_ok=True)
                        except OSError as exc:
                            self.automatic_flow = False
                            QMessageBox.warning(self, "Não foi possível apagar o progresso", str(exc))
                            return
                        self.translation_status.setText("Progresso antigo apagado. Reiniciando a tradução...")
                        def restart_when_ready() -> None:
                            if self.translation_thread is not None:
                                QTimer.singleShot(100, restart_when_ready)
                            elif self.generated_path == source and source.is_file():
                                self._launch_translation(provider, "")
                            else:
                                self.automatic_flow = False
                                self.translation_status.setText("O TXT selecionado mudou; inicie a tradução novamente.")
                        QTimer.singleShot(0, restart_when_ready)
                        return
                    self.automatic_flow = False
                    return
            self.automatic_flow = False
            QMessageBox.warning(self, "Tradução", result.message)
        self.update_translation_recovery()

    def split_export(self) -> None:
        if not self._has_current_export():
            QMessageBox.warning(self, "Dividir TXT", "Exporte os textos antes de dividir.")
            return
        folder = downloads_directory()
        if (folder / MANIFEST_FILENAME).exists() or any(folder.glob("parte_*.txt")):
            QMessageBox.warning(self, "Dividir TXT", "Já existem partes ou um manifesto em Downloads. Guarde ou remova esses arquivos antes de criar outra divisão.")
            return
        try:
            parts = split_text_file(self.generated_path, folder, self.parts_count.value(), engine=self.export_engine, target_path=self.generated_path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Dividir TXT", str(exc))
            return
        QMessageBox.information(self, "Divisão concluída", f"{len(parts)} partes criadas em:\n{folder}")

    def join_export(self) -> None:
        if any((self.export_thread, self.import_thread, self.translation_thread, self.lint_process)):
            QMessageBox.warning(self, "Operação em andamento", "Aguarde a operação atual terminar antes de substituir o TXT.")
            return
        if not self._has_current_export():
            QMessageBox.warning(self, "Juntar partes", "Exporte os textos antes de juntar.")
            return
        remove = not self.keep_parts_check.isChecked()
        if QMessageBox.question(self, "Juntar partes", f"Substituir o TXT em:\n{self.generated_path}\n\n" + ("As partes usadas serão removidas." if remove else "As partes serão mantidas."), QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            parts, removed = merge_parts_into_target(downloads_directory(), self.generated_path, cleanup=remove, require_manifest=True)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Juntar partes", str(exc))
            return
        self.translated_input.setText(str(self.generated_path))
        QMessageBox.information(self, "Junção concluída", f"{len(parts)} partes unidas em:\n{self.generated_path}\nPartes removidas: {removed}")

    def _build_import_page(self) -> QWidget:
        page, layout = self._page_shell("Importar tradução", "Selecione o TXT traduzido para aplicar ao projeto exportado.")
        self.import_summary = QLabel("Exporte um projeto antes de importar.")
        self.import_summary.setWordWrap(True)
        layout.addWidget(self.import_summary)
        row = QHBoxLayout()
        self.translated_input = QLineEdit()
        self.translated_input.setPlaceholderText("Selecione o TXT traduzido")
        row.addWidget(self.translated_input, 1)
        browse = QPushButton("Selecionar TXT")
        browse.clicked.connect(self.pick_translated_txt)
        row.addWidget(browse)
        layout.addLayout(row)
        self.restore_import_export_button = QPushButton("Recuperar última exportação")
        self.restore_import_export_button.clicked.connect(self.restore_import_export)
        layout.addWidget(self.restore_import_export_button, alignment=Qt.AlignLeft)
        self.translated_input.editingFinished.connect(self.try_restore_import_export)
        self.rpgm_review_button = QPushButton("Revisar TXT RPG Maker")
        self.rpgm_review_button.clicked.connect(self.open_rpgm_txt_review)
        layout.addWidget(self.rpgm_review_button, alignment=Qt.AlignLeft)
        self.godot_import_hint = QLabel("A importação gera uma cópia jogável. O pacote e o executável originais não são substituídos.")
        self.godot_import_hint.setWordWrap(True)
        layout.addWidget(self.godot_import_hint)
        self.godot_review_button = QPushButton("Revisar tradução Godot")
        self.godot_review_button.clicked.connect(lambda: self.show_page(PAGE_GODOT_REVIEW))
        layout.addWidget(self.godot_review_button, alignment=Qt.AlignLeft)
        self.rpgm_review_game_button = QPushButton("Revisar textos no jogo")
        self.rpgm_review_game_button.clicked.connect(self.open_rpgm_game_review)
        self.rpgm_review_game_button.hide()
        layout.addWidget(self.rpgm_review_game_button, alignment=Qt.AlignLeft)
        self.backup_check = QCheckBox("Criar backup dos arquivos do jogo antes de importar")
        self.backup_check.setChecked(self.settings.value("import/create_backup", True, type=bool))
        self.backup_check.toggled.connect(lambda checked: self.settings.setValue("import/create_backup", checked))
        layout.addWidget(self.backup_check)
        self.force_language_check = QCheckBox("Aplicar force_language.rpy após importar")
        self.force_language_check.setChecked(self.settings.value("import/apply_force_language", False, type=bool))
        self.force_language_check.toggled.connect(lambda checked: self.settings.setValue("import/apply_force_language", checked))
        layout.addWidget(self.force_language_check)
        self.renpy_language_menu_button = QPushButton("Adicionar idioma aos menus do jogo")
        self.renpy_language_menu_button.setToolTip("Procura seletores Ren'Py compatíveis e mostra o que será alterado antes de gravar.")
        self.renpy_language_menu_button.clicked.connect(self.patch_renpy_language_menus)
        layout.addWidget(self.renpy_language_menu_button, alignment=Qt.AlignLeft)
        self.rpgm_overlay_check = QCheckBox("Instalar overlay de diálogo RPG Maker")
        self.rpgm_overlay_check.setToolTip("Opcional: adiciona um plugin ao jogo. A tradução funciona sem ele.")
        layout.addWidget(self.rpgm_overlay_check)
        self.rgss_remove_overlay = QPushButton("Remover overlay Ruby")
        self.rgss_remove_overlay.clicked.connect(self.remove_rgss_overlay)
        layout.addWidget(self.rgss_remove_overlay, alignment=Qt.AlignLeft)
        self.import_button = QPushButton("Validar e importar")
        self.import_button.setObjectName("primary")
        self.import_button.clicked.connect(self.start_import)
        layout.addWidget(self.import_button, alignment=Qt.AlignLeft)
        self.import_status = QLabel("")
        self.import_status.setTextFormat(Qt.PlainText)
        self.import_status.setWordWrap(True)
        self.import_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.import_status)
        self.import_result_sections: list[tuple[str, str]] = []
        self.import_result_button = QPushButton("Ver resultado da importação")
        self.import_result_button.setEnabled(False)
        self.import_result_button.clicked.connect(self.show_import_result)
        layout.addWidget(self.import_result_button, alignment=Qt.AlignLeft)
        self.import_log_path = None
        self.open_import_log_button = QPushButton("Abrir log da importação")
        self.open_import_log_button.setEnabled(False)
        self.open_import_log_button.clicked.connect(self.open_import_log)
        layout.addWidget(self.open_import_log_button, alignment=Qt.AlignLeft)
        self.rpgm_import_report_button = QPushButton("Ver relatório da importação")
        self.rpgm_import_report_button.clicked.connect(lambda: self.show_rpgm_report(importing=True))
        layout.addWidget(self.rpgm_import_report_button, alignment=Qt.AlignLeft)
        self.godot_import_report_button = QPushButton("Ver relatório da cópia Godot")
        self.godot_import_report_button.clicked.connect(lambda: self.show_godot_report(importing=True))
        layout.addWidget(self.godot_import_report_button, alignment=Qt.AlignLeft)
        tools_row = QHBoxLayout()
        self.backup_manager_button = QPushButton("Backups Ren'Py")
        self.backup_manager_button.clicked.connect(self.open_renpy_backups)
        self.rpgm_backup_button = QPushButton("Backups RPG Maker")
        self.rpgm_backup_button.clicked.connect(self.open_rpgm_backups)
        tools_row.addWidget(self.rpgm_backup_button)
        self.history_button = QPushButton("Histórico Ren'Py")
        self.history_button.clicked.connect(self.open_renpy_history)
        self.lint_button = QPushButton("Verificar scripts (Lint)")
        self.lint_button.clicked.connect(self.run_renpy_lint)
        self.cancel_lint_button = QPushButton("Cancelar verificação")
        self.cancel_lint_button.setEnabled(False)
        self.cancel_lint_button.clicked.connect(self.cancel_renpy_lint)
        for button in (self.backup_manager_button, self.history_button, self.lint_button, self.cancel_lint_button):
            button.setVisible(self.engine_combo.currentData() == "renpy")
            self.engine_combo.currentIndexChanged.connect(lambda _index, b=button: b.setVisible(self.engine_combo.currentData() == "renpy"))
            tools_row.addWidget(button)
        tools_row.addStretch()
        layout.addLayout(tools_row)
        self.open_imported_game_button = QPushButton("Abrir jogo")
        self.open_imported_game_button.setEnabled(False)
        self.open_imported_game_button.clicked.connect(self.open_imported_game)
        layout.addWidget(self.open_imported_game_button, alignment=Qt.AlignLeft)
        layout.addStretch()
        return page

    def open_import_log(self) -> None:
        if self.import_log_path and Path(self.import_log_path).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.import_log_path)))

    def show_import_result(self) -> None:
        if not self.import_result_sections or self.last_import_scope != self._translation_scope() or not self._has_current_export():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Importação concluída")
        available = dialog.screen().availableGeometry()
        dialog.resize(min(760, available.width() * 9 // 10), min(520, available.height() * 9 // 10))
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        tabs.setObjectName("importResultTabs")
        tabs.setUsesScrollButtons(True)
        for title, contents in self.import_result_sections:
            view = QPlainTextEdit()
            view.setReadOnly(True)
            view.setPlainText(contents)
            tabs.addTab(view, title)
        layout.addWidget(tabs, 1)
        buttons = QDialogButtonBox()
        if self.open_import_log_button.isEnabled():
            buttons.addButton("Abrir log", QDialogButtonBox.ActionRole).clicked.connect(self.open_import_log)
        close = buttons.addButton("Fechar", QDialogButtonBox.AcceptRole)
        close.setObjectName("primary")
        close.setDefault(True)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    def show_rpgm_report(self, *, importing: bool) -> None:
        project = self.current_rpgm_project()
        if project is None:
            return
        path = self.rpgm_review_workspace() / (RPGM_IMPORT_REPORT if importing else RPGM_EXPORT_REPORT)
        title = "Relatório da importação RPG Maker" if importing else "Cobertura da exportação RPG Maker"
        try:
            report = json.loads(path.read_bytes())
            if report.get("project") != str(project):
                raise ValueError("O último relatório pertence a outro jogo.")
        except (OSError, ValueError, AttributeError) as exc:
            QMessageBox.warning(self, title, f"Nenhum relatório disponível para este projeto.\n{exc}")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(970, 530)
        layout = QVBoxLayout(dialog)
        if importing:
            keys = ("applied", "changed", "reused", "status")
            headers = ("Conferidos", "Alterados", "Da memória", "Resultado")
            summary = (f"Conferidos: {report['applied']} · Alterados: {report['changed']} · Da memória: {report['reused']}. "
                       "Textos idênticos ao original contam como conferidos, não como alterados.")
            notes = report["warnings"]
        else:
            keys = ("total", "new", "reused", "status")
            headers = ("Reconhecidos", "No TXT", "Da memória", "Cobertura")
            summary = f"Reconhecidos: {report['total']} · No TXT: {report['new']} · Da memória: {report['reused']}."
            plugins = report["plugins"]
            notes = [f"Plugins: {plugins['status']}."]
            if report.get("schema_texts"):
                notes.append(f"Textos reconhecidos pelas declarações dos plugins: {report['schema_texts']}.")
            if report.get("unrecognized_plugin_commands"):
                notes.append(f"Comandos de plugin sem campos de texto reconhecidos: {report['unrecognized_plugin_commands']}. "
                             "Nem todo comando contém texto visível.")
            for field, label in (("included", "Incluídos"), ("eligible_not_selected", "Compatíveis não selecionados"),
                                 ("skipped", "Ativos sem campos reconhecidos")):
                if plugins.get(field):
                    notes.append(f"{label}: {', '.join(plugins[field])}.")
            notes.append("Scripts, imagens e textos não reconhecidos não entram na contagem.")
        label = QLabel(summary)
        label.setWordWrap(True)
        layout.addWidget(label)
        table = QTableWidget(len(report["files"]), len(headers) + 1)
        table.setHorizontalHeaderLabels(("Arquivo", *headers))
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(len(headers), QHeaderView.Stretch)
        for row, item in enumerate(report["files"]):
            warnings = "\n".join(item.get("warnings", []))
            for column, value in enumerate((item["path"], *(item[key] for key in keys))):
                cell = QTableWidgetItem()
                cell.setData(Qt.DisplayRole, value)
                if warnings:
                    cell.setToolTip(warnings)
                table.setItem(row, column, cell)
            if warnings:
                table.item(row, len(headers)).setText(f"{item['status']} · aviso")
        table.setSortingEnabled(True)
        layout.addWidget(table, 1)
        if importing:
            detail = QLabel("Selecione um arquivo para ver os avisos dele.")
            detail.setTextFormat(Qt.PlainText)
            detail.setWordWrap(True)
            table.currentItemChanged.connect(lambda cell, _: detail.setText(
                cell.toolTip() or "Nenhum aviso neste arquivo." if cell else "Selecione um arquivo para ver os avisos dele."))
            layout.addWidget(detail)
        if notes:
            notes_list = QListWidget()
            notes_list.setWordWrap(True)
            notes_list.setMaximumHeight(120)
            notes_list.addItems(notes)
            layout.addWidget(notes_list)
        open_file = QPushButton("Abrir relatório JSON")
        open_file.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))
        layout.addWidget(open_file, alignment=Qt.AlignLeft)
        dialog.exec()
        dialog.deleteLater()

    def open_renpy_history(self) -> None:
        project = self.renpy_project()
        if not project:
            return
        try:
            entries = list_history(engine_workspace_dir("renpy", preview_workspace_root()), project)
        except OSError as exc:
            QMessageBox.warning(self, "Histórico", str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Histórico Ren'Py")
        dialog.resize(850, 480)
        layout = QVBoxLayout(dialog)
        hint = QLabel("Histórico registrado após esta atualização. Confira o caminho: jogos com nomes semelhantes podem compartilhar a lista.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        table = QTableWidget(len(entries), 4)
        table.setHorizontalHeaderLabels(["Data UTC", "Operação", "Projeto", "Resumo"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for row, entry in enumerate(entries):
            report = entry.get("report", {})
            files = report.get("files", [])
            applied = sum(item.get("applied", 0) for item in files if isinstance(item, dict)) if isinstance(files, list) else 0
            reused = report.get("reused", sum(item.get("reused") or 0 for item in files if isinstance(item, dict)) if isinstance(files, list) else 0)
            summary = f"Falas: {report.get('total', applied)} | Reaproveitadas: {reused} | Backup: {report.get('backup') or '-'}"
            for column, value in enumerate((entry.get("time", ""), entry.get("operation", ""), entry.get("project", ""), summary)):
                table.setItem(row, column, QTableWidgetItem(str(value)))
        layout.addWidget(table)
        def show_details(row: int, _column: int) -> None:
            QMessageBox.information(dialog, "Detalhes do histórico", json.dumps(entries[row], ensure_ascii=False, indent=2))
        table.cellDoubleClicked.connect(show_details)
        dialog.exec()

    def open_renpy_backups(self) -> None:
        if self.import_thread is not None or self.export_thread is not None or self.translation_thread is not None or self.lint_process is not None:
            QMessageBox.warning(self, "Operação em andamento", "Aguarde a operação atual terminar antes de restaurar um backup.")
            return
        project = self.renpy_project()
        if not project:
            return
        workspace = engine_workspace_dir("renpy", preview_workspace_root())
        backups = list_backups(workspace, project)
        if not backups:
            QMessageBox.information(self, "Backups Ren'Py", "Nenhum backup identificado para este caminho. Backups antigos sem identificação não são restaurados automaticamente.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Restaurar backup Ren'Py")
        dialog.resize(700, 400)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Selecione um backup. Antes de restaurar, uma cópia do estado atual será criada."))
        listing = QListWidget()
        for backup in backups:
            item = QListWidgetItem(f"{backup['path'].name} | {backup['files']} arquivo(s)")
            item.setData(Qt.UserRole, str(backup["path"]))
            listing.addItem(item)
        layout.addWidget(listing)
        button = QPushButton("Conferir e restaurar")
        layout.addWidget(button)
        def restore_selected() -> None:
            item = listing.currentItem()
            if item is None:
                return
            backup = Path(item.data(Qt.UserRole))
            try:
                manifest = json.loads((backup / ".interface_backup.json").read_text(encoding="utf-8"))
                files = "\n".join(str(entry["path"]) for entry in manifest["files"])
                if QMessageBox.question(dialog, "Confirmar restauração", f"Projeto: {project}\n\nArquivos a substituir:\n{files}\n\nA memória de tradução não será revertida. Continuar?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                safety = restore_backup(workspace, project, backup)
                try:
                    record_history(workspace, project, "restauração", {"backup": str(backup), "safety_backup": str(safety), "files": manifest["files"]})
                except OSError:
                    pass
                QMessageBox.information(dialog, "Backup restaurado", f"Arquivos restaurados. Cópia anterior: {safety}")
                dialog.accept()
            except (OSError, ValueError, KeyError, TypeError) as exc:
                QMessageBox.critical(dialog, "Falha na restauração", str(exc))
        button.clicked.connect(restore_selected)
        dialog.exec()

    def current_rpgm_project(self) -> Path | None:
        raw = self.project_input.text().strip()
        if self.engine_combo.currentData() == "rpgm" and raw and Path(raw).is_dir():
            version = detectar_versao_rpgm(raw)
            if version in RGSS_VERSIONS and (unsupported := vxace_validation_message(Path(raw), version)):
                QMessageBox.warning(self, "RPG Maker", unsupported)
                return None
            return Path(raw).resolve()
        QMessageBox.warning(self, "RPG Maker", "Selecione uma pasta de projeto RPG Maker na tela Projeto.")
        return None

    def remove_rgss_overlay(self) -> None:
        if self.review_operations_busy() or self.rpgm_review_page.thread is not None:
            return
        project = self.current_rpgm_project()
        if project is None or detectar_versao_rpgm(project) not in RGSS_VERSIONS or not self.rpgm_review_page.confirm_leave():
            return
        if QMessageBox.question(self, "Remover overlay Ruby", "Feche o jogo e o editor antes de continuar. Remover somente o overlay do app?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            backup = set_rgss_overlay(project, self.rpgm_review_workspace(), enable=False)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Remover overlay Ruby", str(exc))
            return
        self.rpgm_review_page.load(None, force=True)
        QMessageBox.information(self, "Overlay Ruby", f"Overlay removido. Backup: {backup}" if backup else "Nenhum overlay do app estava instalado.")

    def open_rpgm_backups(self) -> None:
        if self.review_operations_busy():
            QMessageBox.warning(self, "Backups RPG Maker", "Aguarde a operação atual terminar.")
            return
        project = self.current_rpgm_project()
        if project is None or not self.rpgm_review_page.confirm_leave():
            return
        workspace = self.rpgm_review_workspace()
        backups = rpgm_backups.list_backups(workspace, project)
        if not backups:
            QMessageBox.information(self, "Backups RPG Maker",
                                    "Nenhum backup identificado para este projeto. Backups antigos não são restaurados automaticamente.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Backups RPG Maker")
        dialog.resize(660, 420)
        layout = QVBoxLayout(dialog)
        project_label = QLabel(str(project))
        project_label.setTextFormat(Qt.PlainText)
        project_label.setWordWrap(True)
        layout.addWidget(project_label)
        snapshots = QComboBox()
        for backup in backups:
            snapshots.addItem(f"{backup.path.name} · {backup.operation} · {len(backup.files)} arquivo(s)")
        layout.addWidget(snapshots)
        layout.addWidget(QLabel("Marque os arquivos a restaurar. Saves e memória não serão alterados."))
        files = QListWidget()
        layout.addWidget(files)
        restore = QPushButton("Restaurar arquivos marcados")
        layout.addWidget(restore, alignment=Qt.AlignLeft)

        def refresh(index):
            files.clear()
            for name in backups[index].files:
                item = QListWidgetItem(name)
                item.setCheckState(Qt.Checked)
                files.addItem(item)

        def restore_selected():
            names = [files.item(i).text() for i in range(files.count()) if files.item(i).checkState() == Qt.Checked]
            if not names:
                QMessageBox.warning(dialog, "Backups RPG Maker", "Marque ao menos um arquivo.")
                return
            if QMessageBox.question(dialog, "Confirmar restauração",
                                    f"Feche o jogo antes de continuar. Serão substituídos {len(names)} arquivo(s). "
                                    "Uma cópia do estado atual será criada.",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                safety = rpgm_backups.restore_backup(workspace, project, backups[snapshots.currentIndex()].path, names)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                QMessageBox.critical(dialog, "Falha na restauração", str(exc))
                return
            self.rpgm_review_page.load(None, force=True)
            self.refresh_export_context()
            QMessageBox.information(dialog, "Backup restaurado",
                                    f"{len(names)} arquivo(s) restaurado(s). Cópia do estado anterior:\n{safety}")
            dialog.accept()

        snapshots.currentIndexChanged.connect(refresh)
        restore.clicked.connect(restore_selected)
        refresh(0)
        dialog.exec()
        dialog.deleteLater()

    def run_renpy_lint(self, *, diagnostics: QDialog | None = None, project: Path | None = None) -> None:
        project = project or self.renpy_project()
        if not project:
            return
        if self.lint_process is not None or self.import_thread is not None or self.export_thread is not None or self.translation_thread is not None:
            QMessageBox.warning(self, "Operação em andamento", "Aguarde a operação atual terminar antes da verificação.")
            return
        project = project.resolve()
        version = detectar_versao_renpy(project)
        if not version:
            QMessageBox.warning(
                self, "Lint Ren'Py", "A versão Ren'Py ainda não foi detectada. Em Projeto, use «Abrir jogo para preparação» e tente novamente."
            )
            return
        launcher = selecionar_launcher_compativel(version, listar_launchers(self.launchers_path.text().strip()))
        if not launcher:
            answer = QMessageBox.question(
                self, "Lint Ren'Py", f"Não encontrei um SDK da série {'.'.join(version.split('.')[:2])}. "
                "O Lint precisa de um SDK compatível. Abrir Configurações para selecionar a pasta dos SDKs?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer == QMessageBox.Yes and self.show_page(PAGE_SETTINGS) and diagnostics is not None:
                diagnostics.accept()
            return
        if QMessageBox.question(self, "Lint Ren'Py", "O Lint verifica os scripts já instalados no jogo, não o TXT. "
                                "Ele não corrige os arquivos sozinho e executa a inicialização do jogo; use apenas em jogos confiáveis. "
                                "Feche o jogo antes de continuar.\n\nExecutar o Lint?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        from datetime import datetime

        try:
            folder = lint_reports_folder(self.review_workspace(), project)
            folder.mkdir(parents=True, exist_ok=True)
            report = folder / f"renpy_lint_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.txt"
            program, args = lint_invocation(launcher, project, report)
        except OSError as exc:
            QMessageBox.warning(self, "Lint Ren'Py", str(exc))
            return
        process = QProcess(self)
        self.lint_process = process
        self.lint_cancelled = False
        self.lint_button.setEnabled(False)
        self.cancel_lint_button.setEnabled(True)
        message = f"Executando Lint com o SDK {launcher.version}…"
        self.import_status.setText(message)
        self.lint_changed.emit(project, message, None)

        def complete(message, path=None):
            self.import_status.setText(message)
            self.lint_button.setEnabled(True)
            self.cancel_lint_button.setEnabled(False)
            self.lint_process = None
            process.deleteLater()
            self.lint_changed.emit(project, message, path)
            if diagnostics is None:
                if path and not self.lint_cancelled:
                    self.show_lint_report(project, path, message)
                else:
                    QMessageBox.information(self, "Lint Ren'Py", message)

        def finished(code: int, status: object) -> None:
            output = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace") + bytes(process.readAllStandardError()).decode("utf-8", errors="replace")
            try:
                if self.lint_cancelled:
                    report.unlink(missing_ok=True)
                    complete("Lint cancelado.")
                    return
                if not report.exists():
                    if not output.strip():
                        complete(f"O SDK encerrou sem gerar relatório (código {code}). Confira o log ou o traceback do jogo.")
                        return
                    report.write_text(output, encoding="utf-8")
                message = ("Lint concluído. Leia o relatório para conferir avisos e erros."
                           if code == 0 and status != QProcess.CrashExit else f"O SDK encerrou com falha (código {code}). Confira o relatório.")
                complete(message, report)
            except OSError as exc:
                complete(f"Não foi possível ler ou salvar o relatório do Lint: {exc}")

        process.finished.connect(finished)

        def failed(error: object) -> None:
            if error == QProcess.FailedToStart:
                complete(f"Erro ao iniciar SDK: {process.errorString()}")

        process.errorOccurred.connect(failed)
        process.setWorkingDirectory(str(launcher.exe_path.parent))
        process.start(str(program), args)

    def cancel_renpy_lint(self) -> None:
        if self.lint_process is not None:
            self.lint_cancelled = True
            self.import_status.setText("Cancelando verificação do SDK...")
            self.lint_process.kill()

    def show_lint_report(self, project: Path, path: Path, message: str) -> None:
        self.open_renpy_diagnostics(project=project, initial_file=path, initial_message=message)

    def open_renpy_diagnostics(
        self, *, project: Path | None = None, initial_file: Path | None = None, initial_message: str = "",
    ) -> None:
        project = project or self.renpy_project()
        if project is None:
            return
        project = project.resolve()
        reports = lint_reports_folder(self.review_workspace(), project)
        dialog = QDialog(self)
        dialog.setWindowTitle("Diagnóstico Ren'Py")
        dialog.resize(790, 580)
        layout = QVBoxLayout(dialog)
        title = QLabel(f"Diagnóstico · {project.name}")
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        hint = QLabel("O Lint verifica os scripts e gera um relatório com problemas e linhas quando disponíveis. "
                      "Se o jogo não abre, consulte os erros de script ou o traceback. O console (Shift+O) funciona dentro do jogo aberto.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        actions = QHBoxLayout()
        lint = QPushButton("Executar Lint")
        cancel = QPushButton("Cancelar Lint")
        last = QPushButton("Último Lint")
        for button in (lint, cancel, last):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        logs = QHBoxLayout()
        log_button = QPushButton("Log do jogo")
        traceback_button = QPushButton("Traceback do jogo")
        errors_button = QPushButton("Erros de script")
        logs.addWidget(log_button)
        logs.addWidget(traceback_button)
        logs.addWidget(errors_button)
        logs.addStretch()
        layout.addLayout(logs)
        status = QLabel(initial_message)
        status.setTextFormat(Qt.PlainText)
        status.setWordWrap(True)
        layout.addWidget(status)
        file_label = QLabel("Nenhum relatório selecionado.")
        file_label.setWordWrap(True)
        file_label.setTextFormat(Qt.PlainText)
        file_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        file_label.setObjectName("muted")
        layout.addWidget(file_label)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlaceholderText("Selecione um relatório para ler aqui.")
        layout.addWidget(text, 1)
        selected = None

        footer = QHBoxLayout()
        external = QPushButton("Abrir no editor")
        copy = QPushButton("Copiar relatório")
        external.setEnabled(False)
        copy.setEnabled(False)
        footer.addWidget(external)
        footer.addWidget(copy)
        footer.addStretch()
        close = QPushButton("Fechar")
        close.clicked.connect(dialog.accept)
        footer.addWidget(close)
        layout.addLayout(footer)

        def show_file(path: Path) -> None:
            nonlocal selected
            try:
                resolved = path.resolve(strict=True)
                if not resolved.is_file() or not resolved.is_relative_to(path.parent.resolve()):
                    raise ValueError("O relatório não está na pasta esperada.")
                limit = 512 * 1024
                with resolved.open("rb") as stream:
                    content = stream.read(limit + 1)
                truncated = len(content) > limit
                text.setPlainText(content[:limit].decode("utf-8-sig", errors="replace"))
                file_label.setText(str(resolved) + (" (prévia de 512 KiB; abra no editor para ler tudo)" if truncated else ""))
                selected = resolved
                external.setEnabled(True)
                copy.setEnabled(bool(content) and not truncated)
            except (OSError, ValueError) as exc:
                selected = None
                text.clear()
                file_label.setText("Não foi possível abrir o relatório: " + str(exc))
                external.setEnabled(False)
                copy.setEnabled(False)

        def latest_report() -> Path | None:
            return next((path for path in sorted(reports.glob("renpy_lint_*.txt"), reverse=True)
                         if path.is_file() and not path.is_symlink()), None)

        def show_latest():
            path = latest_report()
            if path:
                show_file(path)

        def open_selected():
            if selected is not None and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(selected))):
                QMessageBox.warning(dialog, "Diagnóstico Ren'Py", "Não foi possível abrir o relatório no editor externo.")

        def refresh_buttons():
            lint.setEnabled(self.lint_process is None)
            cancel.setEnabled(self.lint_process is not None)
            last.setEnabled(latest_report() is not None)
            log_button.setEnabled((project / "log.txt").is_file())
            traceback_button.setEnabled((project / "traceback.txt").is_file())
            errors_button.setEnabled((project / "errors.txt").is_file())

        def lint_update(checked_project, message, report):
            refresh_buttons()
            if checked_project == project:
                status.setText(message)
                if report is not None:
                    show_file(report)

        def start_lint():
            self.run_renpy_lint(diagnostics=dialog, project=project)

        lint.clicked.connect(start_lint)
        cancel.clicked.connect(self.cancel_renpy_lint)
        last.clicked.connect(show_latest)
        log_button.clicked.connect(lambda: show_file(project / "log.txt"))
        traceback_button.clicked.connect(lambda: show_file(project / "traceback.txt"))
        errors_button.clicked.connect(lambda: show_file(project / "errors.txt"))
        external.clicked.connect(open_selected)
        copy.clicked.connect(lambda: QApplication.clipboard().setText(text.toPlainText()))

        console_row = QHBoxLayout()
        console = QPushButton()
        open_game = QPushButton("Abrir jogo")
        console_row.addWidget(console)
        console_row.addWidget(open_game)
        console_row.addStretch()
        layout.insertLayout(4, console_row)
        console_hint = QLabel()
        console_hint.setWordWrap(True)
        console_hint.setObjectName("muted")
        layout.insertWidget(5, console_hint)

        def refresh_console():
            try:
                state = console_state(project)
                review_on = review_helper_state(project) == "on"
            except (OSError, ValueError):
                state, review_on = "external", False
            console.setEnabled(state == "on" or (state == "off" and not review_on))
            console.setText("Desativar console" if state == "on" else "Ativar console (Shift+O)")
            if review_on:
                message = "O modo de revisão já permite usar Shift+O. Desativar o auxiliar de console não desliga o modo de revisão."
            elif state == "on":
                message = "Auxiliar ativo. Reabra o jogo e pressione Shift+O (letra O). Para sair do console, use Esc."
            elif state == "external":
                message = "Auxiliar indisponível: confira se a pasta selecionada é a raiz do jogo ou se já existe um arquivo não gerenciado."
            else:
                message = "Se Shift+O já funcionar no jogo, não precisa ativar nada aqui. O auxiliar libera só o console."
            console_hint.setText(message)

        def toggle_console():
            if self.review_operations_busy():
                QMessageBox.warning(dialog, "Console Ren'Py", "Aguarde a operação em andamento.")
                return
            try:
                enabled = console_state(project) == "off"
                action = "Ativar somente o console, sem ativar o modo desenvolvedor?" if enabled else "Remover o auxiliar de console do app?"
                if QMessageBox.question(dialog, "Console Ren'Py", "Feche o jogo antes de continuar.\n\n" + action,
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                    set_console(project, enabled)
                    status.setText("Alteração salva. Reabra o jogo para aplicar.")
            except (OSError, ValueError) as exc:
                QMessageBox.warning(dialog, "Console Ren'Py", str(exc))
            finally:
                refresh_console()

        def launch():
            if self.review_operations_busy():
                QMessageBox.warning(dialog, "Abrir jogo", "Aguarde a operação em andamento.")
                return
            self.launch_game(project, dialog)

        console.clicked.connect(toggle_console)
        open_game.clicked.connect(launch)
        self.lint_changed.connect(lint_update)
        refresh_buttons()
        refresh_console()
        if initial_file:
            show_file(initial_file)
        try:
            dialog.exec()
        finally:
            self.lint_changed.disconnect(lint_update)
            dialog.deleteLater()

    def _build_review_page(self) -> QWidget:
        self.review_page = ReviewPage(self)
        return self.review_page

    def _build_rpgm_review_page(self) -> QWidget:
        self.rpgm_review_page = ReviewPage(self, rpgm=True)
        return self.rpgm_review_page

    def rpgm_review_workspace(self) -> Path:
        return engine_workspace_dir("rpgm", preview_workspace_root())

    def has_rpgm_review_plan(self, project: str | None) -> bool:
        legacy = project and detectar_versao_rpgm(project) in RGSS_VERSIONS
        return (self.rpgm_review_workspace() / (RPGM_RGSS_EXPORT if legacy else RPGM_SAFE_EXPORT)).is_file()

    def link_rpgm_original(self) -> None:
        page = self.rpgm_review_page
        if self.review_operations_busy() or page.thread is not None:
            QMessageBox.warning(self, "Vincular original", "Aguarde a operação atual terminar.")
            return
        project = self.current_rpgm_project()
        if project is None or not page.confirm_leave():
            return
        folder = QFileDialog.getExistingDirectory(self, "Selecione uma cópia sem tradução da mesma versão", str(project.parent))
        if not folder:
            return
        if QMessageBox.question(self, "Vincular original",
                                "Confirme que a pasta é de uma cópia ou backup sem tradução da mesma versão. "
                                "Arquivos compatíveis passam a usar essa referência. O jogo e a memória não serão alterados.",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                result = rpgm_editor.link_original(project, self.rpgm_review_workspace(), Path(folder))
            finally:
                QApplication.restoreOverrideCursor()
        except (OSError, ValueError, RecursionError) as exc:
            QMessageBox.warning(self, "Vincular original", str(exc))
            return
        message = f"{result.texts} texto(s) vinculado(s) em {len(result.files)} arquivo(s)."
        if result.skipped:
            skipped = ", ".join(result.skipped[:10])
            more = f" e mais {len(result.skipped) - 10}" if len(result.skipped) > 10 else ""
            message += f"\n\nSem correspondência segura: {skipped}{more}."
        if result.files:
            self.load_rpgm_review_page()
            QMessageBox.information(self, "Original vinculado", message)
        else:
            QMessageBox.warning(self, "Vincular original", message)

    def show_import_after_rpgm_review(self) -> None:
        self.show_page(PAGE_IMPORT)

    def open_rpgm_txt_review(self) -> None:
        self.open_rpgm_review_mode(True)

    def open_rpgm_game_review(self) -> None:
        self.open_rpgm_review_mode(False)

    def open_rpgm_review_mode(self, txt: bool) -> None:
        if self.show_page(PAGE_RPGM_REVIEW, load_review=False):
            page = self.rpgm_review_page
            previous = page.mode.blockSignals(True)
            page.mode.setCurrentIndex(int(txt))
            page.mode.blockSignals(previous)
            self.load_rpgm_review_page(txt)

    def review_workspace(self) -> Path:
        return engine_workspace_dir("renpy", preview_workspace_root())

    def godot_workspace(self) -> Path:
        return engine_workspace_dir("godot", preview_workspace_root())

    def godot_report_path(self, importing: bool) -> Path | None:
        raw = self.project_input.text().strip()
        if not raw:
            return None
        project, workspace = Path(raw).resolve(), self.godot_workspace()
        try:
            if importing:
                copy = godot_core.latest_copy(project, workspace)
                path = copy / godot_core.IMPORT_REPORT if copy else None
            else:
                godot_core.read_plan(project, workspace)
                path = workspace / godot_core.EXPORT_REPORT
            return path if path and path.is_file() else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def show_godot_report(self, *, importing: bool) -> None:
        path = self.godot_report_path(importing)
        if not path:
            return
        try:
            report = json.loads(path.read_bytes())
            if importing:
                labels = (("Conferidos", "applied"), ("Alterados", "changed"), ("Da memória", "reused"))
            else:
                labels = (("Reconhecidos", "total"), ("No TXT", "new"), ("Da memória", "reused"))
            summary = " · ".join(f"{label}: {report[key]}" for label, key in labels)
            rows = [tuple(str(item[key]) for _, key in labels) + (item["path"],) for item in report["files"]]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Relatório Godot", str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Relatório da cópia Godot" if importing else "Cobertura Godot")
        dialog.resize(760, 520)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(summary))
        table = QTableWidget(len(rows), len(labels) + 1)
        table.setHorizontalHeaderLabels([label for label, _ in labels] + ["Recurso"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(value))
        layout.addWidget(table, 1)
        notes = list(report.get("warnings", []))
        if not importing:
            count = sum(item.get("structural", 0) for item in report["files"])
            notes.append(f"Detectados por estrutura: {count}. Não é uma estimativa de todos os textos do jogo.")
            assets = ", ".join(f"{amount} {ext}" for ext, amount in report.get("unsupported_assets", {}).items() if amount)
            if assets:
                notes.append("Recursos fora do extrator (não necessariamente contêm texto): " + assets)
            if untouched := report.get("untouched_scripts"):
                notes.append("Scripts sem entradas selecionadas: " + ", ".join(untouched))
        if notes:
            view = QPlainTextEdit("\n\n".join(notes))
            view.setReadOnly(True)
            view.setMaximumHeight(115)
            layout.addWidget(view)
        button = QPushButton("Abrir relatório JSON")
        button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))
        layout.addWidget(button, alignment=Qt.AlignLeft)
        dialog.exec()
        dialog.deleteLater()

    def _recover_godot_export(self, *, activate=True) -> bool:
        raw = self.project_input.text().strip()
        workspace = self.godot_workspace()
        source = workspace / godot_core.TRANSLATIONS_FILENAME
        if not raw or not source.is_file() or self.review_operations_busy():
            return False
        project = Path(raw).resolve()
        try:
            plan = godot_core.read_plan(project, workspace)
        except (OSError, ValueError, KeyError, TypeError):
            return False
        if activate and not self._has_current_export():
            self.export_engine, self.export_project, self.export_language = "godot", str(project), ""
            self.generated_path = source
            self.refresh_export_context()
        if activate and not self.translated_input.text().strip():
            if draft := self.godot_review_draft():
                self.translated_input.setText(str(draft))
            elif godot_core.memory_only(plan):
                self.translated_input.setText(str(source))
        return True

    def _build_godot_review_page(self) -> QWidget:
        self.godot_review = ReviewPage(self, godot=True)
        return self.godot_review

    def remember_godot_review_txt(self, path) -> None:
        if self.engine_combo.currentData() != "godot" or not self._has_current_export():
            return
        plan = self.godot_workspace() / godot_core.PLAN_FILENAME
        try:
            fingerprint = hashlib.sha256(plan.read_bytes()).hexdigest()
            self.settings.setValue("godot/review draft", json.dumps([fingerprint, str(Path(path).resolve())]))
        except OSError:
            pass

    def godot_review_draft(self) -> Path | None:
        if not self._has_current_export() or self.export_engine != "godot":
            return None
        try:
            fingerprint, raw = json.loads(self.settings.value("godot/review draft", "[]"))
            plan = self.godot_workspace() / godot_core.PLAN_FILENAME
            path = Path(raw)
            if fingerprint == hashlib.sha256(plan.read_bytes()).hexdigest() and path.is_file():
                return path
        except (OSError, TypeError, ValueError):
            pass
        return None

    def load_godot_review(self) -> None:
        raw = self.project_input.text().strip()
        archived = bool(self.godot_review.mode.currentIndex())
        self.godot_review.load(None, force=True)
        self.godot_review.status.setText("Selecione um projeto Godot para começar.")
        if not raw:
            return
        project = Path(raw).resolve()
        selected = self.translated_input.text().strip()
        current = self._recover_godot_export()
        workspace = self.godot_workspace()
        try:
            if archived:
                copy = godot_core.latest_copy(project, workspace)
                if not copy:
                    self.godot_review.status.setText("Ainda não há uma cópia jogável. Use «Antes de gerar a cópia» para revisar o TXT.")
                    return
                doc = godot_editor.load_txt(project, copy, copy / godot_core.REVIEW_FILENAME, archived=True)
            elif current:
                draft = Path(selected) if selected and Path(selected).is_file() else self.godot_review_draft()
                doc = godot_editor.load_txt(project, workspace, draft or self.generated_path)
                if draft and not selected:
                    self.translated_input.setText(str(draft))
            else:
                self.godot_review.status.setText("Exporte os textos para começar a revisão ou abra a última cópia jogável.")
                return
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.godot_review.status.setText(str(exc))
            return
        self.godot_review.show_document(doc)

    def confirm_godot_review(self, project: str, translated: str) -> bool:
        try:
            doc = godot_editor.load_txt(Path(project), self.godot_workspace(), Path(translated))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Revisão Godot", str(exc))
            return False
        issues = doc.warnings()
        if not issues:
            return True
        choice = choose_issue(self, doc, issues, set())
        if choice not in (None, True) and self.show_page(PAGE_GODOT_REVIEW, load_review=False):
            self.godot_review.show_document(doc, issues, focus=choice, blocking_only=True)
        return False

    def review_operations_busy(self) -> bool:
        return any((self.export_thread, self.import_thread, self.translation_thread, self.lint_process))

    def patch_renpy_language_menus(self) -> None:
        if self.review_operations_busy() or self.review_page.thread is not None:
            QMessageBox.warning(self, "Menus de idioma", "Aguarde a operação atual terminar.")
            return
        project = self.renpy_project()
        if project is None or not self.review_page.confirm_leave():
            return
        project = project.resolve()
        language = self.language_input.text().strip()
        title = "Menus de idioma Ren'Py"
        try:
            patches = find_menu_patches(project, language)
            if not patches:
                QMessageBox.information(self, title, "Nenhum menu compatível para alterar. O idioma pode já estar disponível, "
                                        "ou o jogo usa um seletor personalizado ou sem arquivos .rpy.")
                return
            preview = "\n".join(f"{patch.path.relative_to(project)}: {', '.join(patch.screens)}" for patch in patches)
            if QMessageBox.question(self, title, f"Feche o jogo antes de continuar.\n\nAdicionar o idioma {language} nestes menus?\n\n"
                                    + preview + "\n\nOs outros idiomas serão mantidos. Um backup será criado.",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            backup = apply_menu_patches(project, self.review_workspace(), patches)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, title, str(exc))
            return
        QMessageBox.information(self, title, f"Idioma adicionado. Reabra o jogo e selecione a nova opção.\n\nBackup: {backup}")

    def refresh_engine_workflow(self) -> None:
        engine = self.engine_combo.currentData()
        renpy = engine == "renpy"
        for widget in (self.nav_buttons[PAGE_REVIEW],
                       self.force_language_check, self.renpy_language_menu_button, self.argos_reuse_google, self.renpy_settings,
                       self.memory_count_card, self.phrase_count_card):
            widget.setVisible(renpy)
        self.reuse_check.setVisible(engine in ("renpy", "rpgm", "godot"))
        memory_engine = {"rpgm": "RPG Maker", "godot": "Godot"}.get(engine, "Ren'Py")
        self.reuse_check.setText(f"Reaproveitar traduções anteriores ({memory_engine})")
        self.rpgm_overlay_check.setVisible(engine == "rpgm")
        self.rpgm_backup_button.setVisible(engine == "rpgm")
        self.rpgm_export_hint.setVisible(engine == "rpgm")
        recovery = engine in ("renpy", "rpgm", "godot")
        for widget in (self.restore_translation_button, self.export_pending_button, self.import_pending_button):
            widget.setVisible(recovery)
        self.rpgm_memory_button.setVisible(engine == "rpgm")
        self.nav_buttons[PAGE_RPGM_REVIEW].setVisible(engine == "rpgm")
        godot = engine == "godot"
        if godot and not self._matches_export_project():
            self.translated_input.clear()
        if godot:
            self.export_status.setText("A exportação inclui somente os textos reconhecidos pelo perfil Godot.")
            self.translation_status.clear()
            self.import_status.clear()
        self.nav_buttons[PAGE_GODOT_REVIEW].setVisible(godot)
        self.nav_buttons[PAGE_MEMORY].setVisible(True)
        self.godot_project_status.setVisible(godot)
        self.godot_import_hint.setVisible(godot)
        self.godot_review_button.setVisible(godot)
        self.import_button.setText("Validar e gerar cópia" if godot else "Validar e importar")
        self.open_imported_game_button.setText("Abrir cópia traduzida" if godot else "Abrir jogo")
        self.auto_button.setText("Exportar + traduzir + gerar cópia" if godot else "Exportar + traduzir + importar automaticamente")
        self.rpgm_review_button.setVisible(engine == "rpgm")
        if ((not renpy and self.stack.currentIndex() == PAGE_REVIEW)
                or (engine != "rpgm" and self.stack.currentIndex() == PAGE_RPGM_REVIEW)
                or (not godot and self.stack.currentIndex() == PAGE_GODOT_REVIEW)):
            self.show_page(PAGE_PROJECT)
        providers = ENGINE_PROVIDERS[engine]
        key = "translation/provider" if renpy else f"translation/provider/{engine}"
        saved = self.settings.value(key, providers[0])
        if renpy and saved == "google-mobile":
            saved = GOOGLE_JSON
        model = self.translation_provider.model()
        blocked = self.translation_provider.blockSignals(True)
        for index in range(self.translation_provider.count()):
            enabled = self.translation_provider.itemData(index) in providers
            model.item(index).setEnabled(enabled)
            self.translation_provider.view().setRowHidden(index, not enabled)
        self.translation_provider.setCurrentIndex(self.translation_provider.findData(saved if saved in providers else providers[0]))
        self.translation_provider.blockSignals(blocked)
        self.update_translation_provider()
        self.refresh_export_context()

    def refresh_export_context(self) -> None:
        current = self._has_current_export()
        raw = self.project_input.text().strip()
        is_godot = self.engine_combo.currentData() == "godot"
        if is_godot:
            status = "Perfil experimental do The Collector, com .pck separado."
            if raw and Path(raw).is_dir():
                try:
                    status = f"Godot {godot_core.describe(Path(raw))}. {status}"
                except (OSError, ValueError) as exc:
                    status = str(exc)
            self.godot_project_status.setText(status)
        is_rpgm = self.engine_combo.currentData() == "rpgm"
        version = detectar_versao_rpgm(raw) if raw and is_rpgm else None
        legacy = version in RGSS_VERSIONS
        unsupported = vxace_validation_message(Path(raw), version) if legacy else ""
        self.rpgm_version_status.setText(unsupported or (f"RPG Maker {version} detectado." if version else ""))
        self.rpgm_version_status.setVisible(bool(version))
        self.nav_buttons[PAGE_RPGM_REVIEW].setVisible(is_rpgm and not unsupported)
        self.rpgm_backup_button.setVisible(is_rpgm and not unsupported)
        self.reuse_check.setVisible(self.engine_combo.currentData() == "renpy" or is_godot or (is_rpgm and not unsupported))
        self.rpgm_memory_button.setVisible(is_rpgm and not unsupported)
        self.godot_memory_button.setVisible(is_godot)
        self.rpgm_overlay_check.setVisible(is_rpgm and not unsupported)
        if self.rpgm_overlay_check.property("rgssProject") != (raw if legacy else ""):
            self.rpgm_overlay_check.setProperty("rgssProject", raw if legacy else "")
            self.rpgm_overlay_check.setChecked(False)
        self.rpgm_overlay_check.setText("Instalar overlay Ruby (painel F6)" if legacy else "Instalar overlay de diálogo RPG Maker")
        self.rgss_remove_overlay.setVisible(is_rpgm and legacy and not unsupported)
        self.rpgm_review_button.setVisible(is_rpgm and not unsupported)
        self.rpgm_export_hint.setText(VXACE_NOTICE if legacy else "RPG Maker MV/MZ: exporta diálogos, escolhas, termos padrão da interface e campos conhecidos.")
        self.backup_check.setVisible(not legacy and not is_godot)
        self.export_button.setEnabled(not (unsupported or self.export_thread is not None or self.import_thread is not None))
        if unsupported:
            current = False
        report_project = str(Path(raw).resolve()) if raw and is_rpgm and not unsupported else None
        plugin_project = report_project
        self.plugin_labels_check.setText("Incluir rótulos Ruby reconhecidos" if legacy else "Incluir textos de plugins compatíveis")
        self.plugin_labels_details.setText("Ver cobertura dos scripts Ruby" if legacy else "Ver cobertura dos plugins")
        self.refresh_export_memory_preference(str(Path(raw).resolve()) if is_godot and raw else report_project)
        if plugin_project != self.plugin_labels_project:
            self.plugin_labels_project = plugin_project
            self.plugin_label_coverage = (inspect_rgss_scripts(Path(plugin_project)) if legacy else inspect_rpgm_plugin_labels(plugin_project)) if plugin_project else None
            previous = self.plugin_labels_check.blockSignals(True)
            self.plugin_labels_check.setChecked(bool(
                self.plugin_label_coverage and self.plugin_label_coverage.supported
                and self.settings.value(self.plugin_label_setting_key(plugin_project), False, type=bool)
            ))
            self.plugin_labels_check.blockSignals(previous)
        coverage = self.plugin_label_coverage
        self.plugin_labels_check.setVisible(bool(coverage and coverage.supported))
        self.plugin_labels_details.setVisible(bool(coverage and (coverage.supported or coverage.skipped or coverage.warning)))
        self.update_plugin_labels_status()
        summary = f"Projeto exportado: {self.export_project}" if current else "Exporte os textos do projeto selecionado para continuar."
        self.translation_summary.setText(summary + (f"\nTXT: {self.generated_path}" if current else ""))
        self.import_summary.setText(summary)
        if not current and self.engine_combo.currentData() == "renpy":
            self.import_summary.setText("Selecione o jogo em Projeto e recupere a exportação para usar um TXT já traduzido.")
        self.restore_import_export_button.setVisible(not current and self.engine_combo.currentData() == "renpy")
        self.restore_import_export_button.setEnabled(not self.review_operations_busy())
        version_label = f" {version}" if version else ""
        self.project_summary.setText(f"Engine: {self.engine_combo.currentText()}{version_label}\n"
                                     f"Projeto: {raw or '(não selecionado)'}" + (f"\n{unsupported}" if unsupported else ""))
        for button, filename in ((self.rpgm_export_report_button, RPGM_EXPORT_REPORT),
                                 (self.rpgm_import_report_button, RPGM_IMPORT_REPORT)):
            button.setVisible(bool(report_project))
            button.setEnabled(bool(report_project and (self.rpgm_review_workspace() / filename).is_file()))
        for button, importing in ((self.godot_export_report_button, False), (self.godot_import_report_button, True)):
            button.setVisible(is_godot)
            button.setEnabled(bool(is_godot and self.godot_report_path(importing)))
        for widget in (self.open_export_button, self.open_export_folder_button, self.split_button, self.join_button):
            widget.setEnabled(current)
        if self.import_thread is None:
            self.import_button.setEnabled(current or (is_godot and self._recover_godot_export(activate=False)))
        last_import = current and self.last_import_scope == self._translation_scope()
        self.import_result_button.setEnabled(bool(last_import and self.import_result_sections))
        self.rpgm_review_game_button.setVisible(last_import and self.export_engine == "rpgm")
        self.open_imported_game_button.setEnabled(last_import or bool(is_godot and raw and godot_core.latest_copy(Path(raw), self.godot_workspace())))
        self.open_import_log_button.setVisible(not is_godot)
        self.open_import_log_button.setEnabled(bool(last_import and self.import_log_path and Path(self.import_log_path).is_file()))
        self.update_translation_recovery()

    def refresh_export_memory_preference(self, project: str | None) -> None:
        engine = self.engine_combo.currentData()
        identity = (engine, project)
        if identity != getattr(self, "memory_preference_identity", None):
            self.memory_preference_identity = identity
            self.memory_preference_project = project
            checked = self.renpy_reuse_preference
            if engine in ("rpgm", "godot"):
                checked = (self.settings.value(f"{engine}/memory/{self.project_settings_key(project)}", True, type=bool)
                           if project else True)
            previous = self.reuse_check.blockSignals(True)
            self.reuse_check.setChecked(checked)
            self.reuse_check.blockSignals(previous)
        memory = godot_memory if engine == "godot" else rpgm_memory
        self.rpgm_memory_available = bool(project and memory.has_memory(Path(project)))
        self.update_rpgm_memory_status()

    def save_rpgm_memory_preference(self, checked: bool) -> None:
        engine = self.engine_combo.currentData()
        if engine == "renpy":
            self.renpy_reuse_preference = checked
        elif engine in ("rpgm", "godot") and self.memory_preference_project:
            key = self.project_settings_key(self.memory_preference_project)
            self.settings.setValue(f"{engine}/memory/{key}", checked)
        self.update_rpgm_memory_status()

    def update_rpgm_memory_status(self) -> None:
        available = self.engine_combo.currentData() in ("rpgm", "godot")
        if not self.reuse_check.isChecked():
            message = "Desativada: esta exportação não reaproveita nem atualiza a memória."
        elif self.rpgm_memory_available:
            message = "Memória salva encontrada. Você pode usá-la ou ignorá-la ao exportar."
        else:
            message = "A memória será criada após a primeira importação com traduções aplicadas."
        self.rpgm_memory_status.setText(message)
        self.rpgm_memory_status.setVisible(available)

    def _godot_memory_only(self) -> bool:
        if self.export_engine != "godot" or not self._has_current_export():
            return False
        try:
            return godot_core.memory_only(godot_core.read_plan(Path(self.export_project), self.generated_path.parent))
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def _rpgm_memory_only(self) -> bool:
        if self.export_engine != "rpgm" or not self._has_current_export():
            return False
        try:
            return self.generated_path.stat().st_size == 0 and rpgm_export_uses_only_memory(self.generated_path.parent)
        except OSError:
            return False

    @staticmethod
    def project_settings_key(project: str) -> str:
        return hashlib.sha256(os.path.normcase(project).encode("utf-8")).hexdigest()

    def plugin_label_setting_key(self, project: str) -> str:
        return f"rpgm/plugin_labels/{self.project_settings_key(project)}"

    def save_plugin_label_preference(self, checked: bool) -> None:
        if self.plugin_labels_project and self.plugin_label_coverage and self.plugin_label_coverage.supported:
            self.settings.setValue(self.plugin_label_setting_key(self.plugin_labels_project), checked)
        self.update_plugin_labels_status()

    def update_plugin_labels_status(self) -> None:
        coverage = self.plugin_label_coverage
        message = ""
        if coverage and coverage.supported:
            count = len(coverage.supported)
            message = (f"Rótulos de {count} plugin(s) compatíveis entram na próxima exportação."
                       if self.plugin_labels_check.isChecked() else
                       f"Rótulos de {count} plugin(s) compatíveis ficam fora do TXT até marcar a opção acima.")
        elif coverage and coverage.warning:
            message = coverage.warning
        elif coverage and coverage.skipped:
            message = "Nenhum rótulo de plugin compatível encontrado. Os plugins ficam intactos."
        self.plugin_labels_status.setText(message)
        self.plugin_labels_status.setVisible(bool(message))

    def show_plugin_label_coverage(self) -> None:
        coverage = self.plugin_label_coverage
        if coverage is None:
            return
        if coverage.warning:
            QMessageBox.information(self, "Cobertura de plugins", coverage.warning)
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Cobertura de plugins RPG Maker")
        dialog.resize(560, 420)
        layout = QVBoxLayout(dialog)
        hint = QLabel("Só os campos de exibição reconhecidos serão exportados se a opção estiver marcada.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText(
            f"Com rótulos reconhecidos ({len(coverage.supported)}):\n"
            + ("\n".join(coverage.supported) or "Nenhum")
            + f"\n\nMantidos intactos ({len(coverage.skipped)}):\n"
            + ("\n".join(coverage.skipped) or "Nenhum")
        )
        layout.addWidget(details)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def review_session_key(self, doc):
        # The map and original export identify the session; editing the translated
        # TXT invalidates only acknowledgements for the edited occurrences.
        if isinstance(doc, godot_editor.GodotDocument):
            fingerprint = (hashlib.sha256(json.dumps(doc.plan, sort_keys=True).encode()).hexdigest(),)
        else:
            workspace = self.review_workspace()
            paths = [workspace / name for name in ("renpy_mapa_arquivos.json", "renpy_export_plan.json", "all_translations.txt")]
            fingerprint = tuple(hashlib.sha256(doc.originals.get(path, b"")).hexdigest() for path in paths if path != doc.txt)
        key = (doc.project, doc.language, doc.txt, fingerprint)
        if doc.txt:
            current = hashlib.sha256(doc.originals[doc.txt]).digest()
            previous = self.review_txt_versions.get(key)
            if previous is not None and previous != current:
                self.review_acknowledged.pop(key, None)
            self.review_txt_versions[key] = current
        return key

    def review_seen_for(self, doc):
        return self.review_acknowledged.setdefault(self.review_session_key(doc), set())

    def note_review_txt_save(self, doc, refreshed, edited):
        key = self.review_session_key(doc)
        seen = self.review_acknowledged.get(key, set())
        seen.difference_update({item for item in seen if len(item) == 4 and item[1] in edited})
        self.review_txt_versions[key] = hashlib.sha256(refreshed.originals[refreshed.txt]).digest()

    def return_from_review(self):
        if self.show_page(PAGE_IMPORT):
            self.start_import()

    def load_review_page(self, txt=False) -> None:
        project = self.project_input.text().strip()
        translated = self.translated_input.text().strip() if txt else ""
        if txt and (not translated or self.export_project != project or getattr(self, "export_engine", None) != "renpy"):
            self.review_page.load(None)
            self.review_page.status.setText("Selecione um TXT para a exportação ativa na tela Importar.")
            return
        if not project or self.engine_combo.currentData() != "renpy" or not Path(project).is_dir():
            self.review_page.load(None)
            return
        lang = self.export_language if txt else self.language_input.text().strip()
        self.review_page.load((Path(project).resolve(), lang, self.review_workspace(),
                               Path(translated).resolve() if txt else None), force=True)

    def change_review_project(self) -> bool:
        if self.stack.currentIndex() not in (PAGE_REVIEW, PAGE_RPGM_REVIEW, PAGE_GODOT_REVIEW):
            return True
        return self.show_page(PAGE_PROJECT)

    def load_rpgm_review_page(self, txt=False) -> None:
        project = self.project_input.text().strip()
        if not project or self.engine_combo.currentData() != "rpgm" or not Path(project).is_dir():
            self.rpgm_review_page.load(None, force=True)
            return
        version = detectar_versao_rpgm(project)
        if version in RGSS_VERSIONS and (unsupported := vxace_validation_message(Path(project), version)):
            self.rpgm_review_page.load(None, force=True)
            self.rpgm_review_page.status.setText(unsupported)
            return
        if not txt:
            self.rpgm_review_page.load((Path(project).resolve(), "RPG Maker", self.rpgm_review_workspace(), None), force=True)
            return
        translated = self.translated_input.text().strip()
        if (not self._has_current_export() or self.export_engine != "rpgm" or not translated
                or not Path(translated).is_file() or not self.has_rpgm_review_plan(project)):
            self.rpgm_review_page.load(None, force=True)
            return
        self.rpgm_review_page.load((Path(self.export_project).resolve(), "RPG Maker", self.rpgm_review_workspace(),
                                   Path(translated).resolve()), force=True)

    def confirm_rpgm_review(self, project: str, translated: str) -> bool:
        if not self.has_rpgm_review_plan(project):
            return True
        try:
            doc = rpgm_editor.load_txt(Path(project), "RPG Maker", self.rpgm_review_workspace(), Path(translated))
            issues = doc.warnings()
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            QMessageBox.warning(self, "Revisão RPG Maker", str(exc))
            return False
        if not issues:
            return True
        choice = choose_issue(self, doc, issues, set())
        if choice is True:
            return not any(issue.blocking for issue in issues)
        if choice is not None and self.show_page(PAGE_RPGM_REVIEW, load_review=False):
            self.rpgm_review_page.show_document(doc, issues, focus=choice, warnings_only=True, blocking_only=choice.blocking)
        return False

    def confirm_renpy_review(self, project: str, translated: str, file_warnings=()) -> bool:
        try:
            language = getattr(self, "export_language", self.language_input.text().strip())
            doc = load_txt(Path(project), language, self.review_workspace(), Path(translated))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Revisão Ren'Py", f"Não foi possível revisar a tradução: {exc}")
            return False
        file_issues = []
        for warning in file_warnings:
            key = str(warning).partition(":")[0].removeprefix("Chave ")
            file = key if key not in doc.file_by_key else doc.file_by_key[key]
            file_issues.append(ReviewIssue(file, warning, identity=("file", file, warning)))
        seen = self.review_seen_for(doc)
        issues = doc.warnings()
        pending = [issue for issue in [*file_issues, *issues] if issue.blocking or issue.identity not in seen]
        if pending:
            choice = choose_issue(self, doc, pending, seen)
            if choice is True:
                if any(issue.blocking for issue in pending):
                    return False
                seen.update(issue.identity for issue in pending if not issue.blocking)
            elif choice is not None and self.show_page(PAGE_REVIEW, load_review=False):
                self.review_page.show_document(doc, issues, focus=choice, warnings_only=True,
                                               blocking_only=choice.blocking, extra=file_issues)
                return False
            else:
                return False
        self.review_import_key = self.review_session_key(doc)
        return True

    def open_imported_game(self) -> None:
        if self.engine_combo.currentData() == "godot":
            raw = self.project_input.text().strip()
            copy = godot_core.latest_copy(Path(raw), self.godot_workspace()) if raw else None
            if copy:
                self.launch_game(copy, self)
            return
        if not self._has_current_export():
            return
        self.launch_game(Path(self.export_project), self)

    def launch_game(self, project: Path, parent: QWidget) -> None:
        executable = detectar_executavel_jogo(project)
        if executable is None:
            selected, _ = QFileDialog.getOpenFileName(parent, "Selecione o executável do jogo", str(project))
            if not selected:
                return
            executable = Path(selected)
        try:
            abrir_processo_jogo(executable, project)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(parent, "Abrir jogo", str(exc))

    def pick_translated_txt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Selecione o TXT traduzido", self.translated_input.text(), "Arquivos de texto (*.txt)")
        if path:
            self.translated_input.setText(path)
            self.try_restore_import_export()
            self.remember_godot_review_txt(path)

    def try_restore_import_export(self) -> None:
        translated = self.translated_input.text().strip()
        if self.project_input.text().strip() and translated and Path(translated).is_file():
            self.restore_import_export(quiet=True)

    def restore_import_export(self, _checked=False, *, quiet=False) -> None:
        if self.engine_combo.currentData() != "renpy" or self.review_operations_busy() or self._has_current_export():
            return
        try:
            workspace = self.review_workspace()
            source = workspace / translation_filename_for_engine("renpy")
            if not all(path.is_file() for path in (source, workspace / RENPY_EXPORT_MAP, workspace / RENPY_EXPORT_PLACEHOLDERS)):
                raise ValueError("Faltam arquivos da exportação no workspace.")
            saved = json.loads(str(self.settings.value("translation/last_renpy_export", "null")))
            raw = self.project_input.text().strip()
            language = self.language_input.text().strip()
            if saved is not None:
                if not isinstance(saved, list) or len(saved) != 2:
                    raise ValueError("O registro da última exportação é inválido.")
                saved_project, saved_language = saved
                if not isinstance(saved_project, str) or not saved_project or not isinstance(saved_language, str) or not saved_language:
                    raise ValueError("O registro da última exportação é inválido.")
                if raw and Path(raw).resolve() != Path(saved_project).resolve():
                    raise ValueError(f"A última exportação é de outro jogo: {saved_project}. Selecione esse projeto antes de recuperar.")
                raw, language = saved_project, saved_language
            if not raw:
                raise ValueError("Selecione primeiro a pasta do jogo na tela Projeto.")
            project = Path(raw).resolve()
            folder = resolve_renpy_portuguese_dir(project, language)
            if folder is None or not folder.resolve().is_relative_to(project):
                raise ValueError(f"Não encontrei os arquivos do idioma {language} neste jogo.")
            plan_path = workspace / RENPY_EXPORT_PLAN
            if saved is None and not plan_path.is_file():
                raise ValueError("A exportação não tem um plano para identificar o jogo nem um projeto salvo.")
            if plan_path.is_file():
                plan = json.loads(plan_path.read_bytes())
                if plan.get("game_key") != _memory_game_key(project):
                    raise ValueError("O plano no workspace pertence a outro jogo.")
            mapping = json.loads((workspace / RENPY_EXPORT_MAP).read_bytes())
            folder = folder.resolve()
            if not isinstance(mapping, dict) or not mapping or any(
                not (target := (project / relative).resolve()).is_relative_to(folder) or not target.is_file()
                for relative in mapping.values()
            ):
                raise ValueError("Os arquivos do jogo não correspondem à exportação salva.")
        except (OSError, AttributeError, TypeError, ValueError) as exc:
            if not quiet:
                QMessageBox.warning(self, "Exportação salva", f"Não foi possível recuperar a exportação.\n{exc}")
            return
        self.export_engine, self.export_project, self.export_language = "renpy", str(project), language
        self.generated_path = source
        self.project_input.setText(str(project))
        self.refresh_export_context()
        self.import_status.setText("Exportação recuperada. Confira o projeto e o TXT, depois clique em Validar e importar.")

    def start_import(self) -> None:
        self.automatic_flow = False
        self.review_import_key = None
        if self.export_thread is not None or self.import_thread is not None or self.translation_thread is not None or self.lint_process is not None:
            QMessageBox.warning(self, "Operação em andamento", "Aguarde a operação atual terminar.")
            return
        self.try_restore_import_export()
        if self.engine_combo.currentData() == "godot":
            self._recover_godot_export()
        project = self.project_input.text().strip()
        if not self._matches_export_project():
            QMessageBox.warning(self, "Exportação necessária", "Exporte novamente o projeto e a engine selecionados antes de importar.")
            return
        translated = self.translated_input.text().strip()
        if not translated or not Path(translated).is_file():
            QMessageBox.warning(self, "TXT traduzido", "Selecione um arquivo TXT válido.")
            return
        version = detectar_versao_rpgm(project) if self.export_engine == "rpgm" else None
        if version in RGSS_VERSIONS:
            if QMessageBox.question(self, f"Importar {version}",
                                    "Feche o jogo e o editor antes de importar. Um backup dos arquivos alterados será criado.",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        rpgm_review = self.export_engine == "rpgm" and self.has_rpgm_review_plan(project)
        if rpgm_review and not self.confirm_rpgm_review(project, translated):
            return
        if self.export_engine == "godot" and not self.confirm_godot_review(project, translated):
            return
        try:
            result = pre_validar_importacao(self.export_engine, project, preview_workspace_root(), translated, renpy_language=self.export_language)
        except Exception as exc:
            QMessageBox.critical(self, "Pré-validação", str(exc))
            return
        if not result.success:
            QMessageBox.warning(self, "Pré-validação", result.message)
            return
        if result.warnings and self.export_engine != "renpy":
            answer = QMessageBox.warning(self, "Alertas na pré-validação", "\n".join(result.warnings) + "\n\nDeseja continuar?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        if self.export_engine == "renpy" and not self.confirm_renpy_review(project, translated, result.warnings):
            return
        self.import_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.import_status.setText("Importando tradução. Aguarde...")
        self.import_thread = QThread(self)
        self.import_worker = ImportWorker(
            self.export_engine, project, translated, self.backup_check.isChecked(), self.export_language,
            rpgm_install_overlay=self.export_engine == "rpgm" and self.rpgm_overlay_check.isChecked(),
        )
        self.import_worker.moveToThread(self.import_thread)
        self.import_thread.started.connect(self.import_worker.run)
        self.import_worker.finished.connect(self.import_complete)
        self.import_worker.finished.connect(self.import_thread.quit)
        self.import_worker.finished.connect(self.import_worker.deleteLater)
        self.import_thread.finished.connect(self.import_worker_stopped)
        self.import_thread.finished.connect(self.import_thread.deleteLater)
        self.import_thread.start()

    @Slot()
    def import_worker_stopped(self) -> None:
        self.import_thread = None
        self.refresh_export_context()

    @Slot(object)
    def import_complete(self, result: object) -> None:
        self.import_button.setEnabled(True)
        self.export_button.setEnabled(True)
        summary = [result.message]
        if self.export_engine == "rpgm" and result.report:
            summary.append(f"Conferidos: {result.report['applied']}; alterados: {result.report['changed']}; "
                           f"da memória: {result.report['reused']}.")
        if self.export_engine == "godot" and result.report:
            summary.append(f"Conferidos: {result.report['applied']}; alterados: {result.report['changed']}; "
                           f"da memória: {result.report['reused']}.")
            if result.report.get("saved"):
                summary.append(f"Novas traduções salvas na memória: {result.report['saved']}.")
        if result.success:
            if self.review_import_key is not None:
                self.review_acknowledged.pop(self.review_import_key, None)
                self.review_txt_versions.pop(self.review_import_key, None)
                self.review_import_key = None
            self.review_page.load(None)
            self.rpgm_review_page.load(None)
            if self.export_engine == "godot":
                self.godot_review.load(None, force=True)
            self.import_log_path = result.log_file
            self.last_import_scope = self._translation_scope()
            if self.force_language_check.isChecked() and self.export_engine == "renpy":
                source = self.force_language_path.text().strip()
                try:
                    if not source or not Path(source).is_file():
                        raise FileNotFoundError("Configure o arquivo force_language.rpy em Configurações.")
                    target = Path(self.export_project) / "game" / "force_language.rpy"
                    if target.exists() and QMessageBox.question(self, "Substituir force_language", f"Substituir o arquivo existente?\n\n{target}", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                        summary.append("force_language não foi alterado.")
                    else:
                        aplicar_force_language(self.export_project, source)
                        summary.append(f"force_language aplicado em: {target}")
                except (OSError, ValueError) as exc:
                    summary.append(f"Não foi possível aplicar force_language: {exc}")
            warning_count = len(result.warnings)
            if warning_count:
                summary.append(f"Avisos registrados: {warning_count}. Consulte a aba Avisos para ver cada ocorrência.")
            self.import_result_sections = [("Resumo", "\n\n".join(summary))]
            if warning_count:
                self.import_result_sections.append((f"Avisos ({warning_count})", "\n\n".join(result.warnings)))
            if self.export_engine == "renpy" and result.report and "files" in result.report:
                lines = []
                for entry in result.report["files"]:
                    reused = entry.get("reused")
                    reuse_text = str(reused) if reused is not None else "indisponível (exportação antiga)"
                    lines.append(f"{entry['path']}: {entry['applied']} aplicada(s), {reuse_text} da memória")
                lines.append("\nRelatório completo: " + str(self.review_workspace() / "renpy_import_report.json"))
                self.import_result_sections.append((f"Por arquivo ({len(result.report['files'])})", "\n".join(lines)))
            if self.export_engine == "godot" and result.report.get("files"):
                lines = [f"{entry['path']}: {entry['applied']} conferido(s), {entry['changed']} alterado(s), "
                         f"{entry['reused']} da memória" for entry in result.report["files"]]
                self.import_result_sections.append(("Por recurso", "\n".join(lines)))
            self.import_status.setText(f"Importação concluída. Avisos registrados: {warning_count}.")
            self.remember_project(self.export_project, self.export_engine, translated=self.export_engine != "godot")
            self.refresh_export_context()
            self.refresh_memory_data()
            self.show_import_result()
        else:
            self.import_status.setText(result.message)
            self.refresh_export_context()
            QMessageBox.critical(self, "Falha na importação", result.message)

    def pick_project(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Selecione a pasta do projeto", self.project_input.text())
        if chosen:
            self.select_project_folder(chosen)

    def select_project_folder(self, path: str) -> None:
        try:
            engine = detect_project_engine(Path(path))
        except OSError:
            engine = None
        if engine is not None:
            self.engine_combo.setCurrentIndex(self.engine_combo.findData(engine))
        self.project_input.setText(path)
        self.remember_project(path, str(self.engine_combo.currentData()))

    def detect_unity_tables(self) -> None:
        project = self.project_input.text().strip()
        if self.engine_combo.currentData() != "unity" or not project or not Path(project).is_dir():
            QMessageBox.warning(self, "Unity", "Selecione a engine Unity e uma pasta de projeto válida.")
            return
        try:
            candidates, warnings = detectar_tabelas_idioma_unity(project)
        except OSError as exc:
            QMessageBox.warning(self, "Unity", str(exc))
            return
        self.unity_tables.clear()
        self.unity_tables.addItem("Unity: arquivos textuais, sem tabela", "")
        for candidate in candidates:
            self.unity_tables.addItem(candidate.label, candidate.candidate_id)
        self.unity_tables_project = str(Path(project).resolve())
        QMessageBox.information(self, "Tabelas Unity", f"{len(candidates)} tabela(s) encontrada(s).\n" + "\n".join(warnings))

    def _build_settings_page(self) -> QWidget:
        page, page_layout = self._page_shell("Configurações", "Gerencie as pastas da biblioteca e os ajustes da engine selecionada.")
        self.renpy_settings = QWidget()
        layout = QVBoxLayout(self.renpy_settings)
        layout.setContentsMargins(0, 0, 0, 0)
        default_unren = default_unren_folder()
        saved_unren = str(self.settings.value("renpy/unren_folder", ""))
        if saved_unren and not (Path(saved_unren) / "UnRen-forall.bat").is_file() and default_unren:
            saved_unren = str(default_unren)
        self.unren_path = QLineEdit(saved_unren or str(default_unren or ""))
        self.launchers_path = QLineEdit(str(self.settings.value("renpy/launchers_root", "")))
        default_force = default_unren_folder()
        force_source = default_force.parent / "force_language.rpy" if default_force else Path()
        self.force_language_path = QLineEdit(str(self.settings.value("renpy/force_language", str(force_source) if force_source.is_file() else "")))
        layout.addWidget(QLabel("Nome do Projeto no Ren'py Launcher"))
        self.language_input = QLineEdit(str(self.settings.value("renpy/language", "portuguese")))
        self.language_input.setPlaceholderText("portuguese")
        self.language_input.editingFinished.connect(lambda: self.settings.setValue("renpy/language", self.language_input.text().strip()))
        layout.addWidget(self.language_input)
        language_hint = QLabel("Use exatamente o nome escolhido em Generate Translations no launcher Ren'Py (a pasta criada em game/tl/).")
        language_hint.setWordWrap(True)
        language_hint.setObjectName("muted")
        layout.addWidget(language_hint)
        for title, field, key in (("Pasta do UnRen", self.unren_path, "renpy/unren_folder"), ("Pasta dos SDKs Ren'Py", self.launchers_path, "renpy/launchers_root")):
            layout.addWidget(QLabel(title))
            row = QHBoxLayout()
            row.addWidget(field, 1)
            button = QPushButton("Selecionar pasta")
            button.clicked.connect(lambda _checked=False, widget=field, setting=key: self.select_tool_folder(widget, setting))
            row.addWidget(button)
            layout.addLayout(row)
            field.editingFinished.connect(lambda widget=field, setting=key: self.settings.setValue(setting, widget.text().strip()))
        layout.addWidget(QLabel("Arquivo force_language.rpy"))
        force_row = QHBoxLayout()
        force_row.addWidget(self.force_language_path, 1)
        force_browse = QPushButton("Selecionar arquivo")
        force_browse.clicked.connect(self.select_force_language)
        force_row.addWidget(force_browse)
        layout.addLayout(force_row)
        self.force_language_path.editingFinished.connect(lambda: self.settings.setValue("renpy/force_language", self.force_language_path.text().strip()))
        page_layout.addWidget(self.renpy_settings)
        layout = page_layout
        layout.addWidget(QLabel("Pastas para procurar jogos"))
        folder_hint = QLabel("Cada pasta deve conter as pastas dos jogos diretamente. A busca ocorre ao abrir o aplicativo e ao atualizar a biblioteca.")
        folder_hint.setWordWrap(True)
        folder_hint.setObjectName("muted")
        layout.addWidget(folder_hint)
        self.game_folders_list = QListWidget()
        self.game_folders_list.setMaximumHeight(110)
        self.game_folders_list.addItems(self.game_folders)
        layout.addWidget(self.game_folders_list)
        folder_buttons = QHBoxLayout()
        add_folder = QPushButton("Adicionar pasta de jogos")
        add_folder.clicked.connect(self.add_game_folder)
        folder_buttons.addWidget(add_folder)
        remove_folder = QPushButton("Remover pasta selecionada")
        remove_folder.clicked.connect(self.remove_game_folder)
        folder_buttons.addWidget(remove_folder)
        folder_buttons.addStretch()
        layout.addLayout(folder_buttons)
        layout.addStretch()
        return page

    def add_game_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecione uma pasta que contém jogos")
        if not folder:
            return
        resolved = str(Path(folder).resolve())
        if os.path.normcase(resolved) not in {os.path.normcase(p) for p in self.game_folders}:
            self.game_folders.append(resolved)
            self.game_folders_list.addItem(resolved)
            self.settings.setValue("library/folders", json.dumps(self.game_folders, ensure_ascii=False))
        self.start_library_scan()

    def remove_game_folder(self) -> None:
        index = self.game_folders_list.currentRow()
        if index < 0:
            return
        self.game_folders.pop(index)
        self.game_folders_list.takeItem(index)
        self.settings.setValue("library/folders", json.dumps(self.game_folders, ensure_ascii=False))

    def select_tool_folder(self, field: QLineEdit, key: str) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecione a pasta", field.text())
        if folder:
            field.setText(folder)
            self.settings.setValue(key, folder)

    def select_force_language(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Selecione force_language.rpy", self.force_language_path.text(), "Scripts Ren'Py (*.rpy)")
        if filename:
            self.force_language_path.setText(filename)
            self.settings.setValue("renpy/force_language", filename)

    def open_manual_launcher(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Selecione o launcher Ren'Py", str(self.settings.value("renpy/manual_launcher", "")))
        if not filename:
            return
        self.settings.setValue("renpy/manual_launcher", filename)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(filename)):
            QMessageBox.warning(self, "Launcher Ren'Py", "Não foi possível abrir o launcher selecionado.")

    def open_project_folder(self) -> None:
        raw = self.project_input.text().strip()
        if not raw or not Path(raw).is_dir():
            QMessageBox.warning(self, "Projeto", "Selecione uma pasta de projeto válida.")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(raw)):
            QMessageBox.warning(self, "Projeto", "Não foi possível abrir a pasta do projeto.")

    def open_game_for_preparation(self) -> None:
        project = self.renpy_project()
        if project is None:
            return
        if self.game_process is not None and self.game_process.poll() is None:
            QMessageBox.information(self, "Preparação", "A preparação deste jogo já está em andamento.")
            return
        exe = detectar_executavel_jogo(project)
        if exe is None:
            selected, _ = QFileDialog.getOpenFileName(self, "Selecione o executável do jogo", str(project))
            if not selected:
                return
            exe = Path(selected)
        try:
            self.game_process = abrir_processo_jogo(exe, project)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Preparação", str(exc))
            return
        self.game_project = project
        self.game_started_at = time.monotonic()
        self.preparation_status.setText("Jogo iniciado. Aguardando a versão do Ren'Py para fechá-lo automaticamente...")
        self.game_timer.start()

    def check_preparation_game(self) -> None:
        if self.game_process is None:
            return
        project = self.game_project
        running = self.game_process.poll() is None
        version = detectar_versao_renpy(project) if project else None
        elapsed = time.monotonic() - self.game_started_at
        if running and version and elapsed >= 3:
            try:
                self.game_process.terminate()
            except OSError as exc:
                self.game_timer.stop()
                self.preparation_status.setText(f"Versão Ren'Py: {version}. Não foi possível fechar o jogo automaticamente: {exc}")
                self.game_process = None
                self.game_project = None
                return
            self.game_timer.stop()
            self.preparation_status.setText(f"Versão Ren'Py: {version}. Fechamento automático solicitado.")
            self.game_process = None
            self.game_project = None
            return
        if running and elapsed < 60:
            return
        self.game_timer.stop()
        self.game_process = None
        self.game_project = None
        if project and self.project_input.text().strip() == str(project):
            if version:
                self.preparation_status.setText(f"Versão Ren'Py: {version}. O jogo foi encerrado.")
            elif running:
                self.preparation_status.setText("Versão não encontrada após 60 segundos. O jogo continua aberto; feche-o manualmente.")
            else:
                self.preparation_status.setText("O jogo fechou antes de a versão ser detectada. Verifique se ele iniciou corretamente.")

    def renpy_project(self) -> Path | None:
        raw = self.project_input.text().strip()
        if self.engine_combo.currentData() != "renpy" or not raw or not Path(raw).is_dir():
            QMessageBox.warning(self, "Projeto Ren'Py", "Selecione a engine Ren'Py e uma pasta de projeto válida.")
            return None
        return Path(raw)

    def open_renpy_mods(self) -> None:
        project = self.renpy_project()
        if project is None:
            return
        project = project.resolve()
        try:
            renpy_game_folder(project)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Ferramentas Ren'Py", str(exc))
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Ferramentas Ren'Py")
        dialog.setMinimumWidth(530)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)
        title = QLabel(project.name)
        title.setObjectName("pageTitle")
        title.setTextFormat(Qt.PlainText)
        layout.addWidget(title)
        intro = QLabel("Feche o jogo antes de fazer alterações. Para testar a galeria, comece pelo Soft.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        default = default_renpy_mods_folder()
        saved = self.settings.value("renpy/mods_folder", "", type=str)
        tools = Path(saved) if saved else default
        if tools is not None and not tools.is_dir():
            tools = default
        source_label = QLabel()
        source_label.setObjectName("muted")
        source_label.setTextFormat(Qt.PlainText)
        source_label.setWordWrap(True)
        buttons = {}
        descriptions = (
            "Editor de variáveis e saves. Pode alterar o progresso do jogo.",
            "Desbloqueio de galeria com menor risco de incompatibilidade.",
            "Alternativa se o Soft não funcionar. Pode impedir o jogo de abrir.",
        )

        def refresh() -> None:
            source_label.setText(f"Origem: {tools}" if tools else "Pasta das ferramentas não configurada.")
            for mod, button in buttons.items():
                try:
                    state = mod_state(project, mod)
                except (OSError, ValueError) as exc:
                    button.setChecked(False)
                    button.setText("Indisponível")
                    button.setToolTip(str(exc))
                    button.setEnabled(False)
                    continue
                available = tools is not None and (tools / mod.source).exists()
                button.setChecked(state in ("managed", "external"))
                button.setEnabled(state in ("managed", "missing") or (state == "off" and available))
                button.setText({
                    "managed": "Ligado", "external": "Instalado à parte",
                    "missing": "Limpar registro", "off": "Desligado" if available else "Arquivo ausente",
                }[state])
                button.setToolTip("Instalação manual: o app não altera este arquivo." if state == "external" else "")

        def toggle(mod: RenpyMod) -> None:
            try:
                enabled = mod_state(project, mod) == "off"
                if enabled and mod.key == "hard":
                    answer = QMessageBox.question(
                        dialog, "Galeria Hard",
                        "O modo Hard pode quebrar a galeria ou impedir o jogo de abrir. "
                        "Ele é indicado quando o Soft não funciona. Ativar mesmo assim?",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                    )
                    if answer != QMessageBox.Yes:
                        return
                if enabled and tools is None:
                    raise ValueError("Selecione a pasta das ferramentas primeiro.")
                set_mod_enabled(project, tools or project, mod, enabled)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(dialog, mod.label, str(exc))
            finally:
                refresh()

        def choose_tools() -> None:
            nonlocal tools
            chosen = QFileDialog.getExistingDirectory(dialog, "Selecione a pasta Ferramentas", str(tools or ""))
            if chosen:
                tools = Path(chosen)
                self.settings.setValue("renpy/mods_folder", chosen)
                refresh()

        for mod, description in zip(MODS, descriptions, strict=True):
            row = QHBoxLayout()
            labels = QVBoxLayout()
            labels.setSpacing(3)
            labels.addWidget(QLabel(mod.label))
            detail = QLabel(description)
            detail.setObjectName("muted")
            detail.setWordWrap(True)
            labels.addWidget(detail)
            row.addLayout(labels, 1)
            button = QPushButton()
            button.setObjectName("modToggle")
            button.setAccessibleName(f"Alternar {mod.label}")
            button.setCheckable(True)
            button.clicked.connect(lambda _checked, item=mod: toggle(item))
            row.addWidget(button)
            buttons[mod] = button
            layout.addLayout(row)
        layout.addWidget(source_label)
        actions = QHBoxLayout()
        browse = QPushButton("Escolher pasta das ferramentas")
        browse.clicked.connect(choose_tools)
        actions.addWidget(browse)
        actions.addStretch()
        close = QPushButton("Fechar")
        close.clicked.connect(dialog.accept)
        actions.addWidget(close)
        layout.addLayout(actions)
        refresh()
        dialog.exec()

    def detect_renpy_version(self) -> None:
        project = self.renpy_project()
        if project is None:
            return
        version = detectar_versao_renpy(project)
        self.preparation_status.setText(f"Versão Ren'Py: {version}" if version else "Versão não encontrada. Use 'Abrir jogo para preparação' e aguarde a detecção automática.")

    def run_unren_folder(self) -> None:
        project = self.renpy_project()
        if project is None:
            return
        folder = self.unren_path.text().strip()
        if not folder or not (Path(folder) / "UnRen-forall.bat").is_file():
            QMessageBox.information(self, "Configuração do UnRen", "Configure uma pasta válida do UnRen em Configurações.")
            self.show_page(PAGE_SETTINGS)
            return
        self.settings.setValue("renpy/unren_folder", folder)
        try:
            script = executar_unren_em_pasta(project, folder)
            self.preparation_status.setText(f"UnRen iniciado a partir de: {script.parent}")
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "UnRen", str(exc))

    def open_renpy_launcher(self) -> None:
        project = self.renpy_project()
        if project is None:
            return
        version = detectar_versao_renpy(project)
        if not version:
            QMessageBox.information(self, "Versão não detectada", "A versão do jogo ainda não foi detectada. Use 'Abrir jogo para preparação' e aguarde a detecção automática.")
            return
        folder = self.launchers_path.text().strip()
        if not folder or not Path(folder).is_dir():
            QMessageBox.information(self, "Configuração dos launchers", "Configure a pasta dos SDKs Ren'Py em Configurações.")
            self.show_page(PAGE_SETTINGS)
            return
        self.settings.setValue("renpy/launchers_root", folder)
        launcher = selecionar_launcher_compativel(version, listar_launchers(folder))
        if launcher is None:
            QMessageBox.warning(self, "Launcher Ren'Py", "Nenhum launcher compatível foi encontrado para a versão detectada.")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(launcher.exe_path))):
            QMessageBox.warning(self, "Launcher Ren'Py", "Não foi possível abrir o launcher.")

    def set_dropped_project(self, path: str) -> None:
        if not self.change_review_project():
            return
        self.select_project_folder(path)
        self.show_page(1)

    def dragEnterEvent(self, event) -> None:
        if self.stack.currentIndex() in (1, 2) and event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        if self.stack.currentIndex() not in (1, 2):
            event.ignore()
            return
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        selected = next((path for path in paths if path.is_dir()), None)
        if selected is None:
            selected = next((path.parent for path in paths if path.is_file()), None)
        if selected is None:
            event.ignore()
            return
        self.set_dropped_project(str(selected))
        event.acceptProposedAction()

    def start_automatic_flow(self) -> None:
        if self.export_thread is not None or self.import_thread is not None or self.translation_thread is not None or self.lint_process is not None:
            QMessageBox.warning(self, "Operação em andamento", "Aguarde a operação atual terminar.")
            return
        if self.translation_provider.currentData() not in ENGINE_PROVIDERS[self.engine_combo.currentData()]:
            QMessageBox.warning(self, "Tradução local", "Selecione um serviço compatível com a engine do projeto.")
            return
        question = ("Exportar e traduzir com Argos agora? Ao concluir, o app pedirá confirmação para gerar a cópia jogável."
                    if self.engine_combo.currentData() == "godot" else
                    "Exportar, traduzir com o serviço selecionado e importar no jogo? A pré-validação será exibida se houver alertas.")
        if QMessageBox.question(self, "Fluxo automático", question, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.automatic_flow = True
        self.start_export()

    def start_export(self) -> None:
        if self.export_thread is not None or self.import_thread is not None or self.translation_thread is not None or self.lint_process is not None:
            QMessageBox.warning(self, "Operação em andamento", "Aguarde a operação atual terminar.")
            return
        project = self.project_input.text().strip()
        if not project or not Path(project).is_dir():
            self.automatic_flow = False
            QMessageBox.warning(self, "Projeto", "Selecione uma pasta de projeto válida antes de exportar.")
            self.show_page(1)
            return
        engine = str(self.engine_combo.currentData())
        version = detectar_versao_rpgm(project) if engine == "rpgm" else None
        unsupported = vxace_validation_message(Path(project), version) if version in RGSS_VERSIONS else ""
        if unsupported:
            self.automatic_flow = False
            QMessageBox.warning(self, "RPG Maker", unsupported)
            return
        reuse = self.reuse_check.isChecked()
        memories = {"rpgm": rpgm_memory, "godot": godot_memory}.get(engine)
        if memories and reuse and memories.has_memory(Path(project)):
            choice = self.confirm_rpgm_memory() if engine == "rpgm" else self.confirm_rpgm_memory("Godot")
            if choice is None:
                self.automatic_flow = False
                return
            reuse = choice
        identity_conflict = translation_memory_identity_conflict(project) if engine == "renpy" and reuse else None
        if identity_conflict:
            answer = QMessageBox.warning(self, "Possível conflito de memória", identity_conflict + "\n\nReutilizar e atualizar esta memória mesmo assim?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                self.automatic_flow = False
                return
        workspace = engine_workspace_dir(engine, preview_workspace_root())
        if workspace.exists() and any(workspace.iterdir()):
            if QMessageBox.question(self, "Arquivos existentes", f"A exportação pode substituir arquivos existentes em:\n{workspace}\n\nContinuar?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self.automatic_flow = False
                return
        if engine == "unity":
            selected = self.unity_tables.currentData() if getattr(self, "unity_tables_project", None) == str(Path(project).resolve()) else ""
            set_unity_selected_table_for_project(project, selected or None)
        godot_seed = None
        if engine == "godot" and reuse and not godot_memory.has_memory(Path(project)):
            godot_seed = godot_core.latest_copy(Path(project), workspace)
            if godot_seed and QMessageBox.question(
                self, "Memória Godot", "Aproveitar os textos da última cópia jogável para iniciar a memória?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
            ) != QMessageBox.Yes:
                godot_seed = None
        self.export_engine = engine
        self.export_language = self.language_input.text().strip() if engine == "renpy" else ""
        if engine == "renpy":
            self.settings.setValue("renpy/language", self.export_language)
        self.export_project = None
        self.last_import_scope = None
        self.pending_export_project = project
        self.remember_project(project, self.export_engine)
        self.open_imported_game_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.open_export_button.setEnabled(False)
        self.open_export_folder_button.setEnabled(False)
        self.generated_path = None
        self.pending_txt = None
        if self.export_engine in ("renpy", "rpgm", "godot"):
            self.settings.remove(f"translation/last_{self.export_engine}_export")
        self.export_status.setText("Exportando textos. Aguarde...")
        self.translation_status.setText("Exportando textos. Aguarde...")
        self.export_thread = QThread(self)
        excluded = self.renpy_excluded_folders(project) if self.export_engine == "renpy" else []
        self.export_worker = ExportWorker(
            self.export_engine, project, reuse, self.export_language, bool(identity_conflict), excluded,
            plugin_labels=engine == "rpgm" and self.plugin_labels_check.isChecked(),
            godot_seed=godot_seed,
        )
        self.export_worker.moveToThread(self.export_thread)
        self.export_thread.started.connect(self.export_worker.run)
        self.export_worker.finished.connect(self.export_complete)
        self.export_worker.finished.connect(self.export_thread.quit)
        self.export_worker.finished.connect(self.export_worker.deleteLater)
        self.export_thread.finished.connect(self.export_worker_stopped)
        self.export_thread.finished.connect(self.export_thread.deleteLater)
        self.refresh_export_context()
        self.export_thread.start()

    def confirm_rpgm_memory(self, engine_name="RPG Maker") -> bool | None:
        dialog = QMessageBox(QMessageBox.Question, f"Memória {engine_name}",
                             "Há traduções salvas para este jogo. Quer reaproveitá-las nesta exportação?",
                             QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, self)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setInformativeText("Se exportar sem a memória, ela não será lida nem atualizada neste fluxo.")
        dialog.button(QMessageBox.Yes).setText("Usar memória")
        dialog.button(QMessageBox.No).setText("Exportar sem memória")
        dialog.button(QMessageBox.Cancel).setText("Cancelar")
        dialog.setDefaultButton(QMessageBox.Yes)
        answer = dialog.exec()
        if answer == QMessageBox.Cancel:
            return None
        return answer == QMessageBox.Yes

    @Slot()
    def export_worker_stopped(self) -> None:
        self.export_thread = None
        self.refresh_export_context()

    @Slot(object)
    def export_complete(self, result: object) -> None:
        self.export_button.setEnabled(True)
        if not result.success:
            self.automatic_flow = False
            self.export_status.setText(result.message)
            self.translation_status.setText(result.message)
            QMessageBox.warning(self, "Exportação", result.message)
            return
        self.generated_path = engine_workspace_dir(self.export_engine, preview_workspace_root()) / translation_filename_for_engine(self.export_engine)
        self.export_project = self.pending_export_project
        if self.export_engine in ("renpy", "rpgm", "godot"):
            self.settings.setValue(f"translation/last_{self.export_engine}_export", self._translation_scope())
        if self.export_engine == "godot":
            self.settings.remove("godot/review draft")
        self.translated_input.setText(str(self.generated_path) if self.export_engine not in ("rpgm", "godot") else "")
        if self._rpgm_memory_only() or self._godot_memory_only():
            self.translated_input.setText(str(self.generated_path))
        if self.export_engine in ("rpgm", "godot") and result.report:
            result.message += (f" Total: {result.report['total']}; reaproveitados: {result.report['reused']}; "
                               f"para traduzir: {result.report['new']}.")
            if not result.report["new"]:
                result.message += " Nenhum texto novo. Continue diretamente para a importação."
            top = sorted(result.report["files"], key=lambda item: item["new"], reverse=True)
            pending = [f"{item['path']}: {item['new']}" for item in top[:5] if item["new"]]
            if pending:
                result.message += "\nArquivos com mais textos para traduzir: " + "; ".join(pending) + "."
        self.export_status.setText("\n".join([result.message, *result.warnings, f"TXT: {self.generated_path}"]))
        self.translation_status.setText(f"TXT exportado: {self.generated_path}")
        self.refresh_export_context()
        if self.export_engine == "renpy" and result.report:
            report = result.report
            top = sorted(report["files"], key=lambda item: item["new"], reverse=True)
            top = [item for item in top if item["new"]][:10]
            summary = (f"Total: {report['total']}\nReaproveitadas: {report['reused']}\n"
                       f"Novas ou alteradas: {report['new']}\n\nTXT: {self.generated_path}")
            if report.get("protected_titles"):
                summary += "\n\nO título original do jogo foi preservado."
            if top:
                summary += "\n\nArquivos com mais falas novas ou alteradas:\n" + "\n".join(f"{item['path']}: {item['new']}" for item in top)
            if self.automatic_flow:
                def confirm_and_continue() -> None:
                    if QMessageBox.question(self, "Resumo da exportação", summary + "\n\nContinuar o fluxo automático?", QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
                        self.automatic_flow = False
                        return
                    counts = expected_new_counts_from_plan(self.generated_path.parent)
                    if counts is not None and sum(counts.values()) == 0:
                        self.start_import()
                    else:
                        self.start_local_translation()
                self.export_thread.finished.connect(lambda: QTimer.singleShot(0, confirm_and_continue))
            else:
                QMessageBox.information(self, "Resumo da exportação", summary)
            return
        if self.automatic_flow:
            counts = expected_new_counts_from_plan(self.generated_path.parent) if self.export_engine == "renpy" else None
            if self._godot_memory_only():
                def confirm_godot_copy():
                    if QMessageBox.question(self, "Memória Godot", "Todos os textos vieram da memória. Gerar a cópia jogável?",
                                            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                        self.start_import()
                    else:
                        self.automatic_flow = False
                self.export_thread.finished.connect(lambda: QTimer.singleShot(0, confirm_godot_copy))
            elif self._rpgm_memory_only() or (counts is not None and sum(counts.values()) == 0):
                self.export_thread.finished.connect(lambda: QTimer.singleShot(0, self.start_import))
            else:
                self.export_thread.finished.connect(lambda: QTimer.singleShot(0, self.start_local_translation))

    def open_export(self) -> None:
        if self.generated_path and self.generated_path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.generated_path)))

    def open_export_folder(self) -> None:
        if self.generated_path and self.generated_path.parent.is_dir():
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.generated_path.parent))):
                QMessageBox.warning(self, "Pasta do TXT", "Não foi possível abrir a pasta do TXT.")

    def closeEvent(self, event) -> None:
        if self.lint_process is not None:
            QMessageBox.information(self, "Verificação em andamento", "Aguarde a verificação do SDK terminar antes de fechar.")
            event.ignore()
            return
        if self.translation_thread is not None and self.translation_thread.isRunning():
            QMessageBox.information(self, "Tradução em andamento", "Cancele ou aguarde a tradução local antes de fechar.")
            event.ignore()
            return
        if self.scan_thread is not None and self.scan_thread.isRunning():
            QMessageBox.information(self, "Busca em andamento", "Aguarde a busca por jogos terminar antes de fechar.")
            event.ignore()
            return
        if (self.export_thread is not None and self.export_thread.isRunning()) or (self.import_thread is not None and self.import_thread.isRunning()):
            QMessageBox.information(self, "Exportação em andamento", "Aguarde a exportação terminar antes de fechar.")
            event.ignore()
            return
        if self.review_page.thread is not None or self.rpgm_review_page.thread is not None:
            QMessageBox.information(self, "Revisão", "Aguarde a leitura dos arquivos de revisão terminar.")
            event.ignore()
            return
        if not self.review_page.confirm_leave() or not self.rpgm_review_page.confirm_leave() or not self.godot_review.confirm_leave():
            event.ignore()
            return
        super().closeEvent(event)

    def _build_placeholder_page(self, title: str, message: str) -> QWidget:
        page, layout = self._page_shell(title, message)
        panel = QFrame()
        panel.setObjectName("card")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(22, 20, 22, 20)
        phase = QLabel("EM MIGRAÇÃO GRADUAL")
        phase.setObjectName("eyebrow")
        panel_layout.addWidget(phase)
        detail = QLabel("Esta tela será conectada ao mesmo núcleo Python já usado pela versão estável.")
        detail.setWordWrap(True)
        panel_layout.addWidget(detail)
        layout.addWidget(panel)
        layout.addStretch()
        return page

    def _build_memory_page(self) -> QWidget:
        page, layout = self._page_shell(
            "Memórias de tradução",
            "Acompanhe e mantenha as traduções reaproveitáveis sem alterar arquivos dos jogos.",
        )
        filters = QHBoxLayout()
        filters.addWidget(QLabel("Engine"))
        self.memory_engine = QComboBox()
        self.memory_engine.addItem("Ren'Py", "renpy")
        self.memory_engine.addItem("RPG Maker", "rpgm")
        self.memory_engine.addItem("Godot", "godot")
        self.memory_engine.currentIndexChanged.connect(self.refresh_memory_table)
        filters.addWidget(self.memory_engine)
        filters.addStretch()
        layout.addLayout(filters)
        self.memory_location = QLabel()
        self.memory_location.setObjectName("muted")
        self.memory_location.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.memory_location)
        self.memory_summary = QLabel()
        self.memory_summary.setObjectName("muted")
        layout.addWidget(self.memory_summary)
        self.memory_table = QTableWidget(0, 6)
        self.memory_table.setHorizontalHeaderLabels(["Jogo", "Textos", "Criada", "Atualizada", "Tamanho", "Estado"])
        self.memory_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.memory_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.memory_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.memory_table.verticalHeader().setVisible(False)
        header = self.memory_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for index in range(1, 6):
            header.setSectionResizeMode(index, QHeaderView.ResizeToContents)
        layout.addWidget(self.memory_table, 1)
        buttons = QHBoxLayout()
        refresh = QPushButton("Atualizar")
        refresh.setObjectName("primary")
        refresh.clicked.connect(self.refresh_memory_data)
        buttons.addWidget(refresh)
        open_file = QPushButton("Abrir memória")
        open_file.clicked.connect(self.open_selected_memory)
        buttons.addWidget(open_file)
        open_folder = QPushButton("Abrir pasta")
        open_folder.clicked.connect(self.open_memory_folder)
        buttons.addWidget(open_folder)
        backup = QPushButton("Salvar cópia...")
        backup.clicked.connect(self.backup_selected_memory)
        buttons.addWidget(backup)
        delete = QPushButton("Excluir selecionada")
        delete.setObjectName("danger")
        delete.clicked.connect(self.delete_selected_memory)
        buttons.addWidget(delete)
        buttons.addStretch()
        layout.addLayout(buttons)
        return page

    def show_page(self, index: int, *, load_review: bool = True) -> bool:
        current = self.stack.currentIndex()
        review = {PAGE_REVIEW: self.review_page, PAGE_RPGM_REVIEW: self.rpgm_review_page, PAGE_GODOT_REVIEW: self.godot_review}.get(current)
        if review is not None and index != current and not review.confirm_leave():
            for item, button in enumerate(self.nav_buttons):
                button.setChecked(item == current)
            return False
        self.stack.setCurrentIndex(index)
        for item, button in enumerate(self.nav_buttons):
            button.setChecked(item == index)
        self.breadcrumb.setText(self.nav_buttons[index].text().upper())
        if index in (PAGE_EXPORT, PAGE_TRANSLATE, PAGE_IMPORT):
            if self.engine_combo.currentData() == "godot":
                self._recover_godot_export()
            self.refresh_export_context()
        if index == PAGE_IMPORT:
            self.try_restore_import_export()
        if index == PAGE_MEMORY and current != PAGE_MEMORY:
            self.select_memory_engine(self.engine_combo.currentData())
            self.refresh_memory_table()
        if index == PAGE_REVIEW and load_review and current != PAGE_REVIEW:
            self.load_review_page()
        if index == PAGE_RPGM_REVIEW and load_review and current != PAGE_RPGM_REVIEW:
            self.load_rpgm_review_page(bool(self.rpgm_review_page.mode.currentIndex()))
        if index == PAGE_GODOT_REVIEW and load_review and current != PAGE_GODOT_REVIEW:
            self.load_godot_review()
        return True

    def apply_theme(self, theme: str) -> None:
        self.theme = theme if theme in {LIGHT_THEME, DARK_THEME} else LIGHT_THEME
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(theme_stylesheet(self.theme))
            palette = app.palette()
            palette.setColor(QPalette.Window, QColor("#151a1b" if self.theme == DARK_THEME else "#f3f0e7"))
            app.setPalette(palette)
        self.theme_button.setText("☀" if self.theme == DARK_THEME else "☾")
        self.theme_button.setToolTip("Usar tema claro" if self.theme == DARK_THEME else "Usar tema escuro")
        self.settings.setValue(THEME_KEY, self.theme)

    def toggle_theme(self) -> None:
        self.apply_theme(DARK_THEME if self.theme == LIGHT_THEME else LIGHT_THEME)

    def refresh_memory_data(self) -> None:
        try:
            renpy_memories = list_translation_memories()
        except OSError as exc:
            QMessageBox.critical(self, "Memórias Ren'Py", f"Não foi possível listar as memórias:\n{exc}")
            return
        total_phrases = sum(item.entries_count for item in renpy_memories)
        self._update_metric_card(self.memory_count_card, str(len(renpy_memories)))
        self._update_metric_card(self.phrase_count_card, f"{total_phrases:,}".replace(",", "."))
        if self.stack.currentIndex() == PAGE_MEMORY:
            self.refresh_memory_table(renpy_memories=renpy_memories)

    def select_memory_engine(self, engine: str) -> None:
        index = self.memory_engine.findData(engine)
        if index >= 0:
            previous = self.memory_engine.blockSignals(True)
            self.memory_engine.setCurrentIndex(index)
            self.memory_engine.blockSignals(previous)

    def open_memory_manager(self, engine: str) -> None:
        if self.show_page(PAGE_MEMORY) and self.memory_engine.currentData() != engine:
            self.select_memory_engine(engine)
            self.refresh_memory_table()

    def memory_folder(self) -> Path:
        memory = self.memory_store()
        return memory.memory_root() if memory else translation_memory_root()

    def memory_store(self):
        return {"rpgm": rpgm_memory, "godot": godot_memory}.get(self.memory_engine.currentData())

    def refresh_memory_table(self, *_args, renpy_memories=None) -> None:
        try:
            if memory := self.memory_store():
                self.memory_rows = memory.list_memories()
            else:
                self.memory_rows = list_translation_memories() if renpy_memories is None else renpy_memories
        except OSError as exc:
            QMessageBox.critical(self, "Memórias", f"Não foi possível listar as memórias:\n{exc}")
            self.memory_rows = []
        self.memory_location.setText(f"Pasta: {self.memory_folder()}")
        self.memory_summary.setText(
            f"{len(self.memory_rows)} memória(s) · {sum(item.entries_count for item in self.memory_rows)} texto(s)"
            if self.memory_rows else "Nenhuma memória encontrada para esta engine."
        )
        self.memory_table.clearSelection()
        self.memory_table.setRowCount(len(self.memory_rows))
        for row, memory in enumerate(self.memory_rows):
            values = [
                memory.game_key,
                str(memory.entries_count),
                format_timestamp(memory.created_at),
                format_timestamp(memory.updated_at),
                format_size(memory.size_bytes),
                "Íntegra" if memory.is_valid else "JSON inválido",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.UserRole, str(memory.path))
                self.memory_table.setItem(row, column, item)

    @staticmethod
    def _update_metric_card(card: Card, value: str) -> None:
        for label in card.findChildren(QLabel):
            if label.objectName() == "metric":
                label.setText(value)
                return

    def selected_memory(self) -> RenpyTranslationMemoryInfo | None:
        selected = self.memory_table.selectionModel().selectedRows()
        if not selected:
            QMessageBox.information(self, "Memórias", "Selecione uma memória na lista.")
            return None
        return self.memory_rows[selected[0].row()]

    def open_selected_memory(self) -> None:
        memory = self.selected_memory()
        if memory:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(memory.path)))

    def open_memory_folder(self) -> None:
        folder = self.memory_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        except OSError as exc:
            QMessageBox.critical(self, "Abrir pasta", str(exc))

    def backup_selected_memory(self) -> None:
        memory = self.selected_memory()
        if memory is None:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Salvar cópia da memória",
            str(downloads_directory() / memory.path.name),
            "Memória de tradução (*.json)",
        )
        if not filename:
            return
        try:
            memory_store = self.memory_store()
            backup = memory_store.backup_memory if memory_store else backup_translation_memory
            backup_path = backup(memory.path, filename)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Salvar cópia", str(exc))
            return
        QMessageBox.information(self, "Cópia salva", f"Memória salva em:\n{backup_path}")

    def delete_selected_memory(self) -> None:
        if self.review_operations_busy():
            QMessageBox.warning(self, "Operação em andamento", "Aguarde a operação atual terminar antes de excluir uma memória.")
            return
        memory = self.selected_memory()
        if memory is None:
            return
        answer = QMessageBox.warning(
            self,
            "Excluir memória",
            (
                f"Excluir permanentemente a memória de '{memory.game_key}'?\n\n"
                f"Textos armazenados: {memory.entries_count}\n"
                "Os arquivos do jogo não serão alterados."
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            memory_store = self.memory_store()
            delete = memory_store.delete_memory if memory_store else delete_translation_memory
            delete(memory.path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Excluir memória", str(exc))
            return
        self.refresh_memory_data()
        self.refresh_library()
        self.refresh_export_context()


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setFont(QFont("Bahnschrift", 10))
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
