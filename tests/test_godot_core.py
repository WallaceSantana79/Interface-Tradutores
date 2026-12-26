import os
import struct
import tempfile
import unittest
from pathlib import Path

from translator_core import godot_core as godot
from translator_core.orchestrator import exportar, importar, pre_validar_importacao


def script(values):
    name = bytes(x ^ 0xb6 for x in 'EN'.encode('utf-32-le'))
    constants = bytearray()
    for value in values:
        raw = value.encode()
        constants.extend(struct.pack('<II', 4, len(raw)) + raw + b'\0' * (-len(raw) % 4))
    tokens = [57, 2, 28, 73]
    for i in range(len(values)):
        if i:
            tokens.append(79)
        tokens.append((i << 8) | 131)
    tokens.append(74)
    encoded = b''.join(t.to_bytes(4 if t & 128 else 1, 'little') + struct.pack('<I', 2) for t in tokens)
    return b'GDSC' + struct.pack('<II', 101, 0) + struct.pack('<5I', 1, len(values), 0, len(tokens), 2) + name + constants + encoded


def project_fixture(root):
    project = root / 'Example'
    project.mkdir()
    (project / 'Game.exe').write_bytes(b'fixture')
    header = godot._HEADER.pack(b'GDPC', 4, 4, 7, 2, 2, 112, 0).ljust(112, b'\0')
    godot._write_pack(project / 'Game.pck', header, {
        'menu.gdc': script(godot._MENU), 'intro.gdc': script(['Hello %s.\nNext.'] + ['Go.'] * 5), 'data.bin': b'other',
        'project.binary': b'config/name=Original game title',
    })
    return project


