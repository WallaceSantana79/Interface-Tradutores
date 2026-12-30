import json
import tempfile
import unittest
from pathlib import Path

from translator_core import rpgm_editor
from translator_core.orchestrator import exportar, importar


HEADER = """/*:
 * @target MZ
 * @param ConfirmButtonText
 * @type string
 * @param GameTitle
 * @type string
 * @command Popup
 * @desc Display a message in a window.
 * @arg Text:json
 * @type note
 * @arg Lines
 * @type multiline_string[]
 * @arg Entries
 * @type struct<Card>[]
 * @arg MessageId
 * @type string
 * @arg Caption
 * @type file
 * @command SetVariable
 * @desc Displays some text.
 * @arg Text
 * @type string
 * @command Show
 * @arg Text
 * @type string
 */
/*~struct~Card:
 * @param Body
 * @type multiline_string
 * @param Image
 * @type file
 * @param Key
 * @type string
 */
"""


class RpgmPluginSchemaTests(unittest.TestCase):
    def make_game(self, root, runtime=""):
        project = root / "Unknown Game"
        base = project / runtime
        data = base / "data"
        data.mkdir(parents=True)
        (data / "System.json").write_text('{"gameTitle":"Original game"}', encoding="utf-8")
        plugin = base / "js/plugins/Nested/UnseenAddon.js"
        plugin.parent.mkdir(parents=True)
        plugin.write_text(HEADER + "throw new Error('Must not execute');", encoding="utf-8")
        params = {"ConfirmButtonText": "Confirm the action", "GameTitle": "Original game"}
        config = plugin.parents[2] / "plugins.js"
        config.write_text("var $plugins = " + json.dumps([
            {"name": "Nested/UnseenAddon", "status": True, "parameters": params},
        ]) + ";", encoding="utf-8")
        args = {"Text:json": json.dumps("First line.\nSecond line."),
                "Lines": json.dumps(["One", "Two"]),
                "Entries": json.dumps([json.dumps({"Body": "A card", "Image": "cover", "Key": "card-key"})]),
                "MessageId": "my-key", "Caption": "main-picture"}
        events = [
            {"code": 357, "parameters": ["Nested/UnseenAddon", "Popup", "Popup label", args]},
            {"code": 357, "parameters": ["Nested/UnseenAddon", "SetVariable", "Do not translate", {"Text": "Logic example"}]},
            {"code": 357, "parameters": ["MissingAddon", "Show", "", {"Text": "Missing schema"}]},
            {"code": 357, "parameters": ["../UnseenAddon", "Show", "", {"Text": "Outside schema"}]},
            {"code": 356, "parameters": ["Unknown Show Text"]},
        ]
        target = data / "CommonEvents.json"
        target.write_text(json.dumps([None, {"list": events}]), encoding="utf-8")
        return project, data, plugin, config, target, args, events

    def test_unseen_plugin_roundtrip_in_root_and_www(self):
        for runtime in ("", "www"):
            with self.subTest(runtime=runtime), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                project, data, plugin, config, target, args, events = self.make_game(root, runtime)
                workspace = root / "work"
                result = exportar("rpgm", project, workspace, rpgm_safe_only=True)
                self.assertTrue(result.success, result.message)
                self.assertEqual(result.report["schema_texts"], 4)
                self.assertEqual(result.report["unrecognized_plugin_commands"], 3)
                result = exportar("rpgm", project, workspace, rpgm_safe_only=True, rpgm_plugin_labels=True)
                self.assertEqual(result.report["schema_texts"], 5)
                txt = Path(result.generated_files[0])
                raw = txt.read_text(encoding="utf-8")
                for text in ("Logic example", "Original game", "my-key", "main-picture", "Missing schema", "Outside schema", "cover"):
                    self.assertNotIn(text, raw)
                for source, translated in (("First line.", "Primeira."), ("Second line.", "Segunda."),
                                           ("One", "Um"), ("Two", "Dois"), ("A card", "Uma carta"),
                                           ("Confirm the action", "Confirmar")):
                    raw = raw.replace(source, translated)
                txt.write_text(raw, encoding="utf-8")
                saved = rpgm_editor.load_txt(project, "", txt.parent, txt)
                self.assertEqual(len(saved.rows), 5)
                result = importar("rpgm", project, workspace, txt, criar_backup=False)
                self.assertTrue(result.success, result.message)
                current = json.loads(target.read_bytes())[1]["list"]
                self.assertEqual(current[1:], events[1:])
                translated = current[0]["parameters"][3]
                self.assertEqual(json.loads(translated["Text:json"]), "Primeira.\nSegunda.")
                self.assertEqual(json.loads(translated["Lines"]), ["Um", "Dois"])
                self.assertEqual(json.loads(json.loads(translated["Entries"])[0]), {"Body": "Uma carta", "Image": "cover", "Key": "card-key"})
                self.assertEqual(translated["MessageId"], args["MessageId"])
                self.assertEqual(translated["Caption"], args["Caption"])
                self.assertIn('"ConfirmButtonText": "Confirmar"', config.read_text(encoding="utf-8"))
                self.assertIn("Must not execute", plugin.read_text(encoding="utf-8"))
                game_doc = rpgm_editor.load_game(project, "", txt.parent)
                index = next(i for i, row in enumerate(game_doc.rows) if row.source == "A card")
                rpgm_editor.save_game_review(game_doc, {index: "Outra carta"}, txt.parent)
                self.assertIn("Outra carta", target.read_text(encoding="utf-8"))

    def test_changed_schema_stops_review_and_import_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project, _, plugin, _, target, _, _ = self.make_game(root)
            workspace = root / "work"
            result = exportar("rpgm", project, workspace, rpgm_safe_only=True)
            self.assertTrue(result.success, result.message)
            txt = Path(result.generated_files[0])
            plugin.write_text(HEADER.replace("@arg Lines", "@arg Pages"), encoding="utf-8")
            before = target.read_bytes()
            with self.assertRaisesRegex(ValueError, "esquema do plugin"):
                rpgm_editor.load_txt(project, "", txt.parent, txt)
            rejected = importar("rpgm", project, workspace, txt, criar_backup=True)
            self.assertFalse(rejected.success)
            self.assertIn("esquema do plugin", rejected.message)
            self.assertEqual(target.read_bytes(), before)
