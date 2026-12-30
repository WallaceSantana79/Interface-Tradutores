import io
import json
import tempfile
import unittest
from pathlib import Path

from translator_core import rpgm_backups, rpgm_core as core, rpgm_display, rpgm_editor
from translator_core.orchestrator import exportar, importar


class RpgmDisplayTests(unittest.TestCase):
    def test_menu_and_custom_events_roundtrip_without_changing_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project, workspace = root / "Game", root / "workspace"
            data = project / "data"
            data.mkdir(parents=True)
            mapping = {
                "js/plugins/ze/ui/ui-title-screen.js": (
                    'let buttons=[{key:"new",label:"NEW GAME"},{key:"Easy",label:"EASY",details:["Lighter combat","More supplies."]}];'
                    'AudioManager.playSe({name:"NEW GAME"});'
                ),
                rpgm_display.DOCUMENT_PLUGIN: 'this.text=i.text(e.Text);this.heading=n?"Patient File":o?s:l;',
            }
            for name, source in mapping.items():
                path = project / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8")
            (project / "js/plugins.js").write_text("var $plugins = [];", encoding="utf-8")
            original = "NIGHT LOG\n\nTake the kit."
            rows = [
                (357, ["ze/ui/ui-examine-file", "File", "File", {"Text": original, "Model": "note.glb", "EventId": "8"}]),
                (357, ["ze/ui/ui-examine-object", "Object", "Object",
                       {"Tooltips": "0,360,0,360:It's a flashlight.", "InteractionResult": "notebook"}]),
                (357, ["ze/ui/ui-tutorial", "Show", "Show", {"Text": "The lift is out of power.", "X": "320"}]),
                (357, ["unknown", "Show", "Show", {"Text": "Do not translate"}]),
                (355, ['ZETutorial.show(320,100,140,"It was boarded up.")']),
                (355, ['ZETutorial.show(320,100,140,"Leave this alone."); runAnything()']),
                (355, ['ZETutorial.show(320,100,140,"Multiline event.")']),
                (655, ['runAnything()']),
            ]
            def commands(payload):
                return payload["events"][1]["pages"][0]["list"]

            payload = {"events": [None, {"pages": [{"list": [{"code": code, "parameters": args} for code, args in rows]}]}]}
            map_path = data / "Map001.json"
            map_path.write_text(json.dumps(payload), encoding="utf-8")
            result = exportar("rpgm", project, workspace, rpgm_safe_only=True)
            self.assertTrue(result.success, result.message)
            self.assertEqual(result.report["total"], 9)
            txt = Path(result.generated_files[0])
            raw = txt.read_text(encoding="utf-8")
            self.assertNotIn("Do not translate", raw)
            self.assertNotIn("Multiline event", raw)
            txt.write_text(raw.replace("NIGHT LOG", "REGISTRO NOTURNO").replace("NEW GAME", 'NOVO "JOGO"')
                           .replace("The lift is out of power.", "O elevador esta sem energia.")
                           .replace("It's a flashlight.", "Uma lanterna."), encoding="utf-8")
            self.assertEqual(len(rpgm_editor.load_txt(project, "", txt.parent, txt).rows), 9)
            result = importar("rpgm", project, workspace, txt, criar_backup=False)
            self.assertTrue(result.success, result.message)
            updated = commands(json.loads(map_path.read_bytes()))
            document = updated[0]["parameters"][3]
            self.assertEqual(document["Text"], original)
            self.assertEqual(document["Model"], "note.glb")
            self.assertEqual(document["EventId"], "8")
            self.assertEqual(document[rpgm_display.STORED_DOCUMENT], "REGISTRO NOTURNO\n\nTake the kit.")
            self.assertEqual(updated[1]["parameters"][3], {"Tooltips": "0,360,0,360:Uma lanterna.", "InteractionResult": "notebook"})
            self.assertEqual(updated[2]["parameters"][3], {"Text": "O elevador esta sem energia.", "X": "320"})
            self.assertEqual(updated[3:], commands(payload)[3:])
            reader = (project / rpgm_display.DOCUMENT_PLUGIN).read_text(encoding="utf-8")
            self.assertTrue(rpgm_display.document_display_enabled(reader))
            self.assertEqual(reader, rpgm_display.enable_document_display(reader))
            menu = project / next(iter(mapping))
            self.assertIn(r'label:"NOVO \"JOGO\""', menu.read_text(encoding="utf-8"))
            self.assertIn('name:"NEW GAME"', menu.read_text(encoding="utf-8"))
            doc = rpgm_editor.load_game(project, "", txt.parent)
            title = next(i for i, row in enumerate(doc.rows) if row.source == "NEW GAME")
            rpgm_editor.save_game_review(doc, {title: "INICIAR"}, txt.parent)
            self.assertIn('label:"INICIAR"', menu.read_text(encoding="utf-8"))
            backup = Path(result.report["backup"])
            rpgm_backups.restore_backup(txt.parent, project, backup, [next(iter(mapping))])
            self.assertEqual(menu.read_text(encoding="utf-8"), mapping[next(iter(mapping))])

    def test_invalid_tooltip_cannot_be_saved_during_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Map001.json"
            path.write_text(json.dumps({"events": [None, {"pages": [{"list": [{
                "code": 357, "parameters": ["ze/ui/ui-examine-object", "Object", "", {"Tooltips": "0,360,0,360:Example."}]
            }]}]}]}), encoding="utf-8")
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "ponto e v.rgula"):
                core.reintegrar_json(path, ["Novo; texto"], [[]], io.StringIO(), safe_only=True, validate_only=True)
            self.assertEqual(path.read_bytes(), before)
