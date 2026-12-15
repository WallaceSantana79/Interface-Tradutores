from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QEventLoop, QMimeData, QPoint, QPointF, QSettings, Qt, QTimer, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QApplication, QMessageBox
    from qt_preview import MainWindow, scan_game_folders
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class PreviewExportTests(unittest.TestCase):
    def test_sdk_lint_requires_confirmation_and_receives_project(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}):
                window = MainWindow()
                window.project_input.setText(tmp)
                launcher = MagicMock()
                launcher.exe_path = Path(tmp) / "renpy.exe"
                process = MagicMock()
                with patch("qt_preview.detectar_versao_renpy", return_value="8.5.2"), patch("qt_preview.listar_launchers", return_value=[launcher]), patch("qt_preview.selecionar_launcher_compativel", return_value=launcher), patch("qt_preview.QMessageBox.question", return_value=QMessageBox.Yes), patch("qt_preview.QProcess", return_value=process):
                    window.run_renpy_lint()
                args = process.start.call_args.args
                self.assertEqual(args[0], str(launcher.exe_path))
                self.assertEqual(args[1][0], str(Path(tmp).resolve()))
                self.assertEqual(args[1][1], "lint")
                window.lint_process = None
                window.close()
                app.processEvents()

    def test_renpy_review_can_be_cancelled_before_import(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}):
                project = Path(tmp) / "Game"
                tl = project / "game" / "tl" / "portuguese"
                tl.mkdir(parents=True)
                (tl / "script.rpy").write_text('# e "This is a longer untranslated sentence"\ne "This is a longer untranslated sentence"\n', encoding="utf-8")
                from translator_core.orchestrator import exportar
                from qt_preview import preview_workspace_root
                self.assertTrue(exportar("renpy", project, preview_workspace_root()).success)
                txt = preview_workspace_root() / "renpy" / "all_translations.txt"
                window = MainWindow()
                def reject_review():
                    dialog = app.activeModalWidget()
                    self.assertIsNotNone(dialog)
                    dialog.reject()
                QTimer.singleShot(0, reject_review)
                self.assertFalse(window.confirm_renpy_review(str(project), str(txt)))
                self.assertIn("longer untranslated", (tl / "script.rpy").read_text(encoding="utf-8"))
                window.close()

    def test_renpy_folder_filters_are_remembered_for_game(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            settings_path = str(Path(tmp) / "settings.ini")
            project = Path(tmp) / "Example v0.4 pc"
            (project / "game" / "tl" / "portuguese" / "gallery").mkdir(parents=True)
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", side_effect=lambda *_: QSettings(settings_path, QSettings.IniFormat)):
                window = MainWindow()
                window.project_input.setText(str(project))
                def select_folder():
                    from PySide6.QtWidgets import QDialog, QListWidget
                    dialog = app.activeModalWidget()
                    self.assertIsInstance(dialog, QDialog)
                    listing = dialog.findChild(QListWidget)
                    listing.item(0).setCheckState(Qt.Checked)
                    dialog.accept()
                QTimer.singleShot(0, select_folder)
                window.choose_renpy_excluded_folders()
                self.assertEqual(window.renpy_excluded_folders(str(project)), ["gallery"])
                self.assertEqual(window.renpy_excluded_folders(str(Path(tmp) / "Example v0.5 pc")), ["gallery"])
                self.assertEqual(window.renpy_excluded_folders(str(Path(tmp) / "Different Game")), [])
                self.assertIn("gallery", window.folder_filter_status.text())
                window.close()
    def test_unity_controls_follow_selected_engine(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", side_effect=lambda *_: QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)):
                window = MainWindow()
                window.show()
                window.show_page(1)
                app.processEvents()
                for engine, hidden in (("renpy", True), ("unity", False), ("rpgm", True), ("unity", False)):
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData(engine))
                    app.processEvents()
                    self.assertEqual(window.unity_controls.isHidden(), hidden)
                    self.assertEqual(window.unity_tables.isVisible(), not hidden)
                window.close()
                app.processEvents()

    def test_import_preferences_persist_between_windows(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            settings_path = str(Path(tmp) / "settings.ini")
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", side_effect=lambda *_: QSettings(settings_path, QSettings.IniFormat)):
                first = MainWindow()
                self.assertTrue(first.backup_check.isChecked())
                self.assertFalse(first.force_language_check.isChecked())
                first.backup_check.setChecked(False)
                first.force_language_check.setChecked(True)
                first.settings.sync()
                first.close()
                second = MainWindow()
                self.assertFalse(second.backup_check.isChecked())
                self.assertTrue(second.force_language_check.isChecked())
                second.close()
                app.processEvents()

    def test_preparation_closes_started_process_after_version_is_detected(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}):
                window = MainWindow()
                window.project_input.setText(tmp)
                process = MagicMock()
                process.poll.return_value = None
                window.game_process = process
                window.game_project = Path(tmp)
                window.game_started_at = 0
                with patch("qt_preview.detectar_versao_renpy", return_value="8.5.2"), patch("qt_preview.time.monotonic", return_value=4):
                    window.check_preparation_game()
                process.terminate.assert_called_once()
                self.assertIn("8.5.2", window.preparation_status.text())
                window.close()
                app.processEvents()

    def test_scan_recognizes_immediate_game_folders_only(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            (root / "Renpy" / "renpy").mkdir(parents=True)
            (root / "Renpy" / "game").mkdir()
            (root / "Rpg" / "www" / "data").mkdir(parents=True)
            (root / "Rpg" / "www" / "data" / "System.json").write_text("{}", encoding="utf-8")
            (root / "Unity" / "Game_Data").mkdir(parents=True)
            (root / "Other").mkdir()
            found, warnings = scan_game_folders([str(root), str(root / "missing")])
            self.assertEqual({(Path(path).name, engine) for path, engine in found}, {("Renpy", "renpy"), ("Rpg", "rpgm"), ("Unity", "unity")})
            self.assertEqual(len(warnings), 1)

    def test_library_game_launches_on_double_click(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}):
                window = MainWindow()
                window.projects = []
                window.remember_project(tmp, "renpy")
                executable = Path(tmp) / "game.exe"
                executable.touch()
                with patch("qt_preview.detectar_executavel_jogo", return_value=executable), patch("qt_preview.abrir_processo_jogo") as launch:
                    window.library.itemDoubleClicked.emit(window.library.item(0))
                launch.assert_called_once_with(executable, Path(tmp))
                window.close()
                app.processEvents()

    def test_launcher_without_version_shows_guidance(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}):
                window = MainWindow()
                window.project_input.setText(tmp)
                with patch("qt_preview.detectar_versao_renpy", return_value=None), patch("qt_preview.QMessageBox.information") as info:
                    window.open_renpy_launcher()
                self.assertIn("não detectada", info.call_args.args[1])
                window.close()
                app.processEvents()

    def test_drop_project_folder_on_window_and_path_field(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}):
                window = MainWindow()
                window.show_page(1)
                mime = QMimeData()
                mime.setUrls([QUrl.fromLocalFile(tmp)])
                for target in (window, window.project_input):
                    window.project_input.clear()
                    drag = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                    QApplication.sendEvent(target, drag)
                    drop = QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
                    QApplication.sendEvent(target, drop)
                    self.assertTrue(drop.isAccepted())
                    self.assertEqual(Path(window.project_input.text()), Path(tmp))
                window.close()
                app.processEvents()

    def test_export_renpy_in_separate_workspace(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}):
                project = Path(tmp) / "Game"
                tl = project / "game" / "tl" / "portuguese"
                tl.mkdir(parents=True)
                (tl / "script.rpy").write_text('# e "Hello"\ne "Hello"\n', encoding="utf-8")
                window = MainWindow()
                window.project_input.setText(str(project))
                with patch("qt_preview.QMessageBox.information"):
                    window.start_export()
                    loop = QEventLoop()
                    window.export_thread.finished.connect(loop.quit)
                    QTimer.singleShot(10000, loop.quit)
                    loop.exec()
                    app.processEvents()
                self.assertIsNotNone(window.generated_path)
                self.assertIn("Hello", window.generated_path.read_text(encoding="utf-8-sig"))
                self.assertEqual(window.generated_path, Path(tmp) / "InterfaceTradutores" / "workspace" / "renpy" / "all_translations.txt")
                translated = window.generated_path.read_text(encoding="utf-8-sig").replace("Hello", "Ola")
                window.generated_path.write_text(translated, encoding="utf-8-sig")
                with patch("qt_preview.QMessageBox.information"), patch("qt_preview.QMessageBox.warning", return_value=QMessageBox.Yes), patch("qt_preview.QMessageBox.critical"):
                    window.start_import()
                    self.assertIsNotNone(window.import_thread)
                    import_loop = QEventLoop()
                    window.import_thread.finished.connect(import_loop.quit)
                    QTimer.singleShot(10000, import_loop.quit)
                    import_loop.exec()
                    app.processEvents()
                self.assertIn('e "Ola"', (tl / "script.rpy").read_text(encoding="utf-8-sig"))
                window.close()
