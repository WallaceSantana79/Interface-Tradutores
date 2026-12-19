from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translator_core.orchestrator import exportar, importar
from translator_core.rpgm_core import carregar_dados_globais, rpgm_export_uses_only_memory
from translator_core.rpgm_memory import memory_path


class RpgmMemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "workspace"
        self.ws = self.workspace / "rpgm"
        self.source = self.ws / "rpgm_translations.txt"
        env = patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(self.root / "memory")})
        env.start()
        self.addCleanup(env.stop)

    def game(self, folder, events, title="Sample farm"):
        path = self.root / folder
        data = path / "data"
        data.mkdir(parents=True)
        (data / "System.json").write_text(json.dumps({"gameTitle": title}), encoding="utf-8")
        (data / "Map001.json").write_text(json.dumps({"events": [None, *(
            {"pages": [{"list": [{"code": 401, "parameters": [line]} for line in event]}]} if event is not None else None
            for event in events
        )]}), encoding="utf-8")
        return path

    def export(self, path, *, memory=True, plugins=False):
        result = exportar("rpgm", path, self.workspace, rpgm_safe_only=True,
                          rpgm_use_translation_memory=memory, rpgm_plugin_labels=plugins)
        self.assertTrue(result.success, result.message)
        return result

    def lines(self):
        return [row for rows in carregar_dados_globais(self.source).values() for row in rows]

    def apply(self, path, lines):
        translated = self.ws / "pt.txt"
        header = self.source.read_text(encoding="utf-8").splitlines()[0]
        translated.write_text(header + "\n" + "\n".join(lines) + "\n", encoding="utf-8")
        return importar("rpgm", path, self.workspace, translated, criar_backup=True)

    def map_text(self, path):
        events = json.loads((path / "data/Map001.json").read_bytes())["events"]
        return [[cmd["parameters"][0] for cmd in event["pages"][0]["list"]] if event else None for event in events[1:]]

    def test_versions_new_old_and_empty_txt(self):
        old = self.game("Farm-v0.4-pc", [["Hi \\V[1].", "Removed", "I am tired.", "Old text"], ["I am tired."]])
        report = self.export(old).report
        self.assertEqual((report["total"], report["reused"], report["new"]), (5, 0, 5))
        self.assertEqual([entry["path"] for entry in report["files"] if entry["new"]], ["Map001.json"])
        result = self.apply(old, ["Oi [PLACEHOLDER_0].", "Saiu", "Estou cansada.", "Texto antigo", "Estou cansado."])
        self.assertTrue(result.success, result.message)
        store = memory_path(old, old / "data")
        self.assertTrue(store.is_file())

        newer = self.game("Farm-v0.5a-pc", [["Inserted", "I am tired.", "Hi \\V[1].", "Changed text", "Hi \\V[2]."],
                                            ["I am tired."], ["I am tired."]])
        self.assertEqual(self.export(newer).report["reused"], 3)
        self.assertEqual(self.lines(), ["Inserted", "Changed text", "Hi [PLACEHOLDER_0].", "I am tired."])
        result = self.apply(newer, ["Inserido", "Texto alterado", "Ola [PLACEHOLDER_0].", "Que cansaco."])
        self.assertTrue(result.success, result.message)
        self.assertEqual(self.map_text(newer), [["Inserido", "Estou cansada.", "Oi \\V[1].", "Texto alterado", "Ola \\V[2]."],
                                                ["Estou cansado."], ["Que cansaco."]])

        last = self.game("Farm-v0.6", [["I am tired.", "Hi \\V[1]."], ["I am tired."], ["I am tired."]])
        self.assertEqual(self.export(last).report["new"], 0)
        self.assertEqual(self.source.read_bytes(), b"")
        self.assertTrue(rpgm_export_uses_only_memory(self.ws))
        result = importar("rpgm", last, self.workspace, self.source, criar_backup=False)
        self.assertTrue(result.success, result.message)
        self.assertEqual(self.map_text(last), [["Estou cansada.", "Oi \\V[1]."], ["Estou cansado."], ["Que cansaco."]])

    def test_ambiguous_same_page_no_memory_and_other_game_isolated(self):
        first = self.game("Farm-v1.0", [["Same", "Same"]])
        self.export(first)
        self.assertTrue(self.apply(first, ["Uma", "Outra"]).success)
        newer = self.game("Farm-v1.1", [["Same", "Same"]])
        self.assertEqual(self.export(newer).report["reused"], 0)
        separate = self.game("Different-v1.1", [["Same"]])
        self.assertNotEqual(memory_path(first, first / "data"), memory_path(separate, separate / "data"))
        self.assertEqual(self.export(separate).report["reused"], 0)
        report = self.export(separate, memory=False).report
        self.assertEqual((report["reused"], report["new"]), (0, 1))

    def test_failed_import_preserves_file_and_does_not_learn(self):
        first = self.game("Farm-v1.0", [["Hello \\V[1]."]])
        self.export(first)
        result = self.apply(first, ["Ola."])
        self.assertFalse(result.success)
        self.assertEqual(self.map_text(first), [["Hello \\V[1]."]])
        self.assertFalse(memory_path(first, first / "data").exists())

    def test_deleted_memory_requires_reexport_even_if_plan_cached_translations(self):
        first = self.game("Farm-v1.0", [["Hello"]])
        self.export(first)
        self.assertTrue(self.apply(first, ["Ola"]).success)
        second = self.game("Farm-v1.1", [["Hello"]])
        self.assertEqual(self.export(second).report["new"], 0)
        memory_path(second, second / "data").unlink()
        result = importar("rpgm", second, self.workspace, self.source, criar_backup=False)
        self.assertFalse(result.success)
        self.assertIn("foi removida", result.message)
        self.assertEqual(self.map_text(second), [["Hello"]])

    def test_plugin_texts_and_system_terms_are_reusable(self):
        def setup(folder):
            path = self.game(folder, [["New dialogue"]])
            (path / "js").mkdir()
            plugin = path / "js/plugins.js"
            plugin.write_text("var $plugins = " + json.dumps([{
                "name": "DSI-ActionableToolingSystem", "status": True,
                "parameters": {"staminaLabel:str": "Stamina", "internal": "Keep"},
            }]) + ";", encoding="utf-8")
            system = path / "data/System.json"
            system.write_text(json.dumps({"gameTitle": "Sample farm", "terms": {"commands": ["Save"]}}), encoding="utf-8")
            return path

        first = setup("Farm-v2.0")
        self.export(first, plugins=True)
        translated = self.ws / "translated.txt"
        original = self.source.read_text(encoding="utf-8")
        translated.write_text(original.replace("Stamina", "Energia").replace("Save", "Salvar"), encoding="utf-8")
        result = importar("rpgm", first, self.workspace, translated, criar_backup=False)
        self.assertTrue(result.success, result.message)

        second = setup("Farm-v2.1")
        self.assertEqual(self.export(second, plugins=True).report["reused"], 2)
        self.assertEqual(self.lines(), ["New dialogue"])
        result = self.apply(second, ["Frase nova"])
        self.assertTrue(result.success, result.message)
        self.assertEqual(self.map_text(second), [["Frase nova"]])
        self.assertEqual(json.loads((second / "data/System.json").read_bytes())["terms"]["commands"], ["Salvar"])
        plugins = (second / "js/plugins.js").read_text(encoding="utf-8")
        self.assertIn('"staminaLabel:str": "Energia"', plugins)
        self.assertIn('"internal": "Keep"', plugins)
        self.assertEqual(len(list((self.ws / "backups").glob("*/js/plugins.js"))), 2)