class GodotWorkflowTests(unittest.TestCase):
    def test_exit_button_fix_applies_to_saved_txt_and_argos_output_only_in_menu(self):
        from translator_core.unofficial_translate import ARGOS_LOCAL, _Progress

        with tempfile.TemporaryDirectory(dir=Path.cwd() / '.tmp_tests') as tmp:
            root = Path(tmp)
            project = project_fixture(root)
            workspace = root / 'work'
            source = Path(exportar('godot', project, workspace).generated_files[0])
            plan = godot.read_plan(project, source.parent)
            lines = godot.read_translation(plan, source.read_text(encoding='utf-8-sig'))
            lines['ARQUIVO_000'][4] = 'Saia.'
            lines['ARQUIVO_001'][1] = 'Saia.'
            restored = godot.read_translation(plan, godot.render_translation(lines))
            self.assertEqual(restored['ARQUIVO_000'][4], 'Sair')
            self.assertEqual(restored['ARQUIVO_001'][1], 'Saia.')
            lines['ARQUIVO_000'][4] = 'Fechar jogo'
            self.assertEqual(godot.read_translation(plan, godot.render_translation(lines))['ARQUIVO_000'][4], 'Fechar jogo')
            state = _Progress.load(source, '', ARGOS_LOCAL)
            for text in state.pending():
                state.record(text, 'Saia.' if text == 'Exit' else text)
            self.assertIn('\nSair\n', state.finish().read_text(encoding='utf-8-sig'))

    def test_copy_preserves_original_and_reopens_review(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd() / '.tmp_tests') as tmp:
            root = Path(tmp)
            project = project_fixture(root)
            workspace = root / 'work'
            original = (project / 'Game.pck').read_bytes()
            result = exportar('godot', project, workspace)
            self.assertTrue(result.success, result.message)
            plan = godot.read_plan(project, workspace / 'godot')
            source = Path(result.generated_files[0]).read_text(encoding='utf-8-sig')
            self.assertNotIn('Original game title', source)
            lines = godot.read_translation(plan, source)
            self.assertEqual(lines['ARQUIVO_001'][0], 'Hello [PLACEHOLDER_0].[PLACEHOLDER_1]Next.')
            lines['ARQUIVO_000'][0] = 'Novo jogo'
            lines['ARQUIVO_001'][0] = 'Oi [PLACEHOLDER_0].[PLACEHOLDER_1]Depois.'
            godot.save_review(workspace / 'godot', lines)
            txt = workspace / 'godot' / godot.REVIEW_FILENAME
            result = importar('godot', project, workspace, txt, False)
            self.assertTrue(result.success, result.message)
            self.assertEqual((project / 'Game.pck').read_bytes(), original)
            copy = godot.latest_copy(project, workspace / 'godot')
            self.assertEqual((copy / 'Game.exe').read_bytes(), b'fixture')
            _, files, _ = godot._read_pack(copy / 'Game.pck')
            self.assertEqual(godot.Script.read(files['intro.gdc']).strings[0][2], 'Oi %s.\nDepois.')
            self.assertEqual(files['data.bin'], b'other')
            self.assertEqual(files['project.binary'], b'config/name=Original game title')
            self.assertEqual(godot.read_plan(project, copy), plan)
            self.assertEqual(godot.read_translation(plan, (copy / godot.REVIEW_FILENAME).read_text(encoding='utf-8-sig')), lines)
            txt.write_text(txt.read_text(encoding='utf-8-sig').replace('[PLACEHOLDER_0].[PLACEHOLDER_1]', '[PLACEHOLDER_1].[PLACEHOLDER_0]'), encoding='utf-8')
            self.assertFalse(pre_validar_importacao('godot', project, workspace, txt).success)

    def test_profile_expansion_is_bound_to_original_pack(self):
        from unittest.mock import patch

        files = {'menu.gdc': script(godot._MENU), 'intro.gdc': script(['A', 'B', 'C', 'D', 'E', 'F']),
                 'controls.gdc': script(['test identifier', 'Move left'])}
        with patch.object(godot, '_COLLECTOR_TEXT', {'controls.gdc': (1,)}), patch.object(godot, '_COLLECTOR_MORE_TEXT', {}):
            basic = godot._collect(files, 'a different build')
            expanded = godot._collect(files, godot._COLLECTOR_011)
        self.assertNotIn('controls.gdc', basic)
        self.assertEqual([row['source'] for row in expanded['controls.gdc']], ['Move left'])
        self.assertEqual(expanded['intro.gdc'], basic['intro.gdc'])

    def test_review_context_stops_at_resource_boundary_and_layout_tokens_are_required(self):
        from translator_core import godot_editor

        with tempfile.TemporaryDirectory(dir=Path.cwd() / '.tmp_tests') as tmp:
            root = Path(tmp)
            project = project_fixture(root)
            result = exportar('godot', project, root / 'work')
            txt = Path(result.generated_files[0])
            doc = godot_editor.load_txt(project, txt.parent, txt)
            self.assertEqual(doc.neighbors(4), (None, None))
            self.assertEqual(doc.neighbors(5), (None, 6))
            self.assertEqual(doc.neighbors(10), (9, None))
            self.assertEqual(doc.rows[5].txt_line, 13)
            row = godot._text_entry('Find|the gate.', protect_layout=True)
            self.assertEqual(godot.validate_row(row, 'Encontre[PLACEHOLDER_0]o portão.'), 'Encontre|o portão.')
            with self.assertRaises(ValueError):
                godot.validate_row(row, 'Encontre o portão.')

    def test_godot_widgets_and_review_are_engine_specific(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        try:
            from PySide6.QtCore import QSettings
            from PySide6.QtWidgets import QApplication, QMessageBox
            from qt_preview import MainWindow, PAGE_GODOT_REVIEW, PAGE_MEMORY, PAGE_REVIEW, PAGE_RPGM_REVIEW, ARGOS_LOCAL
            from translator_core.models import JobResult
        except ImportError as exc:
            self.skipTest(str(exc))
        from unittest.mock import patch

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(dir=Path.cwd() / '.tmp_tests') as tmp:
            root = Path(tmp)
            project = project_fixture(root)
            result = exportar('godot', project, root / 'work')
            self.assertTrue(result.success)
            settings = QSettings(str(root / 'settings.ini'), QSettings.IniFormat)
            with patch('qt_preview.QSettings', return_value=settings), patch('qt_preview.preview_workspace_root', return_value=root / 'work'):
                window = MainWindow()
                try:
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData('godot'))
                    window.project_input.setText(str(project))
                    for widget in (window.renpy_controls, window.unity_controls, window.reuse_check, window.force_language_check,
                                   window.backup_check, window.argos_reuse_google, window.rpgm_overlay_check, window.lint_button,
                                   *(window.nav_buttons[i] for i in (PAGE_MEMORY, PAGE_REVIEW, PAGE_RPGM_REVIEW))):
                        self.assertTrue(widget.isHidden())
                    self.assertFalse(window.nav_buttons[PAGE_GODOT_REVIEW].isHidden())
                    self.assertEqual(window.translation_provider.currentData(), ARGOS_LOCAL)
                    self.assertFalse(window.auto_button.isHidden())
                    window._recover_godot_export()
                    output = window.godot_workspace() / 'argos.txt'
                    output.write_bytes(Path(result.generated_files[0]).read_bytes())
                    window.automatic_flow = True
                    with patch.object(window, 'start_import') as importing, patch('qt_preview.QMessageBox.question', return_value=QMessageBox.No):
                        window.local_translation_complete(JobResult(True, 'ok', generated_files=[str(output)]))
                        importing.assert_not_called()
                    self.assertNotEqual(window.stack.currentIndex(), PAGE_GODOT_REVIEW)
                    window.automatic_flow = True
                    with patch.object(window, 'start_import') as importing, patch('qt_preview.QMessageBox.question', return_value=QMessageBox.Yes):
                        window.local_translation_complete(JobResult(True, 'ok', generated_files=[str(output)]))
                        app.processEvents()
                        importing.assert_called_once()
                    window.show_page(PAGE_GODOT_REVIEW)
                    self.assertEqual(window.stack.currentIndex(), PAGE_GODOT_REVIEW)
                    self.assertEqual(window.godot_review.original.toPlainText(), 'New Game')
                    window.godot_review.search.setText('^New Game$')
                    window.godot_review.regex.setChecked(True)
                    window.godot_review.update_filter()
                    self.assertEqual(window.godot_review.proxy.rowCount(), 1)
                    window.godot_review.translation.setPlainText('')
                    window.godot_review.refresh_issues()
                    window.godot_review.only_blocking.setChecked(True)
                    self.assertEqual(window.godot_review.model.blockers, {0})
                    window.godot_review.translation.setPlainText('Novo jogo')
                    window.godot_review.refresh_issues()
                    self.assertEqual(window.godot_review.proxy.rowCount(), 1)
                    window.godot_review.save_button.click()
                    self.assertTrue(window.translated_input.text().endswith(godot.REVIEW_FILENAME))
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData('renpy'))
                    self.assertTrue(window.nav_buttons[PAGE_GODOT_REVIEW].isHidden())
                    self.assertNotEqual(window.stack.currentIndex(), PAGE_GODOT_REVIEW)
                finally:
                    window.close()
                    app.processEvents()
