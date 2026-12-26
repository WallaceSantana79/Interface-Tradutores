from __future__ import annotations

import shutil
import unittest
import uuid
import os
import json
from pathlib import Path
from unittest.mock import patch

from translator_core.orchestrator import exportar, importar
from translator_core import renpy_core as core, renpy_editor as editor


class RenpyScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        base = Path.cwd() / ".tmp_tests"
        base.mkdir(parents=True, exist_ok=True)
        self.root = base / f"renpy_scope_{uuid.uuid4().hex}"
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

    def test_root_project_does_not_touch_renpy_common(self) -> None:
        project = self.root / "game_root"
        game_dir = project / "game"
        tl_dir = game_dir / "tl" / "portuguese"
        common_dir = project / "renpy" / "common"
        tl_dir.mkdir(parents=True)
        common_dir.mkdir(parents=True)

        script_path = tl_dir / "script.rpy"
        script_path.write_text('# "Hello [player]"\ne "Hello [player]"\n', encoding="utf-8-sig")

        game_script_path = game_dir / "script.rpy"
        game_script_original = '# "GAME ROOT"\ne "GAME ROOT"\n'
        game_script_path.write_text(game_script_original, encoding="utf-8-sig")

        common_path = common_dir / "00library.rpy"
        common_original = '# Copyright (the "Software")\nlabel x:\n    return\n'
        common_path.write_text(common_original, encoding="utf-8-sig")

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        content = translated_path.read_text(encoding="utf-8-sig")
        translated_path.write_text(
            content.replace("Hello [PLACEHOLDER_0]", "Oi [PLACEHOLDER_0]"),
            encoding="utf-8-sig",
        )

        import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        final_script = script_path.read_text(encoding="utf-8-sig")
        self.assertIn('"Oi [player]"', final_script)
        self.assertEqual(game_script_path.read_text(encoding="utf-8-sig"), game_script_original)
        self.assertEqual(common_path.read_text(encoding="utf-8-sig"), common_original)

    def test_duplicate_filenames_are_mapped_by_relative_path(self) -> None:
        project = self.root / "game_dupes"
        (project / "game" / "tl" / "portuguese" / "route_a").mkdir(parents=True)
        (project / "game" / "tl" / "portuguese" / "route_b").mkdir(parents=True)

        file_a = project / "game" / "tl" / "portuguese" / "route_a" / "script.rpy"
        file_b = project / "game" / "tl" / "portuguese" / "route_b" / "script.rpy"
        file_a.write_text('# "Hello A"\na "Hello A"\n', encoding="utf-8-sig")
        file_b.write_text('# "Hello B"\nb "Hello B"\n', encoding="utf-8-sig")

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        content = translated_path.read_text(encoding="utf-8-sig")
        content = content.replace("Hello A", "Oi A")
        content = content.replace("Hello B", "Oi B")
        translated_path.write_text(content, encoding="utf-8-sig")

        import_result = importar("renpy", project, self.workspace, translated_path, criar_backup=False)
        self.assertTrue(import_result.success, import_result.message)

        self.assertIn('"Oi A"', file_a.read_text(encoding="utf-8-sig"))
        self.assertIn('"Oi B"', file_b.read_text(encoding="utf-8-sig"))

    def test_export_includes_common_options_and_screens_rpy(self) -> None:
        project = self.root / "game_special_files"
        tl_dir = project / "game" / "tl" / "portuguese"
        tl_dir.mkdir(parents=True)

        for file_name, marker in [
            ("common.rpy", "COMMON OK"),
            ("options.rpy", "OPTIONS OK"),
            ("screens.rpy", "SCREENS OK"),
        ]:
            (tl_dir / file_name).write_text(f'# "{marker}"\ne "{marker}"\n', encoding="utf-8-sig")

        export_result = exportar("renpy", project, self.workspace)
        self.assertTrue(export_result.success, export_result.message)

        translated_path = self.workspace / "renpy" / "all_translations.txt"
        content = translated_path.read_text(encoding="utf-8-sig")
        self.assertIn("COMMON OK", content)
        self.assertIn("OPTIONS OK", content)
        self.assertIn("SCREENS OK", content)

    def test_game_title_is_restored_without_using_memory_or_hiding_dialogue(self) -> None:
        project = self.root / "demo"
        game = project / "game"
        folder = game / "tl/portuguese"
        folder.mkdir(parents=True)
        title = r'The \"Last\" Game [edition]'
        (game / "options.rpy").write_text(f'define config.name = _("{title}")\n', encoding="utf-8")
        options = folder / "options.rpy"
        options.write_text(f'translate portuguese strings:\n    old "{title}"\n    new "Old translation"\n'
                           '    old "Created by"\n    new ""\n', encoding="utf-8")
        (folder / "script.rpy").write_text(f'translate portuguese intro:\n    # e "{title}"\n    e ""\n', encoding="utf-8")
        for reuse in (True, False):
            with self.subTest(reuse=reuse):
                result = core.exportar_renpy(project, self.workspace, use_translation_memory=reuse)
                self.assertTrue(result.success, result.message)
                self.assertEqual(result.report["protected_titles"], 1)
                txt = self.workspace / core.TRANSLATIONS_FILENAME
                sources = core.carregar_traducoes_global(txt)
                self.assertEqual(sources["ARQUIVO_000"], ["Created by"])
                self.assertEqual(sources["ARQUIVO_001"], [r'The \"Last\" Game [PLACEHOLDER_0]'])
                doc = editor.load_txt(project, "portuguese", self.workspace, txt)
                self.assertEqual(doc.rows[0].translation, title)
                self.assertIsNone(doc.rows[0].target)
                self.assertEqual(editor.row_issues(doc.rows[0], 0, title), [])
                self.assertIsNotNone(doc.rows[1].target)
                txt.write_text(txt.read_text(encoding="utf-8-sig").replace("Created by", "Criado por"), encoding="utf-8")
                applied = core.importar_renpy(project, self.workspace, txt)
                self.assertTrue(applied.success, applied.message)
                self.assertIn(f'new "{title}"', options.read_text(encoding="utf-8-sig"))
                self.assertIn('new "Criado por"', options.read_text(encoding="utf-8-sig"))
                self.assertIsNone(editor.load_game(project, "portuguese").rows[0].target)
                memory = core._memory_path_for_project(project)
                if reuse:
                    self.assertEqual(len(json.loads(memory.read_bytes())["entries"]), 2)
                    memory.unlink()
                else:
                    self.assertFalse(memory.exists())

    def test_title_from_existing_export_is_not_applied_as_a_translation(self) -> None:
        project = self.root / "test-folder"
        game = project / "game"
        folder = game / "tl/portuguese"
        folder.mkdir(parents=True)
        options = folder / "options.rpy"
        options.write_text('translate portuguese strings:\n    old "First Light"\n    new "Wrong"\n', encoding="utf-8")
        self.assertTrue(core.exportar_renpy(project, self.workspace).success)
        txt = self.workspace / core.TRANSLATIONS_FILENAME
        txt.write_text(txt.read_text(encoding="utf-8-sig").replace("First Light", "Primeira Luz"), encoding="utf-8")
        (game / "options.rpy").write_text('define config.name = _("First Light")\n', encoding="utf-8")
        result = core.importar_renpy(project, self.workspace, txt)
        self.assertTrue(result.success, result.message)
        self.assertIn('new "First Light"', options.read_text(encoding="utf-8-sig"))
        self.assertFalse(json.loads(core._memory_path_for_project(project).read_bytes())["entries"])
        result = exportar("renpy", project, self.root / "fresh", use_translation_memory=False)
        self.assertTrue(result.success, result.message)
        txt = Path(result.generated_files[0])
        self.assertEqual(core.carregar_traducoes_global(txt), {"ARQUIVO_000": []})
        result = importar("renpy", project, self.root / "fresh", txt, criar_backup=False)
        self.assertTrue(result.success, result.message)


if __name__ == "__main__":
    unittest.main()
