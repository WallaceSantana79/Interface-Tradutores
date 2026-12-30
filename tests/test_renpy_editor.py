import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translator_core import renpy_editor as editor
from translator_core.orchestrator import exportar, importar, pre_validar_importacao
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
    def test_review_only_flags_unchanged_text_when_there_is_text_to_translate(self):
        for file, source, warns in (
            ("script.rpy", "{image=some_long_path.png}", False),
            ("common.rpy", "{#file_time}%A, %B %d %Y, %H:%M", False),
            ("script.rpy", "This text needs translation.", True),
        ):
            protected, tags = editor.core.proteger_placeholders(source)
            row = editor.ReviewRow(file, 1, source, source, protected_source=protected, placeholders=tuple(tags), block="strings")
            with self.subTest(source=source):
                self.assertEqual(any(issue.reason == "Texto igual ao original." for issue in editor.row_issues(row, 0, source)), warns)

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

    def test_spacing_slots_preserved_on_new_and_legacy_exports(self):
        fragment = '\ntranslate portuguese spacing:\n    # e " "\n    e " "\n'
        self.script.write_text(PLAN + fragment, encoding="utf-8")
        core = editor.core
        result = exportar("renpy", self.project, self.workspace, use_translation_memory=False)
        self.assertTrue(result.success, result.message)
        source = self.renpy / core.TRANSLATIONS_FILENAME
        plan_path = self.renpy / core.EXPORT_PLAN_FILENAME
        plan = json.loads(plan_path.read_bytes())
        self.assertEqual(plan["files"][0]["items"][-1]["status"], "skip")
        self.assertNotIn("\n \n", source.read_text(encoding="utf-8-sig"))

        # Simulate a workspace exported before whitespace-only slots were skipped.
        plan["files"][0]["items"][-1]["status"] = "new"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        with source.open("a", encoding="utf-8") as stream:
            stream.write(" \n\n")
        with (self.renpy / core.PLACEHOLDERS_FILENAME).open("a", encoding="utf-8") as stream:
            stream.write("\n")
        translated = self.renpy / "translation.txt"
        content = source.read_text(encoding="utf-8-sig").replace("Save game", "Salvar agora")
        content = content.replace("[PLACEHOLDER_0]. We... emailed?", "[PLACEHOLDER_0]. Mandamos um e-mail?")
        translated.write_text(content.rstrip() + "\n", encoding="utf-8")
        checked = pre_validar_importacao("renpy", self.project, self.workspace, translated)
        self.assertTrue(checked.success, checked.message)
        self.assertEqual(checked.warnings, [])
        doc = editor.load_txt(self.project, "portuguese", self.renpy, translated)
        self.assertEqual(len(doc.rows), 3)
        self.assertFalse(any(issue.blocking for issue in doc.warnings()))
        result = importar("renpy", self.project, self.workspace, translated, criar_backup=False)
        self.assertTrue(result.success, result.message)
        self.assertIn('new "Salvar agora"', self.script.read_text(encoding="utf-8-sig"))
        self.assertIn(fragment.strip(), self.script.read_text(encoding="utf-8-sig"))

    def test_spacing_compatibility_does_not_allow_missing_dialogue(self):
        self.assertEqual(editor.core._legacy_spacing_tail(["Line", " ", "Other line", " "], 1), [])
        self.assertEqual(editor.core._legacy_spacing_tail(["Line", " "], 1), [" "])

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

    def test_bad_memory_is_exported_again_and_saved_plan_preserves_original_only_for_bad_slots(self):
        core = editor.core
        self.script.write_text('translate portuguese sample:\n    # e "{i}Hi{/i}"\n    e ""\n'
                               '    # e "[name]"\n    e ""\n    # e "Bye"\n    e ""\n', encoding="utf-8")
        source, tags = core.proteger_placeholders("{i}Hi{/i}")
        collision, other_tags = core.proteger_placeholders("[name]")
        bad = {"source": source, "placeholders": tags, "translation": "[PLACEHOLDER_0]Oi"}
        wrong_tags = {"source": collision, "placeholders": ["[other]"], "translation": collision}
        memory_path = core._save_translation_memory(self.project, {"entries": {
            core._source_hash(source): bad, core._source_hash(collision): wrong_tags,
        }})
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        txt = self.renpy / "all_translations.txt"
        lines = core.carregar_traducoes_global(txt)["ARQUIVO_000"]
        self.assertEqual(lines, [source, collision, "Bye"])

        # Recreate a plan made before the export started rejecting invalid memory entries.
        plan_path = self.renpy / core.EXPORT_PLAN_FILENAME
        plan = json.loads(plan_path.read_bytes())
        items = plan["files"][0]["items"]
        items[0].update(status="memory", translation=bad["translation"])
        items[1]["new_index"], items[2]["new_index"] = 0, 1
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        txt.write_text(f"=== ARQUIVO_000 ===\n{collision}\n\nBye\n\n", encoding="utf-8")
        translated = self.renpy / "translated.txt"
        translated.write_text("=== ARQUIVO_000 ===\nsem marcador\n\nAdeus\n\n", encoding="utf-8")
        before = self.script.read_bytes()
        blocked = importar("renpy", self.project, self.workspace, translated, criar_backup=False)
        self.assertFalse(blocked.success)
        self.assertIn("Placeholders alterados", blocked.message)
        self.assertEqual(self.script.read_bytes(), before)

        translated.write_text(f"=== ARQUIVO_000 ===\n{collision}\n\nAdeus\n\n", encoding="utf-8")
        doc = editor.load_txt(self.project, "portuguese", self.renpy, translated)
        self.assertEqual(doc.rows[0].translation, "{i}Hi{/i}")
        self.assertTrue(any(issue.row == 0 and not issue.blocking and issue.reason == core.MEMORY_FALLBACK_NOTICE
                            for issue in doc.issues))
        result = importar("renpy", self.project, self.workspace, translated, criar_backup=False)
        self.assertTrue(result.success, result.message)
        self.assertEqual(result.report["files"][0]["memory_fallbacks"], 1)
        self.assertEqual(result.report["files"][0]["reused"], 0)
        self.assertIn(core.MEMORY_FALLBACK_NOTICE, Path(result.log_file).read_text(encoding="utf-8"))
        self.assertIn('    e "{i}Hi{/i}"', self.script.read_text(encoding="utf-8-sig"))
        self.assertIn('    e "Adeus"', self.script.read_text(encoding="utf-8-sig"))
        self.assertEqual(json.loads(memory_path.read_bytes())["entries"][core._source_hash(source)], bad)
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        self.assertEqual(core.carregar_traducoes_global(txt)["ARQUIVO_000"], [source])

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

    def test_old_memory_with_matching_unescaped_quotes_is_repaired_in_review_and_import(self):
        core = editor.core
        source = r'\"Have fun at work!\"'
        wrapped = r'\"Divirta-se no trabalho!\"'
        self.script.write_text(f'translate portuguese quoted:\n    # e "{source}"\n    e ""\n', encoding="utf-8")
        memory_path = core._save_translation_memory(self.project, {"entries": {core._source_hash(source): {
            "source": source, "placeholders": [], "translation": '"Divirta-se no trabalho!"',
        }}})
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        txt = self.renpy / "all_translations.txt"
        doc = editor.load_txt(self.project, "portuguese", self.renpy, txt)
        self.assertEqual(doc.rows[0].translation, wrapped)
        self.assertFalse(any("Aspas internas" in issue.reason for issue in doc.warnings()))
        result = importar("renpy", self.project, self.workspace, txt, criar_backup=False)
        self.assertTrue(result.success, result.message)
        self.assertFalse(any("aspas internas" in warning for warning in result.warnings))
        self.assertIn(f'    e "{wrapped}"', self.script.read_text(encoding="utf-8-sig"))
        self.assertEqual(json.loads(memory_path.read_bytes())["entries"][core._source_hash(source)]["translation"], wrapped)

    def test_old_memory_with_missing_line_break_is_repaired_on_disk(self):
        core = editor.core
        source = r'Done. \nNext step.'
        repaired = r'Terminei. \nPróximo passo.'
        self.script.write_text(f'translate portuguese broken:\n    # e "{source}"\n    e ""\n', encoding="utf-8")
        memory = core._save_translation_memory(self.project, {"entries": {core._source_hash(source): {
            "source": source, "placeholders": [], "translation": 'Terminei. Próximo passo.',
        }}})
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        txt = self.renpy / "all_translations.txt"
        doc = editor.load_txt(self.project, "portuguese", self.renpy, txt)
        self.assertEqual(doc.rows[0].translation, repaired)
        self.assertTrue(importar("renpy", self.project, self.workspace, txt, criar_backup=False).success)
        self.assertIn(f'    e "{repaired}"', self.script.read_text(encoding="utf-8-sig"))
        self.assertEqual(json.loads(memory.read_bytes())["entries"][core._source_hash(source)]["translation"], repaired)

    def test_speaker_corrections_reuse_only_matching_character_and_game(self):
        source = "I'm tired."

        def story(speakers, initial):
            prefixes = [speaker + " " if speaker else "" for speaker in speakers]
            return "\n".join(
                f'translate portuguese line_{index}:\n    # {prefix}"{source}"\n    {prefix}"{initial}"\n'
                for index, prefix in enumerate(prefixes)
            )

        self.script.write_text(story(["ana happy", "joao"], "Estou com sono."), encoding="utf-8")
        txt = self.renpy / "all_translations.txt"
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        txt.write_text(txt.read_text(encoding="utf-8-sig").replace(source, "Estou com sono."), encoding="utf-8")
        self.assertTrue(importar("renpy", self.project, self.workspace, txt, criar_backup=False).success)

        doc = editor.load_game(self.project, "portuguese")
        self.assertEqual([row.speaker for row in doc.rows], ["ana", "joao"])
        notices = editor.save_review(doc, {0: "Estou cansada.", 1: "Estou cansado."}, self.renpy, update_memory=True)
        self.assertIn("2 fala(s)", notices[-1])
        info, = editor.core.list_translation_memories()
        self.assertEqual(info.entries_count, 3)

        updated = self.root / "Example-v0.5-pc"
        script = updated / "game/tl/portuguese/chapter2.rpy"
        script.parent.mkdir(parents=True)
        script.write_text(story(["joao", "bea", "ana sad", ""], source), encoding="utf-8")
        result = exportar("renpy", updated, self.workspace)
        self.assertTrue(result.success, result.message)
        self.assertEqual((result.report["reused"], result.report["new"]), (2, 2))
        review = editor.load_txt(updated, "portuguese", self.renpy, txt)
        self.assertEqual([row.translation for row in review.rows], ["Estou cansado.", source, "Estou cansada.", source])
        self.assertEqual([row.speaker for row in review.rows], ["joao", "bea", "ana", None])
        txt.write_text(txt.read_text(encoding="utf-8-sig").replace(source, "Bateu o cansaco."), encoding="utf-8")
        result = importar("renpy", updated, self.workspace, txt, criar_backup=False)
        self.assertTrue(result.success, result.message)
        self.assertEqual([row.translation for row in editor.load_game(updated, "portuguese").rows],
                         ["Estou cansado.", "Bateu o cansaco.", "Estou cansada.", "Bateu o cansaco."])
        memory = json.loads(info.path.read_text(encoding="utf-8"))
        source_hash = editor.core._source_hash(source)
        self.assertEqual(memory["entries"][source_hash]["translation"], "Estou com sono.")
        self.assertEqual(set(memory["speaker_entries"][source_hash]), {"ana", "joao"})
        self.assertEqual(memory["speaker_entries"][source_hash]["ana"]["use_count"], 1)

        unrelated = self.root / "Another game"
        script = unrelated / "game/tl/portuguese/chapter2.rpy"
        script.parent.mkdir(parents=True)
        script.write_text(story(["ana"], source), encoding="utf-8")
        self.assertEqual(exportar("renpy", unrelated, self.workspace).report["reused"], 0)

    def test_narration_and_one_off_edits_do_not_create_character_memory(self):
        self.script.write_text(
            'translate portuguese narration:\n    # "I am here."\n    "Estou aqui."\n'
            'translate portuguese dialogue:\n    # e "You are here."\n    e "Voce esta aqui."\n',
            encoding="utf-8",
        )
        doc = editor.load_game(self.project, "portuguese")
        notices = editor.save_review(doc, {0: "Aqui estou."}, self.renpy, update_memory=True)
        self.assertIn("sem personagem identificado", notices[-1])
        doc = editor.load_game(self.project, "portuguese")
        editor.save_review(doc, {1: "Olha quem apareceu."}, self.renpy)
        self.assertFalse(editor.core.list_translation_memories())

    def test_character_change_after_export_requires_new_export(self):
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        self.script.write_text(PLAN.replace('e "', 'mc "'), encoding="utf-8")
        txt = self.renpy / "all_translations.txt"
        with self.assertRaisesRegex(ValueError, r"mudou desde a exportação"):
            editor.load_txt(self.project, "portuguese", self.renpy, txt)
        result = importar("renpy", self.project, self.workspace, txt, criar_backup=False)
        self.assertFalse(result.success)
        self.assertIn("mudou desde a exportação", result.message)

    def test_character_memory_preserves_conflicting_occurrence_edits(self):
        doc = editor.load_game(self.project, "portuguese")
        notices = editor.save_review(doc, {0: "[player_name]. Sim.", 1: "[player_name]. Não."}, self.renpy, update_memory=True)
        self.assertIn("1 conflito(s)", notices[-1])
        self.assertFalse(editor.core.list_translation_memories())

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
