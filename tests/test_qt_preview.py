from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QEventLoop, QMimeData, QPoint, QPointF, QSettings, QThread, Qt, QTimer, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent, QWheelEvent
    from PySide6.QtWidgets import QApplication, QAbstractItemView, QDialogButtonBox, QMessageBox, QTabWidget
    from qt_preview import MainWindow, scan_game_folders
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class PreviewExportTests(unittest.TestCase):
    def test_rpgm_review_opens_blocking_row_and_valid_txt_imports_directly(self) -> None:
        import json
        from qt_preview import PAGE_IMPORT, PAGE_RPGM_REVIEW
        from translator_core.orchestrator import exportar

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            project = root / "RPG game"
            data = project / "data"
            data.mkdir(parents=True)
            source = data / "Map005.json"
            original = json.dumps({"events": [None, {"pages": [{"list": [
                {"code": 401, "parameters": ["Before."]},
                {"code": 401, "parameters": ["Hello \\V[1]."]},
            ]}]}]}).encode()
            source.write_bytes(original)
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch(
                "qt_preview.QSettings", return_value=QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            ):
                window = MainWindow()
                try:
                    window.project_input.setText(str(project))
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData("rpgm"))
                    self.assertFalse(window.nav_buttons[PAGE_RPGM_REVIEW].isHidden())
                    workspace = window.rpgm_review_workspace()
                    result = exportar("rpgm", project, workspace.parent, rpgm_safe_only=True)
                    self.assertTrue(result.success, result.message)
                    window.export_project, window.export_engine = str(project), "rpgm"
                    window.generated_path = workspace / "rpgm_translations.txt"
                    txt = workspace / "translated.txt"
                    txt.write_text(window.generated_path.read_text(encoding="utf-8").replace("Hello [PLACEHOLDER_0].", "Ola."), encoding="utf-8")
                    window.translated_input.setText(str(txt))
                    window.show_page(PAGE_IMPORT)
                    with patch("qt_preview.choose_issue", side_effect=lambda *args: args[2][0]), patch("qt_preview.ImportWorker") as worker:
                        window.start_import()
                        worker.assert_not_called()
                    page = window.rpgm_review_page
                    self.assertEqual(window.stack.currentIndex(), PAGE_RPGM_REVIEW)
                    self.assertTrue(page.only_blocking.isChecked())
                    self.assertIn("Mapa 5", page.location.text())
                    self.assertIn("V[1]", page.issues[0].reason)
                    self.assertEqual(page.context_fields[0][2].toPlainText(), "Before.")
                    page.translation.setPlainText("Ola [PLACEHOLDER_0].")
                    self.assertTrue(page.save())
                    self.assertEqual(source.read_bytes(), original)
                    window.show_page(PAGE_IMPORT)
                    with patch("qt_preview.choose_issue") as popup, patch("qt_preview.QThread") as thread, patch("qt_preview.ImportWorker"):
                        window.start_import()
                        popup.assert_not_called()
                        thread.return_value.start.assert_called_once()
                    window.import_thread = None
                finally:
                    window.close()
                    app.processEvents()

    def test_rpgm_memory_manager_and_export_confirmation(self) -> None:
        from translator_core import rpgm_memory
        from qt_preview import PAGE_MEMORY

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            project = root / "Farm-v1.1"
            data = project / "data"
            data.mkdir(parents=True)
            system = data / "System.json"
            original = b'{"gameTitle":"Farm Test","terms":{"commands":["Save"]}}'
            system.write_bytes(original)
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch(
                "qt_preview.QSettings", return_value=QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            ):
                memory = rpgm_memory.memory_path(project, data)
                rpgm_memory.update_memory(memory, {"x": [["Save", [], "", None]]}, {"x": ["Salvar"]}, title="Farm Test")
                renpy = root / "renpy" / "other.json"
                renpy.parent.mkdir()
                renpy.write_text('{"entries":{}}', encoding="utf-8")
                window = MainWindow()
                try:
                    window.project_input.setText(str(project))
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData("rpgm"))
                    window.show_page(PAGE_MEMORY)
                    self.assertEqual(window.memory_engine.currentData(), "rpgm")
                    self.assertEqual(window.memory_table.rowCount(), 1)
                    self.assertEqual(window.memory_table.item(0, 0).text(), "Farm Test")
                    window.memory_engine.setCurrentIndex(window.memory_engine.findData("renpy"))
                    self.assertEqual(window.memory_table.item(0, 0).text(), "other")
                    window.open_memory_manager("rpgm")
                    window.memory_table.selectRow(0)
                    with patch("qt_preview.QDesktopServices.openUrl", return_value=True) as opened:
                        window.open_selected_memory()
                        window.open_memory_folder()
                    self.assertEqual(opened.call_args_list[-2].args, (QUrl.fromLocalFile(str(memory)),))
                    self.assertEqual(opened.call_args_list[-1].args, (QUrl.fromLocalFile(str(memory.parent)),))
                    with patch("qt_preview.QFileDialog.getSaveFileName", return_value=(str(root / "backup"), "")), patch(
                        "qt_preview.QMessageBox.information"
                    ):
                        window.backup_selected_memory()
                    self.assertEqual((root / "backup.json").read_bytes(), memory.read_bytes())
                    window.show_page(2)
                    with patch.object(window, "confirm_rpgm_memory", return_value=None), patch("qt_preview.ExportWorker") as worker:
                        window.start_export()
                        worker.assert_not_called()
                    with patch.object(window, "confirm_rpgm_memory", return_value=False), patch("qt_preview.ExportWorker") as worker, patch(
                        "qt_preview.QThread"
                    ):
                        window.start_export()
                        self.assertFalse(worker.call_args.args[2])
                        self.assertTrue(window.reuse_check.isChecked())
                    window.export_thread = None
                    window.reuse_check.setChecked(False)
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData("renpy"))
                    self.assertTrue(window.reuse_check.isChecked())
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData("rpgm"))
                    self.assertFalse(window.reuse_check.isChecked())
                    window.open_memory_manager("rpgm")
                    window.memory_table.selectRow(0)
                    with patch("qt_preview.QMessageBox.warning", return_value=QMessageBox.Yes):
                        window.delete_selected_memory()
                    self.assertFalse(memory.exists())
                    self.assertTrue(renpy.exists())
                    self.assertEqual(system.read_bytes(), original)
                    self.assertEqual(window.memory_table.rowCount(), 0)
                finally:
                    window.close()
                    app.processEvents()

    def test_rpgm_workflow_filters_renpy_options_and_stale_exports(self) -> None:
        from translator_core.unofficial_translate import ARGOS_LOCAL, CHROME_LOCAL, GOOGLE_JSON

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            settings.setValue("translation/provider", CHROME_LOCAL)
            with patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    window.project_input.setText(str(root))
                    rpgm = window.engine_combo.findData("rpgm")
                    window.engine_combo.setCurrentIndex(rpgm)
                    self.assertEqual(window.translation_provider.currentData(), ARGOS_LOCAL)
                    for provider in ("ollama", GOOGLE_JSON, CHROME_LOCAL):
                        self.assertFalse(window.translation_provider.model().item(window.translation_provider.findData(provider)).isEnabled())
                    self.assertFalse(window.reuse_check.isHidden())
                    self.assertIn("RPG Maker", window.reuse_check.text())
                    self.assertFalse(window.nav_buttons[5].isHidden())
                    for widget in (window.force_language_check, window.argos_reuse_google,
                                   window.renpy_settings, window.nav_buttons[7]):
                        self.assertTrue(widget.isHidden())
                    self.assertFalse(window.rpgm_overlay_check.isHidden())
                    self.assertFalse(window.rpgm_backup_button.isHidden())
                    self.assertTrue(window.backup_manager_button.isHidden())
                    self.assertTrue(window.plugin_labels_check.isHidden())
                    compatible = root / "Another MZ game"
                    (compatible / "data").mkdir(parents=True)
                    (compatible / "js").mkdir()
                    (compatible / "data/System.json").write_text('{"gameTitle":"Different title"}', encoding="utf-8")
                    (compatible / "js/plugins.js").write_text(
                        'var $plugins = [{"name":"DSI-ActionableToolingSystem","status":true,'
                        '"parameters":{"staminaLabel:str":"Stamina"}}];', encoding="utf-8"
                    )
                    window.project_input.setText(str(compatible))
                    self.assertFalse(window.plugin_labels_check.isHidden())
                    self.assertFalse(window.plugin_labels_details.isHidden())
                    self.assertFalse(window.plugin_labels_check.isChecked())
                    self.assertIn("fora do TXT", window.plugin_labels_status.text())
                    window.plugin_labels_check.setChecked(True)
                    self.assertIn("próxima exportação", window.plugin_labels_status.text())
                    window.project_input.setText(str(root))
                    self.assertTrue(window.plugin_labels_check.isHidden())
                    self.assertTrue(window.plugin_labels_details.isHidden())
                    self.assertFalse(window.plugin_labels_check.isChecked())
                    window.project_input.setText(str(compatible))
                    self.assertTrue(window.plugin_labels_check.isChecked())
                    window.project_input.setText(str(root))
                    self.assertFalse(window.translate_button.isEnabled())
                    self.assertFalse(window.import_button.isEnabled())

                    source = root / "rpgm_translations.txt"
                    source.write_text("=== ARQUIVO_000 ===\nHello.\n", encoding="utf-8")
                    (root / "rpgm_safe_export.json").write_text("{}", encoding="utf-8")
                    window.generated_path = source
                    window.export_engine, window.export_project = "rpgm", str(root)
                    window.show_page(3)
                    self.assertTrue(window.translate_button.isEnabled())
                    with patch("qt_preview.model_ready", return_value=True), patch.object(window, "_launch_translation") as launch:
                        window.translate_button.click()
                        launch.assert_called_once_with(ARGOS_LOCAL, window.ollama_model.text().strip())
                        self.assertFalse(window.active_argos_config.reuse_google)
                    window.project_input.setText(str(root / "another game"))
                    self.assertFalse(window.translate_button.isEnabled())
                    self.assertFalse(window.import_button.isEnabled())
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData("renpy"))
                    self.assertEqual(window.translation_provider.currentData(), CHROME_LOCAL)
                    self.assertFalse(window.force_language_check.isHidden())
                    self.assertTrue(window.rpgm_overlay_check.isHidden())
                    self.assertTrue(window.rpgm_backup_button.isHidden())
                    self.assertFalse(window.backup_manager_button.isHidden())
                finally:
                    window.close()
                    app.processEvents()

    def test_rpgm_app_exports_translates_and_imports_with_argos(self) -> None:
        import json
        from translator_core.unofficial_translate import ARGOS_LOCAL

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            game = root / "MZ game"
            data = game / "data"
            data.mkdir(parents=True)
            path = data / "Map001.json"
            event = {"pages": [{"list": [{"code": 401, "parameters": ["Hello \\V[1]."]}]}]}
            source = json.dumps({"events": [None, event]})
            path.write_text(source, encoding="utf-8")
            (data / "System.json").write_text('{"gameTitle":"Example farm"}', encoding="utf-8")
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)

            def wait_for_idle(window, field):
                thread = getattr(window, field)
                self.assertIsNotNone(thread)
                loop = QEventLoop()
                thread.finished.connect(loop.quit)
                QTimer.singleShot(8000, loop.quit)
                loop.exec()
                app.processEvents()
                self.assertIsNone(getattr(window, field))

            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    window.project_input.setText(str(game))
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData("rpgm"))
                    self.assertEqual(window.translation_provider.currentData(), ARGOS_LOCAL)
                    with patch.object(window, "show_import_result"), patch("qt_preview.QMessageBox.information"), patch("qt_preview.QMessageBox.warning") as warning, patch(
                        "qt_preview.model_ready", return_value=True
                    ), patch("qt_preview.QMessageBox.question", return_value=QMessageBox.Yes), patch(
                        "translator_core.argos_translate._make_translator", return_value=lambda lines: [line.replace("Hello", "Ola") for line in lines]
                    ):
                        with patch.object(window, "confirm_rpgm_memory", return_value=True):
                            window.export_button.click()
                        wait_for_idle(window, "export_thread")
                        self.assertEqual(window.translated_input.text(), "")
                        window.translate_button.click()
                        wait_for_idle(window, "translation_thread")
                        self.assertTrue(window.translated_input.text().endswith(".argos_ptbr.txt"), window.translation_status.text())
                        window.import_button.click()
                        wait_for_idle(window, "import_thread")
                        update = root / "MZ game-v0.2" / "data"
                        update.mkdir(parents=True)
                        (update / "Map001.json").write_text(source, encoding="utf-8")
                        (update / "System.json").write_bytes((data / "System.json").read_bytes())
                        window.project_input.setText(str(update.parent))
                        with patch.object(window, "confirm_rpgm_memory", return_value=True) as confirm:
                            window.export_button.click()
                            confirm.assert_called_once()
                        wait_for_idle(window, "export_thread")
                        self.assertFalse(window.translate_button.isEnabled())
                        self.assertEqual(window.translated_input.text(), str(window.generated_path))
                        window.import_button.click()
                        wait_for_idle(window, "import_thread")
                        self.assertEqual(json.loads((update / "Map001.json").read_bytes()), json.loads(path.read_bytes()))
                        warning.assert_not_called()
                    payload = json.loads(path.read_bytes())
                    self.assertEqual(payload["events"][1]["pages"][0]["list"][0]["parameters"], ["Ola \\V[1]."])
                    self.assertTrue(window.open_imported_game_button.isEnabled())
                    self.assertTrue(window.rpgm_export_report_button.isEnabled())
                    self.assertTrue(window.rpgm_import_report_button.isEnabled())
                    with patch("qt_preview.QDialog.exec") as opened:
                        window.rpgm_export_report_button.click()
                        window.rpgm_import_report_button.click()
                        self.assertEqual(opened.call_count, 2)
                    self.assertFalse(window.rpgm_review_game_button.isHidden())
                    window.rpgm_review_game_button.click()
                    page = window.rpgm_review_page
                    wait_for_idle(page, "thread")
                    self.assertEqual(page.mode.currentIndex(), 0)
                    self.assertIsNone(page.model.doc.txt)
                    self.assertEqual(page.original.toPlainText(), "Hello \\V[1].")
                    self.assertEqual(page.translation.toPlainText(), "Ola [PLACEHOLDER_0].")
                    page.set_mode_controls(True)
                    self.assertTrue(page.original_button.isHidden())
                    page.set_mode_controls(False)
                    self.assertFalse(page.original_button.isHidden())
                    self.assertFalse(page.memory.isChecked())
                    page.translation.setPlainText("Oi [PLACEHOLDER_0].")
                    self.assertTrue(page.save())
                    updated = json.loads((update / "Map001.json").read_bytes())
                    self.assertEqual(updated["events"][1]["pages"][0]["list"][0]["parameters"], ["Oi \\V[1]."])
                finally:
                    window.close()
                    app.processEvents()

    def test_rpgm_library_finds_legacy_but_project_blocks_translation(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            project = root / "Legacy"
            project.mkdir()
            (project / "Game.rgss3a").touch()
            found, warnings = scan_game_folders([str(root)])
            self.assertEqual(found, [(str(project.resolve()), "rpgm")])
            self.assertFalse(warnings)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            with patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    window.remember_project(str(project), "rpgm")
                    card = window.library.item(0).data(Qt.UserRole + 1)
                    self.assertEqual(card["engine"].split(), ["RPGM", "VX", "Ace"])
                    self.assertIn("dados soltos", card["status"])
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData("rpgm"))
                    window.project_input.setText(str(project))
                    self.assertIn("VX Ace", window.rpgm_version_status.text())
                    self.assertFalse(window.export_button.isEnabled())
                    self.assertTrue(window.rpgm_export_report_button.isHidden())
                finally:
                    window.close()
                    app.processEvents()

    def test_vxace_project_exposes_argos_memory_and_review(self) -> None:
        from test_vxace import fake_project

        app = QApplication.instance() or QApplication([])

        def wait_for_idle(window, field):
            thread = getattr(window, field)
            self.assertIsNotNone(thread)
            loop = QEventLoop()
            thread.finished.connect(loop.quit)
            QTimer.singleShot(8000, loop.quit)
            loop.exec()
            app.processEvents()
            self.assertIsNone(getattr(window, field))

        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            project = fake_project(root / "VX Ace project")
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            with patch("qt_preview.QSettings", return_value=settings), patch("qt_preview.preview_workspace_root", return_value=root / "work"), patch.dict(
                os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(root / "memory")}
            ):
                window = MainWindow()
                try:
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData("rpgm"))
                    window.project_input.setText(str(project))
                    self.assertIn("VX Ace", window.rpgm_version_status.text())
                    self.assertTrue(window.export_button.isEnabled())
                    self.assertTrue(window.auto_button.isEnabled())
                    self.assertFalse(window.translate_button.isEnabled())
                    for widget in (window.backup_check,):
                        self.assertTrue(widget.isHidden())
                    self.assertIn("Ruby", window.rpgm_overlay_check.text())
                    self.assertFalse(window.rpgm_overlay_check.isHidden())
                    self.assertFalse(window.reuse_check.isHidden())
                    self.assertFalse(window.rpgm_review_button.isHidden())
                    self.assertFalse(window.rpgm_backup_button.isHidden())
                    self.assertFalse(window.rpgm_export_report_button.isHidden())
                    with patch.object(window, "show_import_result"), patch("qt_preview.QMessageBox.question", return_value=QMessageBox.Yes), patch(
                        "qt_preview.QMessageBox.information"
                    ), patch("qt_preview.QMessageBox.critical") as failure, patch(
                        "qt_preview.QMessageBox.warning", return_value=QMessageBox.Yes
                    ) as warning, patch(
                        "qt_preview.model_ready", return_value=True
                    ), patch("translator_core.argos_translate._make_translator",
                             return_value=lambda lines: [line.replace("Potion", "Pocao") for line in lines]):
                        window.export_button.click()
                        wait_for_idle(window, "export_thread")
                        self.assertTrue(window.rpgm_export_report_button.isEnabled())
                        self.assertTrue(window.translate_button.isEnabled())
                        window.translate_button.click()
                        wait_for_idle(window, "translation_thread")
                        self.assertTrue(window.translated_input.text().endswith(".argos_ptbr.txt"), window.translation_status.text())
                        window.import_button.click()
                        wait_for_idle(window, "import_thread")
                        self.assertTrue(window.rpgm_import_report_button.isEnabled())
                        self.assertTrue(window.open_imported_game_button.isEnabled())
                        self.assertIn(b"Pocao", (project / "Data/Items.rvdata2").read_bytes())
                        window.rpgm_review_game_button.click()
                        wait_for_idle(window.rpgm_review_page, "thread")
                        page = window.rpgm_review_page
                        self.assertEqual((page.original.toPlainText(), page.translation.toPlainText()), ("Potion", "Pocao"))
                        failure.assert_not_called()
                        warning.assert_not_called()
                finally:
                    window.close()
                    app.processEvents()

    def test_rpgm_library_shows_runtime_version_and_overlay_is_opt_in(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            project = root / "Example-0.4.2"
            (project / "js").mkdir(parents=True)
            (project / "js/rmmz_core.js").write_text("Utils.RPGMAKER_VERSION = \"1.10.0\";\n", encoding="utf-8")
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            with patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    window.remember_project(str(project), "rpgm")
                    for grid in (True, False):
                        window.set_library_view(grid)
                        self.assertEqual(window.library.item(0).data(Qt.UserRole + 1)["engine"].split(),
                                         ["RPGM", "MZ", "1.10.0"])
                    for engine in ("renpy", "rpgm", "unity"):
                        window.engine_combo.setCurrentIndex(window.engine_combo.findData(engine))
                        self.assertEqual(window.rpgm_overlay_check.isHidden(), engine != "rpgm")
                        self.assertFalse(window.rpgm_overlay_check.isChecked())
                finally:
                    window.close()
                    app.processEvents()

    def test_renpy_diagnostics_button_visibility_and_report_view(self) -> None:
        from PySide6.QtWidgets import QDialog, QPlainTextEdit, QPushButton

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            project = root / "Projeto"
            (project / "game").mkdir(parents=True)
            (project / "renpy").mkdir()
            report = project / "lint.txt"
            report.write_text("game/script.rpy:42 - mensagem de teste", encoding="utf-8")
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            with patch("qt_preview.QSettings", return_value=settings), patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                window = MainWindow()
                try:
                    for engine in ("rpgm", "unity", "renpy"):
                        window.engine_combo.setCurrentIndex(window.engine_combo.findData(engine))
                        self.assertEqual(window.renpy_diagnostics_button.isVisibleTo(window.stack.widget(1)), engine == "renpy")

                    def inspect(dialog):
                        text = dialog.findChild(QPlainTextEdit)
                        self.assertIn("script.rpy:42", text.toPlainText())
                        self.assertTrue(text.isReadOnly())
                        button = next(b for b in dialog.findChildren(QPushButton) if b.text().startswith("Ativar console"))
                        with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.Yes):
                            button.click()
                        self.assertEqual(button.text(), "Desativar console")
                        self.assertTrue((project / "game/zz_interface_tradutores_console.rpy").is_file())

                    with patch.object(QDialog, "exec", inspect):
                        window.open_renpy_diagnostics(project=project, initial_file=report)
                finally:
                    window.close()
                    app.processEvents()

    def test_mod_button_is_visible_only_for_renpy_projects(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            settings = QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)
            with patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    window.show_page(1)
                    for engine in ("unity", "rpgm", "renpy"):
                        window.engine_combo.setCurrentIndex(window.engine_combo.findData(engine))
                        self.assertEqual(window.renpy_mods_button.isVisibleTo(window.stack.widget(1)), engine == "renpy")
                finally:
                    window.close()
                    app.processEvents()

    def test_chrome_mode_is_separate_and_does_not_prompt_to_send_text(self) -> None:
        from translator_core.unofficial_translate import CHROME_LOCAL, checkpoint_path_for

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            settings = QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    source = Path(tmp) / "all_translations.txt"
                    source.write_text("=== ARQUIVO_000 ===\nHello\n", encoding="ascii")
                    window.generated_path = source
                    window.export_engine = "renpy"
                    window.export_project = tmp
                    window.project_input.setText(tmp)
                    checkpoint_path_for(source).write_text("google", encoding="ascii")
                    window.translation_provider.setCurrentIndex(window.translation_provider.findData(CHROME_LOCAL))
                    self.assertEqual(window.provider_details.currentIndex(), 3)
                    self.assertFalse(window.export_pending_button.isEnabled())
                    checkpoint_path_for(source, CHROME_LOCAL).write_text("chrome", encoding="ascii")
                    window.update_translation_recovery()
                    self.assertTrue(window.export_pending_button.isEnabled())
                    with patch("qt_preview.QMessageBox.question") as question, patch.object(window, "_launch_translation") as launch:
                        window.start_local_translation()
                        question.assert_not_called()
                        self.assertEqual(launch.call_args.args[0], CHROME_LOCAL)
                finally:
                    window.close()
                    app.processEvents()

    def test_argos_automatic_flow_allows_review_before_import(self) -> None:
        from translator_core.models import JobResult
        from translator_core.unofficial_translate import ARGOS_LOCAL

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            settings = QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    window.active_translation_provider = ARGOS_LOCAL
                    result = JobResult(True, "Tradução concluída.", generated_files=["translated.argos_ptbr.txt"])
                    with patch.object(window, "start_import") as start_import:
                        window.automatic_flow = True
                        with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.No):
                            window.local_translation_complete(result)
                        app.processEvents()
                        start_import.assert_not_called()
                        self.assertFalse(window.automatic_flow)
                        self.assertEqual(window.translated_input.text(), result.generated_files[0])
                        window.automatic_flow = True
                        window.translation_thread = QThread(window)
                        with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.Yes):
                            window.local_translation_complete(result)
                        start_import.assert_not_called()
                        window.translation_worker_stopped()
                        app.processEvents()
                        start_import.assert_called_once()
                finally:
                    window.close()
                    app.processEvents()

    def test_argos_requires_model_download_consent_and_keeps_google_progress(self) -> None:
        from translator_core.unofficial_translate import ARGOS_LOCAL, checkpoint_path_for

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            settings = QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    source = Path(tmp) / "all_translations.txt"
                    source.write_text("=== ARQUIVO_000 ===\nHello\n", encoding="utf-8")
                    google = checkpoint_path_for(source)
                    google.write_text("google", encoding="utf-8")
                    window.generated_path = source
                    window.export_engine = "renpy"
                    window.export_project = tmp
                    window.project_input.setText(tmp)
                    window.translation_provider.setCurrentIndex(window.translation_provider.findData(ARGOS_LOCAL))
                    self.assertEqual(window.provider_details.currentIndex(), 2)
                    self.assertTrue(window.argos_reuse_google.isEnabled())
                    self.assertFalse(window.export_pending_button.isEnabled())
                    with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.No), patch.object(window, "_launch_translation") as launch:
                        window.start_local_translation()
                        launch.assert_not_called()
                    with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.Yes), patch.object(window, "_launch_translation") as launch:
                        window.start_local_translation()
                        self.assertEqual(launch.call_args.args[0], ARGOS_LOCAL)
                        self.assertTrue(window.active_argos_config.reuse_google)
                        self.assertTrue(window.active_argos_config.allow_download)
                    self.assertEqual(google.read_text(encoding="utf-8"), "google")
                finally:
                    window.close()
                    app.processEvents()

    def test_renpy_recovers_finished_export_for_import_without_checkpoint(self) -> None:
        from translator_core.orchestrator import exportar

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            project = root / "Example"
            folder = project / "game/tl/portuguese"
            folder.mkdir(parents=True)
            (folder / "script.rpy").write_bytes(b'translate portuguese example:\n    # e "Hello."\n    e ""\n')
            workspace = root / "work"
            self.assertTrue(exportar("renpy", project, workspace).success)
            translated = workspace / "renpy/all_translations.argos_ptbr.txt"
            translated.write_bytes((workspace / "renpy/all_translations.txt").read_bytes().replace(b"Hello.", b"Ola."))
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            with patch("qt_preview.QSettings", return_value=settings), patch("qt_preview.preview_workspace_root", return_value=workspace):
                window = MainWindow()
                try:
                    other = root / "Other"
                    other_folder = other / "game/tl/portuguese"
                    other_folder.mkdir(parents=True)
                    (other_folder / "script.rpy").write_bytes((folder / "script.rpy").read_bytes())
                    window.project_input.setText(str(other))
                    window.translated_input.setText(str(translated))
                    window.try_restore_import_export()
                    self.assertFalse(window.import_button.isEnabled())
                    window.project_input.setText(str(project))
                    window.try_restore_import_export()
                    self.assertTrue(window.import_button.isEnabled())
                    self.assertEqual(window.translated_input.text(), str(translated))
                    self.assertEqual(window.export_project, str(project.resolve()))
                    with patch("qt_preview.ImportWorker"), patch("qt_preview.QThread") as thread:
                        window.start_import()
                        thread.return_value.start.assert_called_once()
                    window.import_thread = None
                finally:
                    window.close()
                    app.processEvents()

    def test_restore_export_and_merge_pending_without_writing_to_game(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", return_value=settings):
                from qt_preview import preview_workspace_root
                from translator_core.orchestrator import engine_workspace_dir
                from translator_core.renpy_core import exportar_renpy, importar_renpy
                from translator_core.unofficial_translate import output_path_for, UnofficialTranslateConfig, translate_renpy_unofficial
                from urllib.error import HTTPError

                project = root / "Jogo Ficticio"
                script = project / "game" / "tl" / "portuguese" / "script.rpy"
                script.parent.mkdir(parents=True)
                script.write_text(
                    'translate portuguese scene_1:\n    # "Hello [player]."\n    "Hello [player]."\n\n'
                    'translate portuguese scene_2:\n    # "Goodbye."\n    "Goodbye."\n',
                    encoding="utf-8",
                )
                original = script.read_bytes()
                workspace = engine_workspace_dir("renpy", preview_workspace_root())
                exported = exportar_renpy(project, workspace)
                self.assertTrue(exported.success, exported.message)
                source = workspace / "all_translations.txt"
                window = MainWindow()
                window.export_project = str(project)
                window.export_language = "portuguese"
                scope = window._translation_scope()
                settings.setValue("translation/last_renpy_export", scope)
                with patch("translator_core.unofficial_translate._request_translation", side_effect=["Olá [PLACEHOLDER_0].", HTTPError("url", 429, "limit", {}, None)]):
                    stopped = translate_renpy_unofficial(UnofficialTranslateConfig(source, max_workers=1, batch_size=1, source_scope=scope))
                self.assertFalse(stopped.success)
                window.close()
                window = MainWindow()
                try:
                    self.assertTrue(window.restore_translation_button.isEnabled())
                    window.restore_translation_export()
                    self.assertEqual(window.project_input.text(), str(project))
                    self.assertTrue(window.export_pending_button.isEnabled())
                    self.assertTrue(window.open_pending_txt_button.isHidden())
                    self.assertTrue(window.open_pending_folder_button.isHidden())
                    with patch("qt_preview.QMessageBox.information"):
                        window.export_translation_pending()
                    pending, = workspace.glob("all_translations.pendencias-*.txt")
                    self.assertFalse(window.open_pending_txt_button.isHidden())
                    self.assertFalse(window.open_pending_folder_button.isHidden())
                    with patch("qt_preview.QDesktopServices.openUrl", return_value=True) as open_url:
                        window.open_pending_txt_button.click()
                        window.open_pending_folder_button.click()
                    self.assertEqual([call.args[0].toLocalFile() for call in open_url.call_args_list],
                                     [pending.as_posix(), workspace.as_posix()])
                    window.project_input.setText(str(root / "Outro jogo"))
                    self.assertTrue(window.open_pending_txt_button.isHidden())
                    window.project_input.setText(str(project))
                    self.assertFalse(window.open_pending_txt_button.isHidden())
                    translated = root / "pendencias.pt.txt"
                    translated.write_text(pending.read_text(encoding="utf-8-sig").replace("Goodbye.", "Adeus."), encoding="utf-8-sig")
                    with patch("qt_preview.QMessageBox.information"), patch("qt_preview.QFileDialog.getOpenFileName", return_value=(str(translated), "")), patch.object(window, "start_import") as start_import:
                        window.import_translation_pending()
                    output = output_path_for(source)
                    start_import.assert_not_called()
                    self.assertEqual(window.translated_input.text(), str(output))
                    self.assertFalse(window.import_pending_button.isEnabled())
                    self.assertTrue(window.open_pending_txt_button.isHidden())
                    self.assertTrue(window.open_pending_folder_button.isHidden())
                    self.assertFalse(pending.exists())
                    self.assertTrue(translated.is_file())
                    self.assertEqual(script.read_bytes(), original)
                    result = importar_renpy(project, workspace, output)
                    self.assertTrue(result.success, result.message)
                    contents = script.read_text(encoding="utf-8-sig")
                    self.assertIn('"Olá [player]."', contents)
                    self.assertIn('"Adeus."', contents)
                finally:
                    window.close()
                    app.processEvents()

    def test_saved_mobile_option_migrates_without_touching_checkpoints(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", side_effect=lambda *_: QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)):
                from translator_core.unofficial_translate import output_path_for
                settings = QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)
                settings.setValue("translation/provider", "google-mobile")
                settings.sync()
                source = Path(tmp) / "all_translations.txt"
                source.write_text("=== ARQUIVO_000 ===\nHello\n", encoding="utf-8")
                checkpoints = {
                    output_path_for(source).with_suffix(".txt.checkpoint.json"): "progresso padrao",
                    source.with_name("all_translations.google_mobile_ptbr.txt.checkpoint.json"): "progresso movel",
                }
                for checkpoint, contents in checkpoints.items():
                    checkpoint.write_text(contents, encoding="utf-8")
                window = MainWindow()
                self.assertEqual(window.translation_provider.findData("google-mobile"), -1)
                self.assertEqual(window.translation_provider.currentData(), "google-unofficial")
                self.assertEqual(window.settings.value("translation/provider"), "google-unofficial")
                window.generated_path = source
                window.export_engine = "renpy"
                window.export_project = tmp
                window.project_input.setText(tmp)
                with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.Yes), patch.object(window, "_launch_translation") as launch:
                    window.start_local_translation()
                launch.assert_called_once_with("google-unofficial", window.ollama_model.text().strip())
                for checkpoint, contents in checkpoints.items():
                    self.assertEqual(checkpoint.read_text(encoding="utf-8"), contents)
                window.close()
                app.processEvents()

    def test_google_economical_mode_is_saved_and_configures_worker(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            settings = str(Path(tmp) / "settings.ini")
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", side_effect=lambda *_: QSettings(settings, QSettings.IniFormat)):
                from qt_preview import UnofficialTranslationWorker
                from translator_core.models import JobResult
                window = MainWindow()
                window.translation_provider.setCurrentIndex(window.translation_provider.findData("google-unofficial"))
                window.google_economy_check.setChecked(True)
                window.settings.sync()
                window.close()
                other = MainWindow()
                self.assertTrue(other.google_economy_check.isChecked())
                worker = UnofficialTranslationWorker(Path(tmp) / "example.txt", threading.Event(), economical=True)
                with patch("qt_preview.translate_renpy_unofficial", return_value=JobResult(True, "ok")) as translate:
                    worker.run()
                config = translate.call_args.args[0]
                self.assertEqual(config.max_workers, 1)
                self.assertEqual(config.minimum_request_interval, 1.0)
                other.close()
                app.processEvents()

    def test_library_scroll_is_gradual_in_grid_and_list(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", side_effect=lambda *_: QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)):
                window = MainWindow()
                window.resize(1050, 650)
                window.library.addItems([f"Jogo {index}" for index in range(100)])
                window.show()
                for grid in (True, False):
                    window.set_library_view(grid)
                    window.library.doItemsLayout()
                    app.processEvents()
                    scrollbar = window.library.verticalScrollBar()
                    self.assertEqual(window.library.verticalScrollMode(), QAbstractItemView.ScrollPerPixel)
                    self.assertEqual(scrollbar.singleStep(), 24)
                    self.assertGreater(scrollbar.maximum(), 400)
                    scrollbar.setValue(scrollbar.maximum() // 2)
                    before = scrollbar.value()
                    position = QPointF(window.library.viewport().rect().center())
                    wheel = QWheelEvent(position, position, QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
                    QApplication.sendEvent(window.library.viewport(), wheel)
                    app.processEvents()
                    self.assertGreater(scrollbar.value(), before)
                    self.assertLessEqual(scrollbar.value() - before, 120)
                    self.assertLess(scrollbar.value(), scrollbar.maximum())
                window.close()
                app.processEvents()

    def test_translation_progress_updates_on_gui_thread(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}):
                from qt_preview import UnofficialTranslationWorker
                from translator_core.models import JobResult
                window = MainWindow()
                progress_threads = []
                set_text = window.translation_status.setText
                def record_text(value):
                    progress_threads.append(QThread.currentThread() == app.thread())
                    set_text(value)
                thread = QThread()
                worker = UnofficialTranslationWorker(Path(tmp) / "example.txt", threading.Event())
                worker.moveToThread(thread)
                loop = QEventLoop()
                thread.started.connect(worker.run)
                worker.progress.connect(window.update_translation_progress, Qt.QueuedConnection)
                worker.finished.connect(thread.quit)
                worker.finished.connect(worker.deleteLater)
                thread.finished.connect(loop.quit)
                def fake_translate(config):
                    for index in range(1, 3001):
                        config.progress_callback(index, 3000)
                    return JobResult(True, "ok")
                with patch("qt_preview.translate_renpy_unofficial", side_effect=fake_translate), patch.object(window.translation_status, "setText", side_effect=record_text):
                    thread.start()
                    QTimer.singleShot(10000, loop.quit)
                    loop.exec()
                    self.assertTrue(thread.wait(10000))
                    app.processEvents()
                self.assertTrue(progress_threads)
                self.assertTrue(all(progress_threads))
                self.assertIn("3000/3000", window.translation_status.text())
                window.close()
                app.processEvents()

    def test_checkpoint_conflict_confirmation_deletes_only_checkpoint_and_restarts(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}):
                from translator_core.models import JobResult
                from translator_core.unofficial_translate import output_path_for
                window = MainWindow()
                source = Path(tmp) / "all_translations.txt"
                source.write_text("original", encoding="utf-8")
                output = output_path_for(source)
                output.write_text("tradução anterior", encoding="utf-8")
                checkpoint = output.with_suffix(output.suffix + ".checkpoint.json")
                checkpoint.write_text("progresso antigo", encoding="utf-8")
                window.generated_path = source
                window.automatic_flow = True
                result = JobResult(False, "Progresso incompatível", report={"kind": "checkpoint_conflict", "checkpoint": str(checkpoint)})
                with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.No):
                    window.local_translation_complete(result)
                self.assertTrue(checkpoint.exists())
                window.automatic_flow = True
                with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.Yes), patch.object(window, "_launch_translation") as launch:
                    window.local_translation_complete(result)
                    app.processEvents()
                    launch.assert_called_once_with("google-unofficial", "")
                self.assertFalse(checkpoint.exists())
                self.assertEqual(source.read_text(encoding="utf-8"), "original")
                self.assertEqual(output.read_text(encoding="utf-8"), "tradução anterior")
                self.assertTrue(window.automatic_flow)
                window.close()
    def test_automatic_translation_page_displays_only_selected_provider(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", side_effect=lambda *_: QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)):
                window = MainWindow()
                window.show()
                window.show_page(3)
                app.processEvents()
                self.assertEqual(window.breadcrumb.text(), "TRADUÇÃO AUTOMÁTICA")
                self.assertTrue(window.ollama_model.isVisible())
                window.translation_provider.setCurrentIndex(window.translation_provider.findData("google-unofficial"))
                app.processEvents()
                self.assertFalse(window.ollama_model.isVisible())
                self.assertEqual(window.provider_details.currentIndex(), 1)
                window.show_page(4)
                self.assertEqual(window.breadcrumb.text(), "IMPORTAR")
                window.show_page(6)
                self.assertEqual(window.breadcrumb.text(), "CONFIGURAÇÕES")
                window.close()
                app.processEvents()

    def test_unofficial_translator_requires_consent_and_remembers_choice(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            settings = str(Path(tmp) / "settings.ini")
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp, "INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", side_effect=lambda *_: QSettings(settings, QSettings.IniFormat)):
                window = MainWindow()
                window.translation_provider.setCurrentIndex(window.translation_provider.findData("google-unofficial"))
                self.assertFalse(window.ollama_model.isEnabled())
                txt = Path(tmp) / "all_translations.txt"
                txt.write_text("=== ARQUIVO_000 ===\nHello\n", encoding="utf-8")
                window.generated_path = txt
                window.export_engine = "renpy"
                window.export_project = tmp
                window.project_input.setText(tmp)
                with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.No) as question:
                    window.start_local_translation()
                self.assertTrue(question.called)
                self.assertIsNone(window.translation_thread)
                window.settings.sync()
                window.close()
                other = MainWindow()
                self.assertEqual(other.translation_provider.currentData(), "google-unofficial")
                other.close()
                app.processEvents()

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
    def test_project_controls_follow_selected_engine(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": tmp}), patch("qt_preview.QSettings", side_effect=lambda *_: QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)):
                window = MainWindow()
                window.show()
                window.show_page(1)
                app.processEvents()
                for engine in ("renpy", "unity", "rpgm", "renpy"):
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData(engine))
                    app.processEvents()
                    self.assertEqual(window.renpy_controls.isVisible(), engine == "renpy")
                    self.assertEqual(window.preparation_status.isVisible(), engine == "renpy")
                    self.assertEqual(window.unity_controls.isVisible(), engine == "unity")
                    self.assertEqual(window.unity_tables.isVisible(), engine == "unity")
                    self.assertTrue(window.project_folder_button.isVisible())
                window.projects = []
                window.remember_project(tmp, "rpgm")
                window.select_library_project(window.library.item(0))
                self.assertEqual(window.engine_combo.currentData(), "rpgm")
                self.assertFalse(window.renpy_controls.isVisible())
                self.assertFalse(window.unity_controls.isVisible())
                self.assertTrue(window.project_folder_button.isVisible())
                window.close()
                app.processEvents()

    def test_open_project_folder_works_for_every_engine(self) -> None:
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            project = (Path(tmp) / "Example game").resolve()
            project.mkdir()
            settings = QSettings(str(Path(tmp) / "settings.ini"), QSettings.IniFormat)
            with patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    window.project_input.setText(str(project))
                    for engine in ("rpgm", "unity", "renpy"):
                        window.engine_combo.setCurrentIndex(window.engine_combo.findData(engine))
                        with patch("qt_preview.QDesktopServices.openUrl", return_value=True) as open_url, patch(
                            "qt_preview.QMessageBox.warning"
                        ) as warning:
                            window.project_folder_button.click()
                            open_url.assert_called_once_with(QUrl.fromLocalFile(str(project)))
                            warning.assert_not_called()
                    window.project_input.setText(str(project / "missing"))
                    with patch("qt_preview.QDesktopServices.openUrl") as open_url, patch(
                        "qt_preview.QMessageBox.warning"
                    ) as warning:
                        window.project_folder_button.click()
                        open_url.assert_not_called()
                        self.assertEqual(warning.call_args.args[1], "Projeto")
                finally:
                    window.close()
                    app.processEvents()

    def test_renpy_language_menu_previews_before_applying(self) -> None:
        from test_renpy_language_menu import _MENU

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            project = root / "game-folder"
            game = project / "game"
            (game / "tl/portuguese").mkdir(parents=True)
            (game / "tl/portuguese/lines.rpy").touch()
            source = game / "screens.rpy"
            source.write_text(_MENU, encoding="utf-8")
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            with patch("qt_preview.QSettings", return_value=settings), patch("qt_preview.preview_workspace_root", return_value=root / "work"):
                window = MainWindow()
                try:
                    window.project_input.setText(str(project))
                    with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.No) as preview:
                        window.renpy_language_menu_button.click()
                        self.assertIn("welcome, preferences", preview.call_args.args[2])
                    self.assertEqual(source.read_text(encoding="utf-8"), _MENU)
                    with patch("qt_preview.QMessageBox.question", return_value=QMessageBox.Yes), patch("qt_preview.QMessageBox.information") as message:
                        window.renpy_language_menu_button.click()
                        self.assertIn("Backup", message.call_args.args[2])
                    self.assertIn('Language("portuguese"), Return(True)', source.read_text(encoding="utf-8"))
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData("rpgm"))
                    self.assertTrue(window.renpy_language_menu_button.isHidden())
                finally:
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
            portable = root / "Portable" / "Files"
            (portable / "data").mkdir(parents=True)
            (portable / "js").mkdir()
            (portable / "data" / "System.json").write_text("{}", encoding="utf-8")
            (portable / "index.html").touch()
            (portable / "js" / "rmmz_core.js").touch()
            (root / "Unity" / "Game_Data").mkdir(parents=True)
            (root / "Other").mkdir()
            found, warnings = scan_game_folders([str(root), str(root / "missing")])
            self.assertEqual({(Path(path).name, engine) for path, engine in found},
                             {("Renpy", "renpy"), ("Rpg", "rpgm"), ("Portable", "rpgm"), ("Unity", "unity")})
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
                with patch.object(window, "show_import_result"), patch("qt_preview.QMessageBox.warning", return_value=QMessageBox.Yes), patch("qt_preview.QMessageBox.critical"):
                    window.start_import()
                    self.assertIsNotNone(window.import_thread)
                    import_loop = QEventLoop()
                    window.import_thread.finished.connect(import_loop.quit)
                    QTimer.singleShot(10000, import_loop.quit)
                    import_loop.exec()
                    app.processEvents()
                self.assertIn('e "Ola"', (tl / "script.rpy").read_text(encoding="utf-8-sig"))
                window.close()

    def test_import_result_scrolls_large_reports_with_close_outside_tabs(self) -> None:
        from qt_preview import PAGE_IMPORT
        from translator_core.models import JobResult

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests") as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / "settings.ini"), QSettings.IniFormat)
            source = root / "all_translations.txt"
            source.touch()
            log = root / "renpy_import_log.txt"
            log.touch()
            warnings = [f"game/tl/portuguese/script_{i}.rpy: aviso" for i in range(240)]
            files = [{"path": f"script_{i}.rpy", "applied": 2, "reused": 1} for i in range(400)]
            shown = []

            def inspect_dialog(dialog):
                shown.append(dialog.windowTitle())
                dialog.show()
                app.processEvents()
                self.assertLessEqual(dialog.frameGeometry().height(), dialog.screen().availableGeometry().height())
                tabs = dialog.findChild(QTabWidget)
                buttons = dialog.findChild(QDialogButtonBox)
                self.assertEqual([tabs.tabText(i) for i in range(tabs.count())], ["Resumo", "Avisos (240)", "Por arquivo (400)"])
                for index, end_text in ((1, warnings[-1]), (2, "script_399.rpy: 2 aplicada(s)")):
                    tabs.setCurrentIndex(index)
                    app.processEvents()
                    view = tabs.currentWidget()
                    self.assertTrue(view.isReadOnly())
                    self.assertIn(end_text, view.toPlainText())
                    bar = view.verticalScrollBar()
                    self.assertGreater(bar.maximum(), 0)
                    bar.setValue(bar.maximum())
                    self.assertTrue(buttons.isVisible())
                    self.assertGreater(buttons.geometry().top(), tabs.geometry().bottom())
                with patch("qt_preview.QDesktopServices.openUrl") as open_url:
                    next(button for button in buttons.buttons() if button.text() == "Abrir log").click()
                    open_url.assert_called_once_with(QUrl.fromLocalFile(str(log)))
                next(button for button in buttons.buttons() if button.text() == "Fechar").click()
                self.assertFalse(dialog.isVisible())

            with patch("qt_preview.QSettings", return_value=settings):
                window = MainWindow()
                try:
                    window.project_input.setText(str(root))
                    window.export_project = str(root)
                    window.export_engine, window.export_language = "renpy", "portuguese"
                    window.generated_path = source
                    window.force_language_check.setChecked(False)
                    window.show_page(PAGE_IMPORT)
                    result = JobResult(True, "Importação Ren'Py concluída.", warnings, log_file=str(log), report={"files": files})
                    with patch("qt_preview.QDialog.exec", new=inspect_dialog):
                        window.import_complete(result)
                        self.assertNotIn(warnings[0], window.import_status.text())
                        self.assertIn("240", window.import_status.text())
                        self.assertTrue(window.import_result_button.isEnabled())
                        window.show_import_result()
                        self.assertEqual(shown, ["Importação concluída"] * 2)
                    window.project_input.setText(str(root / "other"))
                    self.assertFalse(window.import_result_button.isEnabled())
                finally:
                    window.close()
