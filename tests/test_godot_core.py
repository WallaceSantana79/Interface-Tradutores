import os
import json
import struct
import tempfile
import unittest
from pathlib import Path

from translator_core import godot_core as godot, godot_editor, godot_memory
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
    (project / 'Example Game.exe').write_bytes(b'fixture')
    header = godot._HEADER.pack(b'GDPC', 4, 4, 7, 2, 2, 112, 0).ljust(112, b'\0')
    godot._write_pack(project / 'Example Game.pck', header, {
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
            pack = godot.find_pack(project)
            original = pack.read_bytes()
            result = exportar('godot', project, workspace, use_translation_memory=False)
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
            self.assertEqual(pack.read_bytes(), original)
            copy = godot.latest_copy(project, workspace / 'godot')
            self.assertEqual((copy / pack.with_suffix('.exe').name).read_bytes(), b'fixture')
            _, files, _ = godot._read_pack(copy / pack.name)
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
        with (patch.object(godot, '_COLLECTOR_TEXT', {'controls.gdc': (1,)}),
              patch.object(godot, '_COLLECTOR_MORE_TEXT', {}), patch.object(godot, '_COLLECTOR_QUEST_TEXT', {'intro.gdc': ()})):
            basic = godot._collect(files, 'a different build')
            expanded = godot._collect(files, godot._COLLECTOR_011)
        self.assertNotIn('controls.gdc', basic)
        self.assertEqual([row['source'] for row in expanded['controls.gdc']], ['Move left'])
        self.assertEqual(expanded['intro.gdc'], basic['intro.gdc'])

    def test_structural_selection_requires_display_only_uses_and_protects_spacing(self):
        def token(kind, index=0):
            return kind, index, 1

        # A value passed to a drawing helper and then used as a key must not change.
        strings = {0: (0, 0, 'Next chapter'), 1: (0, 0, 'Open'),
                   2: (0, 0, 'THE COLLECTOR'), 3: (0, 0, 'res://bad.png')}
        call = lambda i: [token(2), token(77), token(3, i), token(78)]
        tokens = sum((call(i) for i in strings), []) + [token(73), token(3, 1), token(74)]
        fake = godot.Script(b'', strings, [], dict.fromkeys(strings, 1), ['txt'], tokens)
        self.assertEqual(godot._structured_slots(fake, 'menu.gdc', collector=True), [(0, 1, 'display')])
        row = godot._text_entry(' SKIPPING >> ', protect_edges=True)
        self.assertEqual(godot.validate_row(row, '[PLACEHOLDER_0]PULANDO >>[PLACEHOLDER_1]'), ' PULANDO >> ')

    def test_memory_only_and_partial_reuse_with_reports_and_archived_review(self):
        from unittest.mock import patch
        from translator_core.unofficial_translate import ARGOS_LOCAL, _Progress

        with tempfile.TemporaryDirectory(dir=Path.cwd() / '.tmp_tests') as tmp, patch.dict(os.environ, {'INTERFACE_TRADUTORES_MEMORY_DIR': tmp}):
            root = Path(tmp)
            project = project_fixture(root)
            workspace = root / 'work'
            result = exportar('godot', project, workspace)
            source = Path(result.generated_files[0])
            self.assertEqual(result.report['new'], 11)
            self.assertEqual(result.report['reused'], 0)
            text = source.read_text(encoding='utf-8-sig')
            source.write_text(text.replace('New Game', 'Novo jogo'), encoding='utf-8')
            applied = importar('godot', project, workspace, source, False)
            self.assertTrue(applied.success, applied.message)
            self.assertEqual(applied.report['saved'], 1)
            self.assertEqual(godot_memory.list_memories()[0].entries_count, 1)

            result = exportar('godot', project, workspace)
            self.assertEqual(result.report['reused'], 1)
            self.assertNotIn('New Game', source.read_text(encoding='utf-8-sig'))
            doc = godot_editor.load_txt(project, source.parent, source)
            self.assertEqual(doc.rows[0].translation, 'Novo jogo')
            self.assertEqual(doc.rows[0].target, source.resolve())
            self.assertIsNone(doc.rows[0].txt_line)
            self.assertEqual(doc.rows[1].txt_line, 2)
            state = _Progress.load(source, '', ARGOS_LOCAL)
            for value in state.pending():
                state.record(value, 'PT ' + value)
            translated = state.finish()
            self.assertNotIn('Novo jogo', translated.read_text(encoding='utf-8-sig'))
            result = importar('godot', project, workspace, translated, False)
            self.assertTrue(result.success, result.message)
            copied = Path(result.report['copy'])
            self.assertEqual(result.report['reused'], 1)
            doc = godot_editor.load_txt(project, copied, copied / godot.REVIEW_FILENAME, archived=True)
            self.assertEqual(doc.rows[0].translation, 'Novo jogo')
            self.assertEqual(doc.rows[1].translation, 'PT Continue')
            self.assertEqual(json.loads((copied / godot.IMPORT_REPORT).read_bytes())['applied'], 11)

            result = exportar('godot', project, workspace)
            self.assertEqual(result.report['new'], 0)
            self.assertTrue(godot.memory_only(godot.read_plan(project, source.parent)))
            self.assertTrue(importar('godot', project, workspace, source, False).success)
            doc = godot_editor.load_txt(project, source.parent, source)
            reviewed = godot_editor.save_review(doc, {0: 'Nova partida'}, source.parent)
            result = importar('godot', project, workspace, reviewed, False)
            self.assertTrue(result.success, result.message)
            self.assertEqual(result.report['reused'], 10)
            exportar('godot', project, workspace)
            self.assertEqual(godot_editor.load_txt(project, source.parent, source).rows[0].translation, 'Nova partida')

    def test_memory_can_be_seeded_from_verified_copy_and_ignored(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory(dir=Path.cwd() / '.tmp_tests') as tmp, patch.dict(os.environ, {'INTERFACE_TRADUTORES_MEMORY_DIR': tmp}):
            root = Path(tmp)
            project = project_fixture(root)
            workspace = root / 'work'
            source = Path(exportar('godot', project, workspace, use_translation_memory=False).generated_files[0])
            source.write_text(source.read_text(encoding='utf-8-sig').replace('New Game', 'Novo jogo'), encoding='utf-8')
            result = importar('godot', project, workspace, source, False)
            self.assertTrue(result.success, result.message)
            self.assertFalse(godot_memory.has_memory(project))
            copy = Path(result.report['copy'])
            self.assertEqual(godot.seed_memory_from_copy(project, copy), 1)
            self.assertTrue(godot_memory.has_memory(project))
            self.assertEqual(exportar('godot', project, workspace, use_translation_memory=False).report['reused'], 0)
            self.assertEqual(exportar('godot', project, workspace).report['reused'], 1)
            archived = copy / godot.REVIEW_FILENAME
            archived.write_text(archived.read_text(encoding='utf-8-sig').replace('Novo jogo', 'Nova partida'), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'textos aplicados'):
                godot.seed_memory_from_copy(project, copy)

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
                    for widget in (window.renpy_controls, window.unity_controls, window.force_language_check,
                                   window.backup_check, window.argos_reuse_google, window.rpgm_overlay_check, window.lint_button,
                                   *(window.nav_buttons[i] for i in (PAGE_REVIEW, PAGE_RPGM_REVIEW))):
                        self.assertTrue(widget.isHidden())
                    self.assertFalse(window.reuse_check.isHidden())
                    self.assertFalse(window.nav_buttons[PAGE_MEMORY].isHidden())
                    self.assertTrue(window.godot_export_report_button.isEnabled())
                    window.open_memory_manager('godot')
                    self.assertEqual(window.memory_engine.currentData(), 'godot')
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
                    output.write_text(output.read_text(encoding='utf-8-sig').replace('New Game', 'New Game [PLACEHOLDER_0]'),
                                      encoding='utf-8-sig')
                    window.load_godot_review()
                    window.godot_review.only_blocking.setChecked(True)
                    self.assertEqual(window.godot_review.model.blockers, {0})
                    window.godot_review.translation.setPlainText('Novo jogo')
                    window.godot_review.refresh_issues()
                    self.assertEqual(window.godot_review.proxy.rowCount(), 1)
                    self.assertIn('Corrigido no rascunho', window.godot_review.issue_model.index(0, 0).data())
                    window.godot_review.save_button.click()
                    self.assertFalse(window.godot_review.issue_model.items)
                    self.assertTrue(window.translated_input.text().endswith(godot.REVIEW_FILENAME))
                    self.assertIsNone(godot.latest_copy(project, window.godot_workspace()))
                    window.translated_input.clear()
                    window.load_godot_review()
                    self.assertEqual(window.godot_review.model.doc.rows[0].translation, 'Novo jogo')
                    self.assertTrue(window.translated_input.text().endswith(godot.REVIEW_FILENAME))
                    window.godot_review.mode.setCurrentIndex(1)
                    self.assertIn("Ainda não há uma cópia", window.godot_review.status.text())
                    window.godot_review.mode.setCurrentIndex(0)
                    self.assertEqual(window.godot_review.model.doc.rows[0].translation, 'Novo jogo')
                    window.engine_combo.setCurrentIndex(window.engine_combo.findData('renpy'))
                    self.assertTrue(window.nav_buttons[PAGE_GODOT_REVIEW].isHidden())
                    self.assertNotEqual(window.stack.currentIndex(), PAGE_GODOT_REVIEW)
                finally:
                    window.close()
                    app.processEvents()
