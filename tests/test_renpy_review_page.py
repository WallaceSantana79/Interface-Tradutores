import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QEventLoop, QSettings, QTimer, Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QListView, QMessageBox, QPushButton
    from qt_preview import MainWindow, PAGE_IMPORT, PAGE_PROJECT, PAGE_REVIEW
    from renpy_review_page import choose_issue, review_pattern, substitute
except ImportError:
    QApplication = None

from translator_core.orchestrator import exportar
from translator_core.renpy_editor import ReviewIssue, load_game, load_txt


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class ReviewPageTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {"LOCALAPPDATA": str(self.root), "XDG_DATA_HOME": str(self.root),
                                      "INTERFACE_TRADUTORES_MEMORY_DIR": str(self.root / "memory")})
        env.start()
        self.addCleanup(env.stop)
        settings = patch("qt_preview.QSettings", return_value=QSettings(str(self.root / "review.ini"), QSettings.IniFormat))
        settings.start()
        self.addCleanup(settings.stop)
        self.window = MainWindow()
        self.addCleanup(self.window.close)
        self.page = self.window.review_page

    def game(self, name, source="This is a sufficiently long untranslated line."):
        project = self.root / name
        path = project / "game/tl/portuguese/script.rpy"
        path.parent.mkdir(parents=True)
        path.write_text(f'translate portuguese dialogue:\n    # e "{source}"\n    e "Tradução anterior."\n', encoding="utf-8")
        return project, path

    def export(self, project, changes=None):
        self.window.project_input.setText(str(project))
        self.window.export_project = str(project)
        self.window.export_language = "portuguese"
        self.window.export_engine = "renpy"
        ws = self.window.review_workspace()
        result = exportar("renpy", project, ws.parent)
        self.assertTrue(result.success, result.message)
        txt = ws / "translation.txt"
        data = (ws / "all_translations.txt").read_text(encoding="utf-8-sig")
        if changes:
            data = data.replace(*changes)
        txt.write_text(data, encoding="utf-8-sig")
        self.window.translated_input.setText(str(txt))
        return ws, txt

    def wait_loader(self):
        thread = self.page.thread
        if thread is not None:
            loop = QEventLoop()
            thread.finished.connect(loop.quit)
            QTimer.singleShot(5000, loop.quit)
            loop.exec()
        self.assertIsNone(self.page.thread)

    def test_switch_projects_without_export_and_cancel_preserves_draft(self):
        one, _ = self.game("Primeiro")
        two, _ = self.game("Segundo", source="Another source.")
        self.window.project_input.setText(str(one))
        self.window.show_page(PAGE_REVIEW)
        self.wait_loader()
        self.assertEqual(self.page.model.doc.project, one)
        self.page.translation.setPlainText("Não foi salvo")
        with patch("renpy_review_page.QMessageBox.question", return_value=QMessageBox.Cancel):
            self.window.set_dropped_project(str(two))
        self.assertEqual(self.page.model.drafts, {0: "Não foi salvo"})
        self.assertEqual(self.window.project_input.text(), str(one))
        with patch("renpy_review_page.QMessageBox.question", return_value=QMessageBox.Discard):
            self.window.set_dropped_project(str(two))
        self.assertEqual(self.window.stack.currentIndex(), PAGE_PROJECT)
        self.window.show_page(PAGE_REVIEW)
        self.wait_loader()
        self.assertEqual(self.page.model.doc.project, two)
        self.assertEqual(self.page.original.toPlainText(), "Another source.")
        self.assertFalse(self.page.model.drafts)

    def test_regex_case_unicode_word_and_replacement_groups(self):
        literal = review_pattern("ação", False, False, True)
        self.assertTrue(literal.match("AÇÃO").hasMatch())
        self.assertFalse(literal.match("traduçãoação").hasMatch())
        self.assertFalse(review_pattern("[", True, False, False).isValid())
        regex = review_pattern("(texto)", True, False, False)
        self.assertEqual(substitute(regex, "🤍 Texto texto", "[$1]", True), "🤍 [Texto] [texto]")
        with self.assertRaises(ValueError):
            substitute(regex, "texto", "$2", True)
        self.assertEqual(substitute(regex, "texto", "$1", False), "$1")

    def test_search_goto_and_draft_replace_no_disk_write(self):
        project, path = self.game("Test")
        original = path.read_bytes()
        self.page.show_document(load_game(project, "portuguese"))
        self.page.search.setText("Tradução")
        self.page.replacement.setText("Revisão")
        with patch("renpy_review_page.QMessageBox.exec", return_value=QMessageBox.Yes):
            self.page.apply_replace(True)
        self.assertEqual(self.page.model.drafts, {0: "Revisão anterior."})
        self.assertEqual(path.read_bytes(), original)
        self.page.search.setText("not matching")
        self.page.update_filter()
        with patch("renpy_review_page.QInputDialog.getText", return_value=("game/tl/portuguese/script.rpy:3", True)), patch(
            "renpy_review_page.QMessageBox.question", return_value=QMessageBox.Yes,
        ):
            self.page.go_line()
        self.assertEqual(self.page.selected_row, 0)
        self.assertTrue(self.page.save())
        self.assertIn("Revisão anterior.", path.read_text(encoding="utf-8"))

    def test_edit_keeps_selected_result_when_translation_stops_matching_search(self):
        project, path = self.game("Search")
        path.write_text(
            'translate portuguese first:\n    # e "First."\n    e "Alvo um."\n'
            'translate portuguese second:\n    # e "Second."\n    e "Alvo dois."\n', encoding="utf-8",
        )
        page = self.page
        page.show_document(load_game(project, "portuguese"))
        page.search.setText("Alvo")
        page.update_filter()
        page.translation.setPlainText("Corrigindo")
        page.refresh_issues()
        self.assertEqual(page.selected_row, 0)
        self.assertEqual(page.translation.toPlainText(), "Corrigindo")
        self.assertIn("fala em edição", page.count.text())
        self.assertEqual(page.proxy.rowCount(), 2)
        page.translation.moveCursor(QTextCursor.End)
        page.translation.insertPlainText(" a fala")
        page.focus_row(1)
        self.app.processEvents()
        self.assertEqual(page.proxy.rowCount(), 1)
        self.assertEqual(page.selected_row, 1)
        self.assertEqual(page.model.drafts, {0: "Corrigindo a fala"})
        self.assertTrue(page.save())
        self.assertIn("Corrigindo a fala", path.read_text(encoding="utf-8"))

    def test_edit_keeps_resolved_warning_until_saved_or_filter_changes(self):
        project, _ = self.game("Warnings")
        ws, txt = self.export(project)
        page = self.page
        page.show_document(load_txt(project, "portuguese", ws, txt), warnings_only=True)
        self.assertIn(0, page.model.alerts)
        original = page.issue_model.items[0]
        page.issue_list.setCurrentIndex(page.issue_model.index(0, 0))
        page.translation.clear()
        page.refresh_issues()
        self.assertEqual(page.issue_model.items[0], original)
        self.assertIn("Corrigido no rascunho", page.issue_model.index(0, 0).data())
        self.assertTrue(any(issue.blocking for issue in page.issues))
        page.translation.setPlainText("Tradução corrigida e revisada.")
        # Run the same refresh triggered by the validation debounce timer.
        page.refresh_issues()
        self.assertNotIn(0, page.model.alerts)
        self.assertEqual(page.issue_model.items, [original])
        self.assertEqual(page.issue_list.currentIndex().row(), 0)
        self.assertIn(original.reason, page.issue_model.index(0, 0).data())
        self.assertEqual(page.selected_row, 0)
        self.assertEqual(page.proxy.rowCount(), 1)
        self.assertIn("rascunho", page.count.text())
        self.assertTrue(page.save())
        self.assertEqual(page.proxy.rowCount(), 0)
        self.assertFalse(page.issue_model.items)
        self.assertFalse(page.model.drafts)
        self.assertIn("Tradução corrigida e revisada.", txt.read_text(encoding="utf-8-sig"))

    def test_rpgm_edit_preserves_selected_row_when_last_warning_is_resolved(self):
        from translator_core import rpgm_editor

        project = self.root / "RPG Maker"
        data = project / "data"
        data.mkdir(parents=True)
        (data / "Items.json").write_bytes(
            b'[null,{"name":"Potion","description":"Gives \\\\V[1] HP."},'
            b'{"description":"Gives \\\\V[2] MP."}]')
        ws = self.window.rpgm_review_workspace()
        self.assertTrue(exportar("rpgm", project, ws.parent, rpgm_safe_only=True).success)
        txt = ws / "translation.txt"
        txt.write_bytes((ws / "rpgm_translations.txt").read_bytes().replace(b"[PLACEHOLDER_0]", b""))
        page = self.window.rpgm_review_page
        page.show_document(rpgm_editor.load_txt(project, "", ws, txt), blocking_only=True)
        self.assertEqual(page.selected_row, 1)
        original = page.issue_model.items[0]
        page.translation.setPlainText("Recupera [PLACEHOLDER_0] PV.")
        page.refresh_issues()
        self.assertEqual(page.selected_row, 1)
        self.assertNotIn(1, page.model.alerts)
        self.assertNotIn(1, page.model.blockers)
        self.assertIn(original, page.issue_model.items)
        self.assertIn("Corrigido no rascunho", page.issue_model.index(0, 0).data())
        self.assertIn("rascunho", page.count.text())
        page.focus_row(2)
        self.app.processEvents()
        self.assertEqual(page.selected_row, 2)
        self.assertEqual(page.proxy.rowCount(), 2)
        self.assertNotIn(1, page.model.blockers)
        self.assertEqual(page.model.text(1), "Recupera [PLACEHOLDER_0] PV.")
        page.focus_row(1)
        self.assertEqual(page.translation.toPlainText(), "Recupera [PLACEHOLDER_0] PV.")
        self.assertTrue(page.save())
        self.assertEqual(page.proxy.rowCount(), 1)
        self.assertNotIn(original, page.issue_model.items)
        self.assertFalse(page.proxy.mapFromSource(page.model.index(1, 0)).isValid())
        self.assertTrue(page.only_blocking.isChecked())

    def test_blocking_filter_separates_warnings_and_keeps_file_level_blockers(self):
        project, path = self.game("Mixed")
        path.write_text(
            'translate portuguese first:\n    # e "First."\n    e "Aviso."\n'
            'translate portuguese second:\n    # e "Second."\n    e "Bloqueio."\n', encoding="utf-8",
        )
        doc = load_game(project, "portuguese")
        filename = doc.rows[0].file
        warning = ReviewIssue(filename, "Normal", row=0)
        blocker = ReviewIssue(filename, "Impedimento", row=1, blocking=True)
        structural = ReviewIssue(filename, "Estrutura", blocking=True)
        page = self.page
        page.show_document(doc, [warning, blocker, structural], warnings_only=True)
        self.assertEqual(page.proxy.rowCount(), 2)
        self.assertNotEqual(page.model.index(0, 0).data(Qt.BackgroundRole), page.model.index(1, 0).data(Qt.BackgroundRole))
        self.assertEqual(page.model.index(1, 0).data(Qt.BackgroundRole), page.issue_model.index(1, 0).data(Qt.BackgroundRole))
        page.only_blocking.setChecked(True)
        self.assertFalse(page.only_warnings.isChecked())
        self.assertEqual(page.proxy.rowCount(), 1)
        self.assertEqual(page.proxy.mapToSource(page.proxy.index(0, 0)).row(), 1)
        self.assertEqual(page.issue_model.items, [blocker, structural])
        page.only_warnings.setChecked(True)
        self.assertFalse(page.only_blocking.isChecked())
        self.assertEqual(page.proxy.rowCount(), 2)
        self.assertEqual(page.issue_model.items, [warning, blocker, structural])

        def inspect_dialog(dialog):
            table = dialog.findChild(QListView)
            checkbox = dialog.findChild(QCheckBox)
            checkbox.setChecked(True)
            self.assertEqual(table.model().items, [blocker, structural])
            buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
            self.assertFalse(buttons["Aceitar avisos e importar"].isEnabled())
            buttons["Revisar ocorrência"].click()
            return QDialog.Accepted

        with patch("renpy_review_page.QDialog.exec", new=inspect_dialog):
            self.assertIs(choose_issue(self.window, doc, [warning, blocker, structural], set()), blocker)

    def test_neighbor_dialogue_context_is_independent_of_search_filter(self):
        project, path = self.game("Context")
        path.write_text(
            'translate portuguese first:\n    # ana "Where?"\n    ana "Onde?"\n'
            'translate portuguese middle:\n    # mc "There."\n    mc "Ali."\n'
            'translate portuguese last:\n    # ana "I see."\n    ana "Entendi."\n'
            'translate portuguese strings:\n    old "Save"\n    new "Salvar"\n',
            encoding="utf-8",
        )
        self.page.show_document(load_game(project, "portuguese"))
        self.page.model.stage({0: "Aonde?"})
        self.addCleanup(self.page.model.drafts.clear)
        self.page.search.setText("There.")
        self.page.update_filter()
        self.page.focus_row(1)
        self.assertEqual(self.page.proxy.rowCount(), 1)
        self.assertIn("Personagem: mc", self.page.location.text())
        self.assertFalse(self.page.context.isHidden())
        (_, previous, prev_text), (_, following, next_text) = self.page.context_fields
        self.assertEqual(previous.text(), "Fala anterior · ana")
        self.assertEqual(prev_text.toPlainText(), "Where?\nAonde?")
        self.assertEqual(following.text(), "Próxima fala · ana")
        self.assertEqual(next_text.toPlainText(), "I see.\nEntendi.")
        self.page.search.clear()
        self.page.update_filter()
        self.page.focus_row(3)
        self.assertTrue(self.page.context.isHidden())

    def test_no_warning_does_not_open_review_manual_or_automatic(self):
        project, _ = self.game("Test")
        _, txt = self.export(project, ("This is a sufficiently long untranslated line.", "Frase traduzida."))
        self.window.show_page(PAGE_IMPORT)
        for automatic in (False, True):
            self.window.automatic_flow = automatic
            try:
                with patch("qt_preview.choose_issue") as popup, patch("qt_preview.QThread") as worker, patch("qt_preview.ImportWorker"):
                    self.window.start_import()
                    popup.assert_not_called()
                    worker.return_value.start.assert_called_once()
            finally:
                self.window.import_thread = None
            self.assertEqual(self.window.stack.currentIndex(), PAGE_IMPORT)

    def test_seen_keeps_the_same_occurrence_but_not_an_edited_or_external_txt(self):
        project, _ = self.game("Test")
        workspace, txt = self.export(project)
        with patch("qt_preview.choose_issue", side_effect=lambda *args: args[2][0]):
            self.assertFalse(self.window.confirm_renpy_review(str(project), str(txt)))
        self.assertEqual(self.window.stack.currentIndex(), PAGE_REVIEW)
        self.assertEqual(self.page.selected_row, 0)
        self.page.issue_list.setCurrentIndex(self.page.issue_model.index(0, 0))
        self.page.mark_one()
        with patch("qt_preview.choose_issue") as popup:
            self.assertTrue(self.window.confirm_renpy_review(str(project), str(txt)))
            popup.assert_not_called()
        self.page.translation.setPlainText("This is a sufficiently long untranslated line. This is a sufficiently long untranslated line.")
        self.assertTrue(self.page.save())
        with patch("qt_preview.choose_issue", return_value=None) as popup:
            self.assertFalse(self.window.confirm_renpy_review(str(project), str(txt)))
            popup.assert_called_once()
        txt.write_text("=== ARQUIVO_000 ===\nOutra tradução longa.\n\n", encoding="utf-8")
        doc = load_txt(project, "portuguese", workspace, txt)
        self.assertFalse(self.window.review_seen_for(doc))

    def test_mark_all_cannot_accept_a_structurally_invalid_row(self):
        project, _ = self.game("Blocked", source="Say hello [name].")
        workspace, txt = self.export(project, ("Say hello [PLACEHOLDER_0].", "Diga olá."))
        doc = load_txt(project, "portuguese", workspace, txt)
        self.page.show_document(doc)
        with patch("renpy_review_page.QMessageBox.question", return_value=QMessageBox.Yes):
            self.page.mark_all()
        self.assertTrue(any(issue.blocking for issue in self.page.issues))
        with patch("qt_preview.choose_issue", return_value=None) as popup:
            self.assertFalse(self.window.confirm_renpy_review(str(project), str(txt)))
            self.assertTrue(any(issue.blocking for issue in popup.call_args.args[2]))
