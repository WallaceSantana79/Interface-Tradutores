from __future__ import annotations

import os
import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from translator_core.orchestrator import exportar, importar
from translator_core.renpy_review import list_backups, list_history, restore_backup, review_translations


class RenpyReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests")
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(self.root / "memory")})
        self.env.start()
        self.project = self.root / "Review Game v0.4 pc"
        self.script = self.project / "game" / "tl" / "portuguese" / "script.rpy"
        self.script.parent.mkdir(parents=True)
        self.source = 'This is a sufficiently long sentence.'
        self.original = f'# e "{self.source}"\ne "{self.source}"\n'
        self.script.write_text(self.original, encoding="utf-8")
        self.workspace = self.root / "workspace"
        self.renpy_workspace = self.workspace / "renpy"
        self.txt = self.renpy_workspace / "all_translations.txt"

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def test_review_flags_repeated_original_and_history_records_operations(self) -> None:
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        content = self.txt.read_text(encoding="utf-8-sig")
        self.txt.write_text(content.replace(self.source, "Tradução longa aqui. " + self.source), encoding="utf-8-sig")
        findings = review_translations(self.renpy_workspace, self.txt, self.project)
        self.assertEqual(len(findings), 1)
        self.assertIn("possível original repetido no final", findings[0]["reasons"])
        result = importar("renpy", self.project, self.workspace, self.txt, criar_backup=True)
        self.assertTrue(result.success, result.message)
        self.assertEqual([entry["operation"] for entry in list_history(self.renpy_workspace, self.project)], ["importação", "exportação"])

    def test_backup_restore_creates_recovery_and_rejects_tampering(self) -> None:
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        self.txt.write_text(self.txt.read_text(encoding="utf-8-sig").replace(self.source, "Tradução"), encoding="utf-8-sig")
        result = importar("renpy", self.project, self.workspace, self.txt, criar_backup=True)
        self.assertTrue(result.success, result.message)
        backup = list_backups(self.renpy_workspace, self.project)[0]["path"]
        translated = self.script.read_text(encoding="utf-8-sig")
        snapshot = restore_backup(self.renpy_workspace, self.project, backup)
        self.assertEqual(self.script.read_text(encoding="utf-8-sig"), self.original)
        self.assertEqual((snapshot / self.script.relative_to(self.project)).read_text(encoding="utf-8-sig"), translated)
        (backup / self.script.relative_to(self.project)).write_text("adulterado", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "alterado"):
            restore_backup(self.renpy_workspace, self.project, backup)
        self.assertEqual(self.script.read_text(encoding="utf-8-sig"), self.original)
        other = self.root / "other"
        other.mkdir()
        self.assertEqual(list_backups(self.renpy_workspace, other), [])

    def test_review_works_without_memory_plan(self) -> None:
        self.assertTrue(exportar("renpy", self.project, self.workspace, use_translation_memory=False).success)
        findings = review_translations(self.renpy_workspace, self.txt, self.project)
        self.assertEqual(len(findings), 1)
        self.assertIn("texto igual ao original", findings[0]["reasons"])

    def test_backup_rejects_paths_outside_project(self) -> None:
        self.assertTrue(exportar("renpy", self.project, self.workspace).success)
        result = importar("renpy", self.project, self.workspace, self.txt, criar_backup=True)
        self.assertTrue(result.success, result.message)
        backup = list_backups(self.renpy_workspace, self.project)[0]["path"]
        manifest_path = backup / ".interface_backup.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["files"][0]["path"] = "../outside.rpy"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Caminho inválido"):
            restore_backup(self.renpy_workspace, self.project, backup)
