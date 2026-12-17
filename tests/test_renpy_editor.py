import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translator_core import renpy_editor as editor
from translator_core.orchestrator import exportar, importar
from translator_core.renpy_review import list_backups, restore_backup


PLAN = (
    '# game/script.rpy:12\ntranslate portuguese hello:\n'
    '    # e "[player_name]. We... emailed?"\n    voice "line.ogg"\n'
    '    e "[player_name]Nos... mandamos um email?" with dissolve\n\n'
    'translate portuguese repeated:\n    # e "[player_name]. We... emailed?"\n'
    '    e "[player_name]. Outra vez."\n\n'
    'translate portuguese strings:\n    old "Save game"\n    new "Salvar jogo"\n'
)


class RenpyEditorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "Example"
        self.script = self.project / "game/tl/portuguese/script.rpy"
        self.script.parent.mkdir(parents=True)
        self.original = b"\xef\xbb\xbf" + PLAN.replace("\n", "\r\n").encode()
        self.script.write_bytes(self.original)
        self.workspace = self.root / "workspace"
        self.renpy = self.workspace / "renpy"
        env = patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(self.root / "memory")})
        env.start()
        self.addCleanup(env.stop)

    def test_game_review_changes_only_selected_string_and_restores_backup(self):
        doc = editor.load_game(self.project, "portuguese")
        self.assertEqual([row.line for row in doc.rows], [5, 9, 13])
        self.assertIn("pontuação", doc.warnings()[0].reason)
        editor.save_review(doc, {0: "[player_name]. Nós... mandamos um e-mail?"}, self.renpy)
        expected = self.original.replace(b"[player_name]Nos... mandamos um email?", "[player_name]. Nós... mandamos um e-mail?".encode())
        self.assertEqual(self.script.read_bytes(), expected)
        restore_backup(self.renpy, self.project, list_backups(self.renpy, self.project)[0]["path"])
        self.assertEqual(self.script.read_bytes(), self.original)

    def test_external_edit_preserves_drafts_and_disk(self):
        doc = editor.load_game(self.project, "portuguese")
        new = self.original + b"\r\n# external\r\n"
        self.script.write_bytes(new)
        draft = {2: "Gravar"}
        with self.assertRaisesRegex(ValueError, "fora do app"):
            editor.save_review(doc, draft, self.renpy)
        self.assertEqual(self.script.read_bytes(), new)
        self.assertEqual(draft, {2: "Gravar"})

    def test_failed_multi_file_write_rolls_back(self):
        extra = self.script.with_name("second.rpy")
        extra.write_bytes(self.original)
        doc = editor.load_game(self.project, "portuguese")
        replace = os.replace
        def fail_staged(temp, target):
            if target == extra:
                raise OSError("test failure")
            replace(temp, target)
        with patch.object(editor.os, "replace", side_effect=fail_staged), self.assertRaises(OSError):
            editor.save_review(doc, {0: "[player_name]. Corrigido.", 3: "[player_name]. Corrigido."}, self.renpy)
        self.assertEqual(self.script.read_bytes(), self.original)
        self.assertEqual(extra.read_bytes(), self.original)

    def test_legacy_and_planned_txt_preserve_real_lines_and_game(self):
        for use_memory in (False, True):
            with self.subTest(use_memory=use_memory):
                export = exportar("renpy", self.project, self.workspace, use_translation_memory=use_memory)
                self.assertTrue(export.success, export.message)
                txt = self.renpy / "translation.txt"
                exported = (self.renpy / "all_translations.txt").read_text(encoding="utf-8-sig")
                txt.write_bytes(exported.replace("\n", "\r\n").encode("utf-8-sig"))
                doc = editor.load_txt(self.project, "portuguese", self.renpy, txt)
                self.assertEqual(doc.rows[0].line, 5)
                self.assertEqual(doc.rows[0].txt_line, 2)
                self.assertEqual(doc.rows[2].txt_line, 6)
                editor.save_review(doc, {0: '[player_name]. Vocês disseram "oi".'}, self.renpy)
                expected = exported.replace("[PLACEHOLDER_0]. We... emailed?", '[PLACEHOLDER_0]. Vocês disseram \\"oi\\".', 1)
                self.assertEqual(txt.read_bytes(), expected.replace("\n", "\r\n").encode("utf-8-sig"))
                self.assertEqual(self.script.read_bytes(), self.original)

    def test_inconsistent_txt_never_maps_to_nearby_dialogues(self):
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        txt = self.renpy / "other.txt"
        txt.write_text("=== ARQUIVO_000 ===\nOnly one line.\n", encoding="utf-8")
        doc = editor.load_txt(self.project, "portuguese", self.renpy, txt)
        self.assertTrue(doc.issues[0].blocking)
        self.assertTrue(all(row.target is None for row in doc.rows))

    def test_memory_is_optional_and_reused_rows_are_read_only_in_txt(self):
        doc = editor.load_game(self.project, "portuguese")
        editor.save_review(doc, {0: "[player_name]. Correção."}, self.renpy, update_memory=True)
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        txt = self.renpy / "all_translations.txt"
        review = editor.load_txt(self.project, "portuguese", self.renpy, txt)
        self.assertEqual(review.rows[0].translation, "[player_name]. Correção.")
        self.assertIsNone(review.rows[0].target)
        self.assertIsNone(review.rows[1].target)
        self.assertIsNotNone(review.rows[2].target)
        self.assertTrue(importar("renpy", self.project, self.workspace, txt, criar_backup=False).success)
        self.assertIn("[player_name]. Correção.", self.script.read_text(encoding="utf-8-sig"))

    def test_refuses_corrupted_variables_and_ambiguous_blocks(self):
        doc = editor.load_game(self.project, "portuguese")
        with self.assertRaisesRegex(ValueError, "variáveis"):
            editor.save_review(doc, {0: "Sem variável."}, self.renpy)
        self.script.write_text(
            'translate portuguese complicated:\n    # e "This is a longer text."\n    e "Parte 1."\n    e "Parte 2."\n',
            encoding="utf-8",
        )
        row, = editor.load_game(self.project, "portuguese").rows
        self.assertIsNone(row.target)

    def test_mode_helper_is_opt_in_and_never_overwrites_foreign_file(self):
        game = self.project / "game"
        helper = game / editor.HELPER_NAME
        self.assertEqual(editor.review_helper_state(self.project), "off")
        editor.set_review_helper(self.project, True)
        self.assertEqual(editor.review_helper_state(self.project), "on")
        compiled = helper.with_suffix(".rpyc")
        compiled.touch()
        editor.set_review_helper(self.project, False)
        self.assertFalse(helper.exists())
        self.assertFalse(compiled.exists())
        helper.write_bytes(b"# manual")
        with self.assertRaises(ValueError):
            editor.set_review_helper(self.project, True)
        with self.assertRaises(ValueError):
            editor.set_review_helper(self.project, False)
        self.assertEqual(helper.read_bytes(), b"# manual")
