from __future__ import annotations

import json
import os
import shutil
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from translator_core.orchestrator import exportar, importar, pre_validar_importacao
from translator_core.renpy_core import (
    backup_translation_memory,
    delete_translation_memory,
    list_translation_memories,
    translation_memory_root,
)


class CoreWorkflowTests(unittest.TestCase):
    def test_renpy_excludes_selected_subfolders_only(self) -> None:
        project = self.root / "Filter Game"
        tl = project / "game" / "tl" / "portuguese"
        for folder in ("gallery/nested", "versions", "story"):
            (tl / folder).mkdir(parents=True)
            (tl / folder / "script.rpy").write_text(f'# e "{folder}"\ne "{folder}"\n', encoding="utf-8")
        result = exportar("renpy", project, self.workspace, renpy_excluded_folders=["gallery", "versions"])
        self.assertTrue(result.success, result.message)
        txt = (self.workspace / "renpy" / "all_translations.txt").read_text(encoding="utf-8-sig")
        self.assertIn("story", txt)
        self.assertNotIn("gallery", txt)
        self.assertNotIn("versions", txt)
        self.assertTrue((tl / "gallery" / "nested" / "script.rpy").exists())
        invalid = exportar("renpy", project, self.workspace, renpy_excluded_folders=["../story"])
        self.assertFalse(invalid.success)

    def test_renpy_import_preserves_empty_slots_without_counting_them_as_translated(self) -> None:
        project = self.root / "Empty Slots Game"
        tl = project / "game/tl/portuguese"
        tl.mkdir(parents=True)
        script = tl / "script.rpy"
        original = (
            'translate portuguese sample:\n'
            '    # e ""\n    e ""\n'
            '    # ""\n    ""\n'
            '    # "Who" "Hello"\n    "Quem" "Hello"\n'
            '    # "" "One"\n    "" "One"\n'
            '    # voice "clip.ogg"\n    voice "clip.ogg"\n'
            '    # e "Next"\n    e "Next"\n'
            'translate portuguese strings:\n'
            '    old ""\n    new ""\n'
            '    old "Last"\n    new "Last"\n'
        )
        script.write_text(original, encoding="utf-8")
        self.assertTrue(exportar("renpy", project, self.workspace).success)
        txt = self.workspace / "renpy/all_translations.txt"
        content = txt.read_text(encoding="utf-8-sig")
        for source, target in (("Who", "Pessoa"), ("Hello", "Oi"), ("One", "Um"), ("Next", "Seguinte"), ("Last", "Fim")):
            content = content.replace(source, target)
        txt.write_text(content, encoding="utf-8-sig")
        result = importar("renpy", project, self.workspace, txt, criar_backup=False)
        self.assertTrue(result.success, result.message)
        actual = script.read_text(encoding="utf-8-sig")
        for part in ('# e ""\n    e ""', '# ""\n    ""', '"Pessoa" "Oi"', '"" "Um"',
                     '# voice "clip.ogg"\n    voice "clip.ogg"', 'e "Seguinte"',
                     'old ""\n    new ""', 'new "Fim"'):
            self.assertIn(part, actual)
        self.assertEqual(result.report["files"][0]["applied"], 5)

    def test_renpy_invalid_text_fails_before_replacement_and_quotes_are_reported(self) -> None:
        project = self.root / "Validation Game"
        tl = project / "game" / "tl" / "portuguese"
        tl.mkdir(parents=True)
        script = tl / "script.rpy"
        original = '# e "Hello"\ne "Hello"\n'
        script.write_text(original, encoding="utf-8")
        self.assertTrue(exportar("renpy", project, self.workspace).success)
        txt = self.workspace / "renpy" / "all_translations.txt"
        content = txt.read_text(encoding="utf-8-sig")
        for invalid in ("texto\x00invalido", "texto\nquebrado", "texto\\"):
            txt.write_text(content.replace("Hello", invalid), encoding="utf-8-sig")
            result = importar("renpy", project, self.workspace, txt, criar_backup=False)
            self.assertFalse(result.success, invalid)
            self.assertEqual(script.read_text(encoding="utf-8"), original)
        txt.write_text(content.replace("Hello", 'Oi "voce'), encoding="utf-8-sig")
        result = importar("renpy", project, self.workspace, txt, criar_backup=False)
        self.assertTrue(result.success, result.message)
        self.assertTrue(result.report["files"][0]["warnings"])
        self.assertIn(r'\"voce', script.read_text(encoding="utf-8-sig"))

    def test_renpy_reimport_recovers_duplicated_quote_suffix_without_losing_modifiers(self) -> None:
        project = self.root / "Quoted Game"
        script = project / "game/tl/portuguese/script.rpy"
        script.parent.mkdir(parents=True)
        source = r'Hello \"friend\"!'
        target = r'Oi \"amigo\"!'
        modifiers = ' (mute=1) with hpunch2() nointeract id example # keep'
        for tail in ('', r'amigo\"!"', r'friend\"!"'):
            with self.subTest(tail=tail):
                script.write_text(f'translate portuguese sample:\n    # e "{source}"\n    e "{target}"{tail}{modifiers}\n', encoding="utf-8")
                from translator_core.renpy_core import _extract_text_slots
                self.assertEqual(_extract_text_slots(script)[2], ["e"])
                self.assertTrue(exportar("renpy", project, self.workspace, use_translation_memory=False).success)
                txt = self.workspace / "renpy/all_translations.txt"
                txt.write_text(txt.read_text(encoding="utf-8-sig").replace(source, target), encoding="utf-8-sig")
                for _ in range(2):
                    result = importar("renpy", project, self.workspace, txt, criar_backup=False)
                    self.assertTrue(result.success, result.message)
                    self.assertIn(f'    e "{target}"{modifiers}\n', script.read_text(encoding="utf-8-sig"))
        malformed = f'translate portuguese sample:\n    # e "{source}"\n    e "{target}"unknown\n'
        script.write_text(malformed, encoding="utf-8")
        result = importar("renpy", project, self.workspace, txt, criar_backup=False)
        self.assertFalse(result.success)
        self.assertIn("trecho inesperado", result.message)
        self.assertEqual(script.read_text(encoding="utf-8"), malformed)

    def test_renpy_memory_identity_detects_conflicting_executable(self) -> None:
        first = self.root / "Shared Game v0.4 pc"
        first_tl = first / "game" / "tl" / "portuguese"
        first_tl.mkdir(parents=True)
        (first / "Original.exe").touch()
        (first_tl / "script.rpy").write_text('# e "Hello"\ne "Hello"\n', encoding="utf-8")
        self.assertTrue(exportar("renpy", first, self.workspace).success)
        txt = self.workspace / "renpy" / "all_translations.txt"
        txt.write_text(txt.read_text(encoding="utf-8-sig").replace("Hello", "Ola"), encoding="utf-8-sig")
        self.assertTrue(importar("renpy", first, self.workspace, txt, criar_backup=False).success)

        second = self.root / "Shared Game v0.5 pc"
        second_tl = second / "game" / "tl" / "portuguese"
        second_tl.mkdir(parents=True)
        (second_tl / "script.rpy").write_text('# e "Hello"\ne "Hello"\n', encoding="utf-8")
        (second / "Different.exe").touch()
        result = exportar("renpy", second, self.workspace)
        self.assertFalse(result.success)
        self.assertIn("pode pertencer a outro jogo", result.message)
        self.assertTrue(exportar("renpy", second, self.workspace, allow_identity_conflict=True).success)

        (second / "Different.exe").unlink()
        (second / "Original.exe").touch()
        self.assertTrue(exportar("renpy", second, self.workspace).success)

    def setUp(self) -> None:
        base = Path.cwd() / ".tmp_tests"
        base.mkdir(parents=True, exist_ok=True)
        self.root = base / f"core_test_{uuid.uuid4().hex}"
        self.root.mkdir(parents=True, exist_ok=True)
        self.workspace = self.root / "workspace"
        self.env_patcher = patch.dict(
            os.environ,
            {"INTERFACE_TRADUTORES_MEMORY_DIR": str(self.root / "translation_memory")},
        )
        self.env_patcher.start()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_renpy_export_and_import(self) -> None:
        project = self.root / "renpy_game"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)
        script_path = tl_dir / "script.rpy"
        script_path.write_text(
            '# "Hello [player]"\n'
            'e "Hello [player]"\n',
            encoding="utf-8-sig",
        )

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        self.assertTrue(translated_path.exists())
        content = translated_path.read_text(encoding="utf-8-sig")
        translated_path.write_text(
            content.replace("Hello [PLACEHOLDER_0]", "Oi [PLACEHOLDER_0]"),
            encoding="utf-8-sig",
        )

        pre = pre_validar_importacao("renpy", project, self.workspace, translated_path)
        self.assertTrue(pre.success, pre.message)

        import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        final_text = script_path.read_text(encoding="utf-8-sig")
        self.assertIn('"Oi [player]"', final_text)

    def test_renpy_report_backup_and_validation_before_replacement(self) -> None:
        project = self.root / "safe_game"
        tl = project / "game" / "tl" / "portuguese"
        tl.mkdir(parents=True)
        first = tl / "a.rpy"
        second = tl / "b.rpy"
        original_a = '# e "Hello [player]"\ne "Hello [player]"\n'
        original_b = '# e "Bye"\ne "Bye"\n'
        first.write_text(original_a, encoding="utf-8")
        second.write_text(original_b, encoding="utf-8")
        exported = exportar("renpy", project, self.workspace)
        self.assertEqual(exported.report["total"], 2)
        self.assertEqual(exported.report["new"], 2)
        txt = self.workspace / "renpy" / "all_translations.txt"
        content = txt.read_text(encoding="utf-8-sig")
        txt.write_text(content.replace("[PLACEHOLDER_0]", ""), encoding="utf-8-sig")
        failed = importar("renpy", project, self.workspace, txt, criar_backup=True)
        self.assertFalse(failed.success)
        self.assertEqual(first.read_text(encoding="utf-8"), original_a)
        self.assertEqual(second.read_text(encoding="utf-8"), original_b)
        self.assertFalse(list(tl.glob(".tradutores_*.tmp")))
        txt.write_text(content.replace("Hello", "Ola").replace("Bye", "Tchau"), encoding="utf-8-sig")
        result = importar("renpy", project, self.workspace, txt, criar_backup=True)
        self.assertTrue(result.success, result.message)
        self.assertEqual([entry["applied"] for entry in result.report["files"]], [1, 1])
        self.assertEqual((Path(result.report["backup"]) / first.relative_to(project)).read_text(encoding="utf-8"), original_a)
        self.assertTrue((self.workspace / "renpy" / "renpy_import_report.json").is_file())

    def test_renpy_changed_source_cancels_all_files(self) -> None:
        project = self.root / "changed_game"
        tl = project / "game" / "tl" / "portuguese"
        tl.mkdir(parents=True)
        first = tl / "a.rpy"
        second = tl / "b.rpy"
        original = '# e "Hello"\ne "Hello"\n'
        first.write_text(original, encoding="utf-8")
        second.write_text(original, encoding="utf-8")
        self.assertTrue(exportar("renpy", project, self.workspace).success)
        second.write_text(original.replace("Hello", "Changed"), encoding="utf-8")
        txt = self.workspace / "renpy" / "all_translations.txt"
        result = importar("renpy", project, self.workspace, txt, criar_backup=True)
        self.assertFalse(result.success)
        self.assertIn("mudou desde a exportação", result.message)
        self.assertEqual(first.read_text(encoding="utf-8"), original)

    def test_renpy_partial_commit_reports_backup_and_does_not_update_memory(self) -> None:
        project = self.root / "partial_game"
        tl = project / "game" / "tl" / "portuguese"
        tl.mkdir(parents=True)
        for name in ("a.rpy", "b.rpy"):
            (tl / name).write_text('# e "Hello"\ne "Hello"\n', encoding="utf-8")
        self.assertTrue(exportar("renpy", project, self.workspace).success)
        txt = self.workspace / "renpy" / "all_translations.txt"
        txt.write_text(txt.read_text(encoding="utf-8-sig").replace("Hello", "Ola"), encoding="utf-8-sig")
        replace = os.replace
        calls = 0
        def fail_second(source, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("falha simulada")
            replace(source, target)
        with patch("translator_core.renpy_core.os.replace", side_effect=fail_second):
            result = importar("renpy", project, self.workspace, txt, criar_backup=True)
        self.assertFalse(result.success)
        self.assertIn("Arquivos já substituídos", result.message)
        self.assertIn("Backup:", result.message)
        self.assertEqual(list_translation_memories(), [])
        self.assertFalse(list(tl.glob(".tradutores_*.tmp")))

    def test_renpy_custom_translation_folder_export_and_import(self) -> None:
        project = self.root / "custom_language_game"
        tl = project / "game" / "tl" / "minha_traducao"
        tl.mkdir(parents=True)
        script = tl / "script.rpy"
        script.write_text('# e "Hello"\ne "Hello"\n', encoding="utf-8")
        missing = exportar("renpy", project, self.workspace)
        self.assertFalse(missing.success)
        self.assertIn("Generate Translations", missing.message)
        result = exportar("renpy", project, self.workspace, renpy_language="minha_traducao")
        self.assertTrue(result.success, result.message)
        txt = self.workspace / "renpy" / "all_translations.txt"
        txt.write_text(txt.read_text(encoding="utf-8-sig").replace("Hello", "Ola"), encoding="utf-8-sig")
        result = importar("renpy", project, self.workspace, txt, criar_backup=False, renpy_language="minha_traducao")
        self.assertTrue(result.success, result.message)
        self.assertIn('e "Ola"', script.read_text(encoding="utf-8-sig"))
        invalid = exportar("renpy", project, self.workspace, renpy_language="../outro")
        self.assertFalse(invalid.success)

    def test_renpy_translation_memory_manager_lists_backs_up_and_deletes_memory(self) -> None:
        project = self.root / "Managed Memory Game"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)
        script_path = tl_dir / "script.rpy"
        script_path.write_text('# e "Remember me"\ne "Remember me"\n', encoding="utf-8-sig")

        self.assertTrue(exportar("renpy", project, self.workspace).success)
        translated_path = self.workspace / "renpy" / "all_translations.txt"
        translated_path.write_text(
            translated_path.read_text(encoding="utf-8-sig").replace("Remember me", "Lembre de mim"),
            encoding="utf-8-sig",
        )
        self.assertTrue(importar("renpy", project, self.workspace, translated_path, criar_backup=False).success)

        memories = list_translation_memories()
        self.assertEqual(len(memories), 1)
        memory = memories[0]
        self.assertEqual(memory.game_key, "managed-memory-game")
        self.assertEqual(memory.entries_count, 1)
        self.assertTrue(memory.is_valid)
        self.assertGreater(memory.size_bytes, 0)
        self.assertTrue(memory.created_at)
        self.assertTrue(memory.updated_at)
        self.assertEqual(memory.path.parent, translation_memory_root())

        backup_path = self.root / "backups" / "managed-memory.json"
        self.assertEqual(backup_translation_memory(memory.path, backup_path), backup_path)
        self.assertTrue(backup_path.exists())
        with self.assertRaises(ValueError):
            delete_translation_memory(backup_path)

        delete_translation_memory(memory.path)
        self.assertEqual(list_translation_memories(), [])

    def test_renpy_translation_memory_exports_only_new_lines_and_imports_full_script(self) -> None:
        memory_root = self.root / "translation_memory"
        with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(memory_root)}):
            project_v04 = self.root / "Memory Game v0.4 pc"
            tl_v04 = project_v04 / "game" / "tl" / "portuguese"
            tl_v04.mkdir(parents=True)
            script_v04 = tl_v04 / "script.rpy"
            script_v04.write_text(
                '# e "Hello [player]"\n'
                'e "Hello [player]"\n'
                '# e "Good night"\n'
                'e "Good night"\n',
                encoding="utf-8-sig",
            )

            export_result = exportar("renpy", project_v04, self.workspace)
            self.assertTrue(export_result.success, export_result.message)
            translated_path = self.workspace / "renpy" / "all_translations.txt"
            content = translated_path.read_text(encoding="utf-8-sig")
            translated_path.write_text(
                content.replace("Hello [PLACEHOLDER_0]", "Olá [PLACEHOLDER_0]").replace(
                    "Good night", "Boa noite"
                ),
                encoding="utf-8-sig",
            )
            import_result = importar("renpy", project_v04, self.workspace, translated_path, criar_backup=False)
            self.assertTrue(import_result.success, import_result.message)

            project_v05 = self.root / "Memory Game v0.5 pc"
            tl_v05 = project_v05 / "game" / "tl" / "portuguese"
            tl_v05.mkdir(parents=True)
            script_v05 = tl_v05 / "script.rpy"
            script_v05.write_text(
                '# e "Hello [player]"\n'
                'e "Hello [player]"\n'
                '# e "New middle line"\n'
                'e "New middle line"\n'
                '# e "Good night"\n'
                'e "Good night"\n',
                encoding="utf-8-sig",
            )

            export_result = exportar("renpy", project_v05, self.workspace)
            self.assertTrue(export_result.success, export_result.message)
            exported = translated_path.read_text(encoding="utf-8-sig")
            self.assertIn("New middle line", exported)
            self.assertNotIn("Hello [PLACEHOLDER_0]", exported)
            self.assertNotIn("Good night", exported)

            translated_path.write_text(
                exported.replace("New middle line", "Nova fala no meio"),
                encoding="utf-8-sig",
            )
            pre = pre_validar_importacao("renpy", project_v05, self.workspace, translated_path)
            self.assertTrue(pre.success, pre.message)

            import_result = importar("renpy", project_v05, self.workspace, translated_path, criar_backup=False)
            self.assertTrue(import_result.success, import_result.message)
            final_text = script_v05.read_text(encoding="utf-8-sig")
            self.assertIn('e "Olá [player]"', final_text)
            self.assertIn('e "Nova fala no meio"', final_text)
            self.assertIn('e "Boa noite"', final_text)

            memory_path = memory_root / "renpy" / "memory-game.json"
            memory = json.loads(memory_path.read_text(encoding="utf-8"))
            entry = next(entry for entry in memory["entries"].values() if entry["source"] == "Good night")
            self.assertEqual(entry["translation"], "Boa noite")
            self.assertIn("last_relpath", entry)
            self.assertGreaterEqual(entry["use_count"], 2)
            self.assertIn("created_at", entry)
            self.assertIn("updated_at", entry)

    def test_renpy_translation_memory_all_reused_allows_empty_translation_txt(self) -> None:
        memory_root = self.root / "translation_memory_all_reused"
        with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(memory_root)}):
            project = self.root / "All Reused Game"
            tl_dir = project / "game" / "tl" / "portuguese"
            tl_dir.mkdir(parents=True)
            script_path = tl_dir / "script.rpy"
            script_path.write_text('# e "Repeat me"\ne "Repeat me"\n', encoding="utf-8-sig")

            export_result = exportar("renpy", project, self.workspace)
            self.assertTrue(export_result.success, export_result.message)
            translated_path = self.workspace / "renpy" / "all_translations.txt"
            translated_path.write_text(
                translated_path.read_text(encoding="utf-8-sig").replace("Repeat me", "Repita comigo"),
                encoding="utf-8-sig",
            )
            import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
            self.assertTrue(import_result.success, import_result.message)

            script_path.write_text('# e "Repeat me"\ne "Repeat me"\n', encoding="utf-8-sig")
            export_result = exportar("renpy", project, self.workspace)
            self.assertTrue(export_result.success, export_result.message)
            exported = translated_path.read_text(encoding="utf-8-sig")
            self.assertIn("=== ARQUIVO_000 ===", exported)
            self.assertNotIn("Repeat me", exported)

            pre = pre_validar_importacao("renpy", project, self.workspace, translated_path)
            self.assertTrue(pre.success, pre.message)
            import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
            self.assertTrue(import_result.success, import_result.message)
            self.assertIn('e "Repita comigo"', script_path.read_text(encoding="utf-8-sig"))

    def test_renpy_export_can_disable_translation_memory(self) -> None:
        memory_root = self.root / "translation_memory_disabled"
        with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(memory_root)}):
            project = self.root / "Memory Disabled Game"
            tl_dir = project / "game" / "tl" / "portuguese"
            tl_dir.mkdir(parents=True)
            script_path = tl_dir / "script.rpy"
            script_path.write_text('# e "No cache"\ne "No cache"\n', encoding="utf-8-sig")

            export_result = exportar("renpy", project, self.workspace, use_translation_memory=False)
            self.assertTrue(export_result.success, export_result.message)
            exported = (self.workspace / "renpy" / "all_translations.txt").read_text(encoding="utf-8-sig")
            self.assertIn("No cache", exported)
            self.assertFalse((self.workspace / "renpy" / "renpy_export_plan.json").exists())

            translated_path = self.workspace / "renpy" / "all_translations.txt"
            translated_path.write_text(exported.replace("No cache", "Sem memoria"), encoding="utf-8-sig")
            import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
            self.assertTrue(import_result.success, import_result.message)
            self.assertIn('e "Sem memoria"', script_path.read_text(encoding="utf-8-sig"))

    def test_renpy_rejects_memory_plan_from_another_game(self) -> None:
        first_project = self.root / "First Game"
        first_tl_dir = first_project / "game" / "tl" / "portuguese"
        first_tl_dir.mkdir(parents=True)
        (first_tl_dir / "script.rpy").write_text('# e "First"\ne "First"\n', encoding="utf-8-sig")
        self.assertTrue(exportar("renpy", first_project, self.workspace).success)

        second_project = self.root / "Second Game"
        second_tl_dir = second_project / "game" / "tl" / "portuguese"
        second_tl_dir.mkdir(parents=True)
        (second_tl_dir / "script.rpy").write_text('# e "Second"\ne "Second"\n', encoding="utf-8-sig")

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        import_result = importar("renpy", second_project, self.workspace, translated_path, criar_backup=False)
        self.assertFalse(import_result.success)
        self.assertIn("não pertence ao projeto", import_result.message)

    def test_renpy_voice_comments_do_not_create_new_translation_entries(self) -> None:
        project = self.root / "renpy_voice_comments"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)
        script_path = tl_dir / "script.rpy"
        script_path.write_text(
            '# voice "audio/line.ogg"\n'
            '# e "Already translated"\n'
            'voice "audio/line.ogg"\n'
            'e "Already translated"\n',
            encoding="utf-8-sig",
        )

        first_export = exportar("renpy", project, self.workspace)
        self.assertTrue(first_export.success, first_export.message)
        translated_path = self.workspace / "renpy" / "all_translations.txt"
        translated_path.write_text(
            translated_path.read_text(encoding="utf-8-sig").replace("Already translated", "Ja traduzida"),
            encoding="utf-8-sig",
        )
        self.assertTrue(importar("renpy", project, self.workspace, translated_path, criar_backup=False).success)

        script_path.write_text(
            '# voice "audio/line.ogg"\n'
            '# e "Already translated"\n'
            'voice "audio/line.ogg"\n'
            'e "Already translated"\n',
            encoding="utf-8-sig",
        )
        second_export = exportar("renpy", project, self.workspace)
        self.assertTrue(second_export.success, second_export.message)
        self.assertIn("0 nova(s)", second_export.warnings[0])
        self.assertEqual(
            (self.workspace / "renpy" / "all_translations.txt").read_text(encoding="utf-8-sig"),
            "=== ARQUIVO_000 ===\n\n\n",
        )

    def test_renpy_preserves_technical_asset_paths_inside_translated_line(self) -> None:
        project = self.root / "renpy_assets_in_line"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)
        script_path = tl_dir / "script.rpy"
        script_path.write_text(
            '# "Look images/photos/photo.png now"\n'
            'e "Look images/photos/photo.png now"\n',
            encoding="utf-8-sig",
        )

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        content = translated_path.read_text(encoding="utf-8-sig")
        self.assertNotIn("images/photos/photo.png", content)
        translated_path.write_text(
            content.replace("Look [PLACEHOLDER_0] now", "Olhe [PLACEHOLDER_0] agora"),
            encoding="utf-8-sig",
        )

        import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        final_text = script_path.read_text(encoding="utf-8-sig")
        self.assertIn('"Olhe images/photos/photo.png agora"', final_text)
        self.assertNotIn("imagens/fotos/foto", final_text)

    def test_renpy_preserves_pure_technical_media_refs(self) -> None:
        project = self.root / "renpy_media_refs"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)
        script_path = tl_dir / "script.rpy"
        script_path.write_text(
            '# "Play intro.mp4 and sprite.gif"\n'
            'e "Play intro.mp4 and sprite.gif"\n',
            encoding="utf-8-sig",
        )

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        content = translated_path.read_text(encoding="utf-8-sig")
        self.assertNotIn("intro.mp4", content)
        self.assertNotIn("sprite.gif", content)
        translated_path.write_text(
            content.replace(
                "Play [PLACEHOLDER_0] and [PLACEHOLDER_1]",
                "Reproduza [PLACEHOLDER_0] e [PLACEHOLDER_1]",
            ),
            encoding="utf-8-sig",
        )

        import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        final_text = script_path.read_text(encoding="utf-8-sig")
        self.assertIn('"Reproduza intro.mp4 e sprite.gif"', final_text)

    def test_renpy_restores_nested_image_tag_placeholders(self) -> None:
        project = self.root / "renpy_image_tag"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)
        script_path = tl_dir / "script.rpy"
        script_path.write_text(
            '# oc_nvl "{image=gymlateralsmall.webp}"\n'
            'oc_nvl "{image=gymlateralsmall.webp}"\n',
            encoding="utf-8-sig",
        )

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        content = translated_path.read_text(encoding="utf-8-sig")
        self.assertIn("[PLACEHOLDER_", content)
        translated_path.write_text(content, encoding="utf-8-sig")

        import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        final_text = script_path.read_text(encoding="utf-8-sig")
        self.assertIn('oc_nvl "{image=gymlateralsmall.webp}"', final_text)
        self.assertNotIn("[PLACEHOLDER_", final_text)

    def test_renpy_import_escapes_inner_double_quotes(self) -> None:
        project = self.root / "renpy_inner_quotes"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)
        script_path = tl_dir / "script.rpy"
        script_path.write_text(
            '# mcm "Why people can\'t live without this \\"fucking\\" part though..."\n'
            'mcm "Why people can\'t live without this \\"fucking\\" part though..."\n',
            encoding="utf-8-sig",
        )

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        content = translated_path.read_text(encoding="utf-8-sig")
        translated_path.write_text(
            content.replace(
                'Why people can\'t live without this \\"fucking\\" part though...',
                'Mas por que as pessoas não conseguem viver sem essa parte do "maldito" mesmo...',
            ),
            encoding="utf-8-sig",
        )

        import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        final_text = script_path.read_text(encoding="utf-8-sig")
        self.assertIn('mcm "Mas por que as pessoas não conseguem viver sem essa parte do \\"maldito\\" mesmo..."', final_text)

    def test_renpy_import_fixes_even_backslashes_before_quotes(self) -> None:
        project = self.root / "renpy_even_slashes_quotes"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)
        script_path = tl_dir / "script.rpy"
        script_path.write_text(
            '# mcm "Original line"\n'
            'mcm "Original line"\n',
            encoding="utf-8-sig",
        )

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        content = translated_path.read_text(encoding="utf-8-sig")
        translated_path.write_text(
            content.replace("Original line", 'Texto com \\\\"aspas suspeitas\\\\" aqui'),
            encoding="utf-8-sig",
        )

        import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        final_text = script_path.read_text(encoding="utf-8-sig")
        self.assertIn('mcm "Texto com \\\\\\"aspas suspeitas\\\\\\" aqui"', final_text)

    def test_rpgm_export_and_import(self) -> None:
        project = self.root / "rpgm_data"
        project.mkdir(parents=True)

        actors_path = project / "Actors.json"
        actors_path.write_text(
            json.dumps([None, {"name": "Hero", "description": "Welcome \\N[1]"}], ensure_ascii=False),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        self.assertTrue(translated_path.exists())
        content = translated_path.read_text(encoding="utf-8")
        content = content.replace("Hero", "Heroi")
        content = content.replace("Welcome [PLACEHOLDER_0]", "Bem-vindo [PLACEHOLDER_0]")
        translated_path.write_text(content, encoding="utf-8")

        pre = pre_validar_importacao("rpgm", project, self.workspace, translated_path)
        self.assertTrue(pre.success, pre.message)

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(actors_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed[1]["name"], "Heroi")
        self.assertEqual(parsed[1]["description"], "Bem-vindo \\N[1]")

    def test_rpgm_preserves_wait_escape_codes(self) -> None:
        project = self.root / "rpgm_wait_codes"
        project.mkdir(parents=True)

        map_path = project / "Map001.json"
        map_path.write_text(
            json.dumps(
                {
                    "events": [
                        None,
                        {
                            "pages": [
                                {
                                    "list": [
                                        {
                                            "code": 401,
                                            "parameters": ["Sim\\_ eu também gosto..."],
                                        }
                                    ]
                                }
                            ]
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        content = translated_path.read_text(encoding="utf-8")
        self.assertIn("Sim[PLACEHOLDER_0] eu também gosto...", content)
        translated_path.write_text(
            content.replace(
                "Sim[PLACEHOLDER_0] eu também gosto...",
                "Sim[PLACEHOLDER_0] eu também curto...",
            ),
            encoding="utf-8",
        )

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(map_path.read_text(encoding="utf-8"))
        final_line = parsed["events"][1]["pages"][0]["list"][0]["parameters"][0]
        self.assertEqual(final_line, "Sim\\_ eu também curto...")

    def test_rpgm_accepts_project_root_with_www_data(self) -> None:
        project = self.root / "rpgm_root_www"
        data_dir = project / "www" / "data"
        data_dir.mkdir(parents=True)

        actors_path = data_dir / "Actors.json"
        actors_path.write_text(
            json.dumps([None, {"name": "Mage", "description": "Arcane"}], ensure_ascii=False),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)
        self.assertIn("www/data", export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        translated_path.write_text(
            translated_path.read_text(encoding="utf-8").replace("Arcane", "Arcano"),
            encoding="utf-8",
        )

        pre = pre_validar_importacao("rpgm", project, self.workspace, translated_path)
        self.assertTrue(pre.success, pre.message)

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)
        self.assertIn("www/data", import_result.message)

        parsed = json.loads(actors_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed[1]["description"], "Arcano")

    def test_rpgm_accepts_project_root_with_data(self) -> None:
        project = self.root / "rpgm_root_data"
        data_dir = project / "data"
        data_dir.mkdir(parents=True)

        actors_path = data_dir / "Actors.json"
        actors_path.write_text(
            json.dumps([None, {"name": "Knight", "description": "Shield"}], ensure_ascii=False),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)
        self.assertIn("data", export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        translated_path.write_text(
            translated_path.read_text(encoding="utf-8").replace("Shield", "Escudo"),
            encoding="utf-8",
        )

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(actors_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed[1]["description"], "Escudo")

    def test_rpgm_processes_subfolders_and_stores_relative_paths(self) -> None:
        project = self.root / "rpgm_subfolders"
        data_dir = project / "www" / "data" / "PKD_PhoneMenu"
        data_dir.mkdir(parents=True)

        config_path = data_dir / "config.json"
        config_path.write_text(
            json.dumps([{"name": "Phone", "description": "Call mom"}], ensure_ascii=False),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        map_path = self.workspace / "rpgm" / "rpgm_mapa_arquivos.json"
        mapped = json.loads(map_path.read_text(encoding="utf-8"))
        self.assertIn("PKD_PhoneMenu/config.json", set(mapped.values()))

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        translated_path.write_text(
            translated_path.read_text(encoding="utf-8").replace("Call mom", "Ligar para a mae"),
            encoding="utf-8",
        )

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed[0]["description"], "Ligar para a mae")

    def test_rpgm_duplicate_filenames_in_subfolders_do_not_collide(self) -> None:
        project = self.root / "rpgm_duplicate_names"
        folder_a = project / "www" / "data" / "FolderA"
        folder_b = project / "www" / "data" / "FolderB"
        folder_a.mkdir(parents=True)
        folder_b.mkdir(parents=True)

        config_a = folder_a / "config.json"
        config_b = folder_b / "config.json"
        config_a.write_text(
            json.dumps([{"name": "Alpha", "description": "Call A"}], ensure_ascii=False),
            encoding="utf-8",
        )
        config_b.write_text(
            json.dumps([{"name": "Beta", "description": "Call B"}], ensure_ascii=False),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        map_path = self.workspace / "rpgm" / "rpgm_mapa_arquivos.json"
        mapped = json.loads(map_path.read_text(encoding="utf-8"))
        self.assertEqual(
            set(mapped.values()),
            {"FolderA/config.json", "FolderB/config.json"},
        )

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        content = translated_path.read_text(encoding="utf-8")
        content = content.replace("Call A", "Chamar A")
        content = content.replace("Call B", "Chamar B")
        translated_path.write_text(content, encoding="utf-8")

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed_a = json.loads(config_a.read_text(encoding="utf-8"))
        parsed_b = json.loads(config_b.read_text(encoding="utf-8"))
        self.assertEqual(parsed_a[0]["description"], "Chamar A")
        self.assertEqual(parsed_b[0]["description"], "Chamar B")

    def test_rpgm_import_accepts_simple_filename_map_in_resolved_data_dir(self) -> None:
        project = self.root / "rpgm_legacy_map"
        data_dir = project / "data"
        data_dir.mkdir(parents=True)

        actors_path = data_dir / "Actors.json"
        actors_path.write_text(
            json.dumps([None, {"name": "Rogue"}], ensure_ascii=False),
            encoding="utf-8",
        )

        workspace_rpgm = self.workspace / "rpgm"
        workspace_rpgm.mkdir(parents=True)
        (workspace_rpgm / "rpgm_translations.txt").write_text(
            "=== ARQUIVO_000 ===\nLadino\n\n",
            encoding="utf-8",
        )
        (workspace_rpgm / "rpgm_placeholders.txt").write_text(
            "=== ARQUIVO_000 ===\n\n\n",
            encoding="utf-8",
        )
        (workspace_rpgm / "rpgm_mapa_arquivos.json").write_text(
            json.dumps({"ARQUIVO_000": "Actors.json"}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        pre = pre_validar_importacao("rpgm", project, self.workspace, workspace_rpgm / "rpgm_translations.txt")
        self.assertTrue(pre.success, pre.message)

        import_result = importar(
            "rpgm",
            project,
            self.workspace,
            workspace_rpgm / "rpgm_translations.txt",
            criar_backup=False,
        )
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(actors_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed[1]["name"], "Ladino")

    def test_rpgm_import_accepts_simple_filename_map_when_file_is_in_subfolder(self) -> None:
        project = self.root / "rpgm_legacy_subfolder"
        data_subdir = project / "www" / "data" / "PKD_PhoneMenu"
        data_subdir.mkdir(parents=True)

        config_path = data_subdir / "config.json"
        config_path.write_text(
            json.dumps([{"name": "Phone"}], ensure_ascii=False),
            encoding="utf-8",
        )

        workspace_rpgm = self.workspace / "rpgm"
        workspace_rpgm.mkdir(parents=True)
        (workspace_rpgm / "rpgm_translations.txt").write_text(
            "=== ARQUIVO_000 ===\nTelefone\n\n",
            encoding="utf-8",
        )
        (workspace_rpgm / "rpgm_placeholders.txt").write_text(
            "=== ARQUIVO_000 ===\n\n\n",
            encoding="utf-8",
        )
        (workspace_rpgm / "rpgm_mapa_arquivos.json").write_text(
            json.dumps({"ARQUIVO_000": "config.json"}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        import_result = importar(
            "rpgm",
            project,
            self.workspace,
            workspace_rpgm / "rpgm_translations.txt",
            criar_backup=False,
        )
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed[0]["name"], "Telefone")

    def test_rpgm_backup_includes_subfolder_files(self) -> None:
        project = self.root / "rpgm_backup_subfolder"
        config_path = project / "www" / "data" / "PKD_PhoneMenu" / "config.json"
        config_path.parent.mkdir(parents=True)
        config_path.write_text(
            json.dumps([{"description": "Call mom"}], ensure_ascii=False),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        translated_path.write_text(
            translated_path.read_text(encoding="utf-8").replace("Call mom", "Ligar para a mae"),
            encoding="utf-8",
        )

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=True)
        self.assertTrue(import_result.success, import_result.message)
        self.assertIn("Backup criado em:", import_result.message)

        backup_root = self.workspace / "rpgm" / "backups"
        backups = sorted(backup_root.glob("rpgm_*"))
        self.assertTrue(backups)
        latest_backup = backups[-1]
        self.assertTrue((latest_backup / "www" / "data" / "PKD_PhoneMenu" / "config.json").exists())

    def test_rpgm_wraps_long_dialogue_text_on_import(self) -> None:
        project = self.root / "rpgm_wrap_dialogue"
        project.mkdir(parents=True)

        map_path = project / "Map001.json"
        map_path.write_text(
            json.dumps(
                {
                    "events": [
                        None,
                        {
                            "pages": [
                                {
                                    "list": [
                                        {
                                            "code": 401,
                                            "parameters": [
                                                "This is a small line to be replaced"
                                            ],
                                        }
                                    ]
                                }
                            ]
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        long_text = (
            "Harry Alistair, esta sera uma frase de traducao bem maior que a original para "
            "forcar quebra automatica no importador do RPGM."
        )
        translated_path.write_text(
            translated_path.read_text(encoding="utf-8").replace(
                "This is a small line to be replaced",
                long_text,
            ),
            encoding="utf-8",
        )

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(map_path.read_text(encoding="utf-8"))
        final_line = parsed["events"][1]["pages"][0]["list"][0]["parameters"][0]
        self.assertIn("\n", final_line)
        self.assertIn("Harry Alistair", final_line)

    def test_rpgm_does_not_over_wrap_medium_dialogue_text(self) -> None:
        project = self.root / "rpgm_no_over_wrap"
        project.mkdir(parents=True)

        map_path = project / "Map001.json"
        map_path.write_text(
            json.dumps(
                {
                    "events": [
                        None,
                        {
                            "pages": [
                                {
                                    "list": [
                                        {
                                            "code": 401,
                                            "parameters": ["Small placeholder line"],
                                        }
                                    ]
                                }
                            ]
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        export_result = exportar("rpgm", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "rpgm" / "rpgm_translations.txt"
        medium_text = "Voce ja nos disse isso antes. Leah e eu ja perdemos a conta de quantas vezes."
        translated_path.write_text(
            translated_path.read_text(encoding="utf-8").replace("Small placeholder line", medium_text),
            encoding="utf-8",
        )

        import_result = importar("rpgm", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        parsed = json.loads(map_path.read_text(encoding="utf-8"))
        final_line = parsed["events"][1]["pages"][0]["list"][0]["parameters"][0]
        self.assertNotIn("\n", final_line)
        self.assertEqual(final_line, medium_text)

    def test_pre_validation_warns_on_count_mismatch(self) -> None:
        project = self.root / "renpy_game_warning"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)
        script_path = tl_dir / "script.rpy"
        script_path.write_text(
            '# "Hello [player]"\n'
            'e "Hello [player]"\n',
            encoding="utf-8-sig",
        )

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        placeholders_path = self.workspace / "renpy" / "all_placeholders.txt"
        placeholders_path.write_text("=== ARQUIVO_000 ===\n", encoding="utf-8-sig")

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        pre = pre_validar_importacao("renpy", project, self.workspace, translated_path)
        self.assertTrue(pre.success, pre.message)
        self.assertGreater(len(pre.warnings), 0)


if __name__ == "__main__":
    unittest.main()
