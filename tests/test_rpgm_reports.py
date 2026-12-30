import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translator_core.orchestrator import exportar, importar
from translator_core import rpgm_backups, rpgm_memory
from translator_core.rpgm_core import EXPORT_REPORT_FILENAME, IMPORT_REPORT_FILENAME, detectar_versao_rpgm, detectar_runtime_rpgm, resolve_rpgm_data_dir


class RpgmReportsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "workspace"
        self.reports = self.ws / "rpgm"
        self.txt = self.reports / "rpgm_translations.txt"
        env = patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(self.root / "memory")})
        env.start()
        self.addCleanup(env.stop)

    def game(self, folder="Demo-v0.1"):
        game = self.root / folder
        data = game / "data"
        data.mkdir(parents=True)
        (data / "System.json").write_bytes(b'{"gameTitle":"Demo","terms":{"commands":["Save"]}}')
        (data / "Items.json").write_bytes(b'[null,{"name":"Potion","description":"Restores HP"}]')
        return game

    def test_export_coverage_categorizes_files_and_plugins_even_without_memory(self):
        game = self.game()
        (game / "data/Custom.json").write_bytes(b'{"description":"Outside coverage"}')
        (game / "data/Actors.json").write_bytes(b'bad json')
        (game / "data/Map001.json").write_bytes(b'{"events":[]}')
        (game / "data/Tilesets.json").write_bytes(b'[]')
        (game / "js").mkdir()
        (game / "js/plugins.js").write_bytes(
            b'var $plugins = [{"name":"PrivatePlugin","status":true,"parameters":{"label":"Text"}},'
            b'{"name":"DSI-ActionableToolingSystem","status":true,"parameters":{"staminaLabel:str":"Stamina"}}];')
        result = exportar("rpgm", game, self.ws, rpgm_safe_only=True)
        self.assertTrue(result.success, result.message)
        report = json.loads((self.reports / EXPORT_REPORT_FILENAME).read_bytes())
        self.assertEqual(report, result.report)
        statuses = {entry["path"]: entry["status"] for entry in report["files"]}
        self.assertIn("fora", statuses["Custom.json"])
        self.assertIn("JSON", statuses["Actors.json"])
        self.assertIn("Nenhum", statuses["Map001.json"])
        self.assertIn("técnico", statuses["Tilesets.json"])
        self.assertEqual(report["plugins"]["eligible_not_selected"], ["DSI-ActionableToolingSystem"])
        self.assertEqual(report["plugins"]["skipped"], ["PrivatePlugin"])
        self.assertEqual((report["total"], report["new"], report["reused"]), (3, 3, 0))

    def test_import_counts_checked_changed_reused_and_preserves_extra_data(self):
        first = self.game()
        self.assertTrue(exportar("rpgm", first, self.ws, rpgm_safe_only=True, rpgm_use_translation_memory=True).success)
        self.txt.write_bytes(self.txt.read_bytes().replace(b"Potion", b"Pocao").replace(b"Save", b"Salvar"))
        result = importar("rpgm", first, self.ws, self.txt, criar_backup=True)
        self.assertTrue(result.success, result.message)
        self.assertEqual((result.report["applied"], result.report["changed"], result.report["reused"]), (3, 2, 0))
        second = self.game("Demo-v0.2")
        result = exportar("rpgm", second, self.ws, rpgm_safe_only=True, rpgm_use_translation_memory=True)
        self.assertTrue(result.success, result.message)
        self.assertEqual(result.report["reused"], 2)
        result = importar("rpgm", second, self.ws, self.txt, criar_backup=False)
        self.assertTrue(result.success, result.message)
        report = json.loads((self.reports / IMPORT_REPORT_FILENAME).read_bytes())
        counts = {entry["path"]: (entry["applied"], entry["changed"], entry["reused"]) for entry in report["files"]}
        self.assertEqual(counts, {"Items.json": (2, 1, 1), "System.json": (1, 1, 1)})

    def test_portable_web_layout_supports_export_backup_and_memory(self):
        game = self.game()
        runtime = game / "Files"
        (runtime / "js").mkdir(parents=True)
        (game / "data").rename(runtime / "data")
        (runtime / "index.html").touch()
        (runtime / "js/plugins.js").write_text("var $plugins = [];", encoding="utf-8")
        (runtime / "js/rmmz_core.js").write_text('Utils.RPGMAKER_VERSION = "1.10.0";', encoding="utf-8")
        data = runtime / "data"
        self.assertEqual(detectar_versao_rpgm(game), "MZ 1.10.0")
        self.assertEqual(detectar_runtime_rpgm(game), "mz")
        self.assertEqual(resolve_rpgm_data_dir(game), data)
        self.assertEqual(rpgm_memory.memory_path(game, data), rpgm_memory.memory_path(runtime, data))
        exported = exportar("rpgm", game, self.ws, rpgm_safe_only=True, rpgm_use_translation_memory=True)
        self.assertTrue(exported.success, exported.message)
        self.assertIn("Files/data", exported.message)
        self.txt.write_bytes(self.txt.read_bytes().replace(b"Potion", b"Pocao"))
        applied = importar("rpgm", game, self.ws, self.txt, criar_backup=True)
        self.assertTrue(applied.success, applied.message)
        self.assertIn(b"Pocao", (data / "Items.json").read_bytes())
        self.assertTrue(rpgm_memory.has_memory(game))
        backup, = rpgm_backups.list_backups(self.reports, game)
        self.assertIn("Files/data/Items.json", backup.files)
        rpgm_backups.restore_backup(self.reports, game, backup.path, ["Files/data/Items.json"])
        self.assertIn(b"Potion", (data / "Items.json").read_bytes())

    def test_arbitrary_nested_system_json_is_not_an_rpgm_project(self):
        runtime = self.root / "Other" / "Files"
        (runtime / "data").mkdir(parents=True)
        (runtime / "data/System.json").write_bytes(b"{}")
        self.assertIsNone(detectar_versao_rpgm(runtime.parent))
        self.assertIsNone(resolve_rpgm_data_dir(runtime.parent))

    def test_import_reports_write_failure_after_first_file(self):
        game = self.game()
        self.assertTrue(exportar("rpgm", game, self.ws, rpgm_safe_only=True).success)
        self.txt.write_bytes(self.txt.read_bytes().replace(b"Potion", b"Pocao").replace(b"Save", b"Salvar"))
        real = os.replace

        def fail_system(src, dst):
            if dst == game / "data/System.json":
                raise OSError("simulated write failure")
            real(src, dst)

        with patch("translator_core.rpgm_core.os.replace", side_effect=fail_system):
            result = importar("rpgm", game, self.ws, self.txt, criar_backup=True)
        self.assertFalse(result.success)
        self.assertEqual(result.report["changed"], 1)
        self.assertEqual(result.report["files"][1]["status"], "Falha ao gravar")
        self.assertTrue(Path(result.report["backup"]).is_dir())

    def test_safe_import_checks_all_blocks_before_writing(self):
        game = self.game()
        original = (game / "data/Items.json").read_bytes()
        self.assertTrue(exportar("rpgm", game, self.ws, rpgm_safe_only=True).success)
        self.txt.write_bytes(self.txt.read_bytes().split(b"=== ARQUIVO_001 ===")[0].replace(b"Potion", b"Pocao"))
        result = importar("rpgm", game, self.ws, self.txt, criar_backup=True)
        self.assertFalse(result.success)
        self.assertIn("Faltam blocos", result.message)
        self.assertEqual((game / "data/Items.json").read_bytes(), original)

    def test_detect_and_reject_legacy_projects_even_with_unrelated_json(self):
        for version, relative in (("XP", "Game.rxproj"), ("VX", "Data/Scripts.rvdata"), ("VX Ace", "Game.rgss3a")):
            with self.subTest(version=version):
                project = self.root / version
                marker = project / relative
                marker.parent.mkdir(parents=True)
                marker.touch()
                (project / "config.json").write_bytes(b'{"name":"Not a MV game"}')
                self.assertEqual(detectar_versao_rpgm(project), version)
                result = exportar("rpgm", project, self.ws, rpgm_safe_only=True)
                self.assertFalse(result.success)
                self.assertIn(version, result.message)
                result = importar("rpgm", project, self.ws, self.txt, criar_backup=True)
                self.assertIn("sem pacote", result.message)
        fake = self.root / "Fake"
        fake.mkdir()
        (fake / "Game.ini").write_bytes(b"[Game]\nTitle=Other")
        self.assertIsNone(detectar_versao_rpgm(fake))
