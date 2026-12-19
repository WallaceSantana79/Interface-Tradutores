import json
import os
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from translator_core import rpgm_backups, rpgm_editor, rpgm_memory
from translator_core.orchestrator import exportar, importar
from translator_core.vxace_marshal import Reader
from translator_core.vxace_marshal import packed_length


def small(n):
    return bytes([n + 5 if n else 0])


def symbol(name):
    raw = name.encode("ascii")
    return b":" + small(len(raw)) + raw


def string(text, utf8=True):
    raw = text.encode("utf-8")
    return b'I"' + small(len(raw)) + raw + small(1) + symbol("E") + (b"T" if utf8 else b"F")


def array(*values):
    return b"[" + small(len(values)) + b"".join(values)


def integer(value):
    if value < 123:
        return b"i" + small(value)
    return b"i\x02" + value.to_bytes(2, "little")


def obj(klass, **fields):
    return b"o" + symbol("RPG::" + klass) + small(len(fields)) + b"".join(
        symbol("@" + key) + value for key, value in fields.items())


def cmd(code, *params):
    return obj("EventCommand", code=integer(code), indent=integer(0), parameters=array(*params))


def section(key, name, source):
    zipped = zlib.compress(source.encode("utf-8"))
    return array(integer(key), string(name), b'"' + packed_length(len(zipped)) + zipped)


def fake_project(root, version="VX Ace"):
    data = root / "Data"
    data.mkdir(parents=True)
    extension, marker = {"XP": (".rxdata", ".rxproj"), "VX": (".rvdata", ".rvproj"),
                         "VX Ace": (".rvdata2", ".rvproj2")}[version]
    (root / ("Game" + marker)).touch()
    system = obj("System", version_id=integer(1), game_title=string("Example"),
                 terms=obj("System::Terms", commands=array(string("Save", utf8=False))))
    commands = array(cmd(101 if version == "XP" else 401, string("Hello \\V[1]!")), cmd(102, array(string("Yes"), string("No"))),
                     cmd(402, integer(0), string("Yes")), cmd(402, integer(1), string("No")),
                     cmd(355, string('puts "Do not export"')))
    event = obj("Event", pages=array(obj("Event::Page", list=commands)), name=string("Internal event name"))
    rpg_map = obj("Map", events=b"{\x06" + integer(1) + event, parallax_name=string("img.png"))
    items = array(b"0", obj("Item", name=string("Potion"), description=string("Restores HP"), note=string("<Tag>")))
    for name, body in (("System", system), ("Items", items), ("Map001", rpg_map), ("Scripts", b"0")):
        (data / f"{name}{extension}").write_bytes(b"\x04\x08" + body)
    (root / ("Save01" + extension)).write_bytes(b"Not touched")
    return root


class VxAceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = fake_project(self.root / "game")
        self.workspace = self.root / "workspace"
        self.ws = self.workspace / "rpgm"
        self.txt = self.ws / "rpgm_translations.txt"

    def export(self):
        result = exportar("rpgm", self.game, self.workspace)
        self.assertTrue(result.success, result.message)
        return self.txt.read_text(encoding="utf-8")

    def test_roundtrip_with_backup_choice_mirrors_and_ascii_flag(self):
        exported = self.export()
        self.assertEqual(exported.splitlines().count("Yes"), 1)
        self.assertNotIn("Do not export", exported)
        self.assertNotIn("img.png", exported)
        originals = {path: path.read_bytes() for path in (self.game / "Data").glob("*.rvdata2")}
        edited = (exported.replace("Hello [PLACEHOLDER_0]!", "Olá [PLACEHOLDER_0]!")
                  .replace("Yes", "Sim").replace("Potion", "Poção").replace("Save", "Gravação"))
        self.txt.write_text(edited, encoding="utf-8")
        result = importar("rpgm", self.game, self.workspace, self.txt, criar_backup=False)
        self.assertTrue(result.success, result.message)
        self.assertEqual(result.report["changed"], 4)
        data = self.game / "Data"
        parsed = Reader((data / "System.rvdata2").read_bytes()).parse()
        cmd_save = parsed.attrs["@terms"].attrs["@commands"].data[0]
        self.assertEqual((cmd_save.text(), cmd_save.encoding), ("Gravação", "utf8"))
        parsed = Reader((data / "Map001.rvdata2").read_bytes()).parse()
        commands = parsed.attrs["@events"].data[0][1].attrs["@pages"].data[0].attrs["@list"].data
        params = [cmd.attrs["@parameters"].data for cmd in commands]
        self.assertEqual(params[0][0].text(), "Olá \\V[1]!")
        self.assertEqual((params[1][0].data[0].text(), params[2][1].text()), ("Sim", "Sim"))
        self.assertEqual(params[4][0].text(), 'puts "Do not export"')
        self.assertEqual((self.game / "Save01.rvdata2").read_bytes(), b"Not touched")
        snapshot, = rpgm_backups.list_backups(self.ws, self.game)
        self.assertEqual(snapshot.operation, "importação VX Ace")
        self.assertEqual(json.loads((snapshot.path / ".interface_backup.json").read_bytes())["identity"]["versionId"], 1)
        self.assertNotIn("Data/Scripts.rvdata2", snapshot.files)
        rpgm_backups.restore_backup(self.ws, self.game, snapshot.path, list(snapshot.files))
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)

    def test_invalid_txt_and_failed_second_replace_leave_files_intact(self):
        original = self.export()
        files = {path: path.read_bytes() for path in (self.game / "Data").glob("*.rvdata2")}
        self.txt.write_text(original.replace("[PLACEHOLDER_0]", ""), encoding="utf-8")
        result = importar("rpgm", self.game, self.workspace, self.txt, criar_backup=False)
        self.assertFalse(result.success)
        self.assertIn("Map001.rvdata2", result.message)
        self.assertEqual({path: path.read_bytes() for path in files}, files)
        self.txt.write_text(original.replace("Potion", "Poção").replace("Yes", "Sim"), encoding="utf-8")
        replace = os.replace

        def fail_map(src, dst):
            if dst == self.game / "Data/Map001.rvdata2":
                raise OSError("simulated failure")
            return replace(src, dst)

        with patch("translator_core.vxace_core.os.replace", side_effect=fail_map):
            result = importar("rpgm", self.game, self.workspace, self.txt, criar_backup=False)
        self.assertFalse(result.success)
        self.assertEqual({path: path.read_bytes() for path in files}, files)

    def test_archive_and_stale_workspace_are_refused(self):
        self.export()
        archive = self.game / "Game.rgss3a"
        archive.write_bytes(b"not inspected")
        result = exportar("rpgm", self.game, self.workspace)
        self.assertIn("sem pacote", result.message)
        archive.unlink()
        items = self.game / "Data/Items.rvdata2"
        items.write_bytes(items.read_bytes() + b"0")
        result = importar("rpgm", self.game, self.workspace, self.txt, criar_backup=False)
        self.assertIn("mudou desde", result.message)

    def test_duplicate_headers_and_mixed_engine_plans_are_refused(self):
        original = self.export()
        self.txt.write_text(original + original, encoding="utf-8")
        result = importar("rpgm", self.game, self.workspace, self.txt, criar_backup=False)
        self.assertIn("duplicado", result.message)
        mv = self.root / "mv"
        (mv / "data").mkdir(parents=True)
        (mv / "data/Items.json").write_bytes(b'[null,{"name":"Mango"}]')
        result = importar("rpgm", mv, self.workspace, self.txt, criar_backup=False)
        self.assertIn("exportação XP/VX/VX Ace", result.message)
        self.assertTrue(exportar("rpgm", mv, self.workspace, rpgm_safe_only=True).success)
        result = importar("rpgm", self.game, self.workspace, self.txt, criar_backup=False)
        self.assertFalse(result.success)

    def test_reader_does_not_edit_shared_strings_or_instantiate_classes(self):
        doc = Reader(b"\x04\x08" + array(string("x"), b"@\x06", obj("Unknown", name=string("y")))).parse()
        self.assertIs(doc.data[0], doc.data[1])
        self.assertIsNone(doc.data[0].text())
        self.assertEqual(doc.data[2].name, "RPG::Unknown")

    def test_parity_for_three_rgss_formats(self):
        with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(self.root / "memory")}):
            for version in ("XP", "VX", "VX Ace"):
                with self.subTest(version=version):
                    base = self.root / version
                    project = fake_project(base / "Example-v0.1", version)
                    clean = fake_project(base / "Example-v0.2", version)
                    work = base / "work"
                    workspace = work / "rpgm"
                    txt = workspace / "rpgm_translations.txt"
                    result = exportar("rpgm", project, work, rpgm_use_translation_memory=True)
                    self.assertTrue(result.success, result.message)
                    doc = rpgm_editor.load_txt(project, "", workspace, txt)
                    translations = {"Potion": "Poção", "Hello [PLACEHOLDER_0]!": "Olá [PLACEHOLDER_0]!", "Yes": "Sim"}
                    edited = rpgm_editor.save_review(doc, {
                        i: translations.get(row.translation, "PT " + row.translation) for i, row in enumerate(doc.rows)
                    }, workspace)
                    result = importar("rpgm", project, work, edited, criar_backup=True)
                    self.assertTrue(result.success, result.message)
                    self.assertEqual(result.report["changed"], len(doc.rows))
                    game = rpgm_editor.load_game(project, "", workspace)
                    pos = next(i for i, row in enumerate(game.rows) if row.source == "Potion")
                    self.assertEqual(game.rows[pos].translation, "Poção")
                    rpgm_editor.save_game_review(game, {pos: "Poção pequena"}, workspace, update_memory=True)
                    original_link = rpgm_editor.link_original(project, workspace, clean)
                    self.assertTrue(original_link.files)
                    result = exportar("rpgm", clean, work, rpgm_use_translation_memory=True)
                    self.assertTrue(result.success, result.message)
                    self.assertEqual(result.report["new"], 0)
                    self.assertEqual(txt.read_bytes(), b"")
                    result = importar("rpgm", clean, work, txt, criar_backup=True)
                    self.assertTrue(result.success, result.message)
                    self.assertEqual(result.report["reused"], len(doc.rows))
                    new = rpgm_editor.load_game(clean, "", workspace)
                    self.assertEqual(next(row.translation for row in new.rows if row.source == "Potion"), "Poção pequena")
            key_paths = {rpgm_memory.memory_path(self.root / v / "Example-v0.1", self.root / v / "Example-v0.1/Data")
                         for v in ("XP", "VX", "VX Ace")}
            self.assertEqual(len(key_paths), 3)

    def test_scripts_are_opt_in_overlay_is_removable_and_choices_are_not_wrapped(self):
        for version, extension in (("XP", ".rxdata"), ("VX", ".rvdata"), ("VX Ace", ".rvdata2")):
            with self.subTest(version=version):
                root = self.root / version
                project = fake_project(root / "game", version)
                workspace = root / "work"
                ws = workspace / "rpgm"
                scripts = project / "Data" / ("Scripts" + extension)
                main = '# encoding: UTF-8\nputs "Other code"\n'
                vocab = 'module Vocab\n  ShopBuy = "Buy %1$s"\n  Asset = "Window.png"\nend\n'
                raw = b"\x04\x08" + array(section(1, "Vocab", vocab), section(2, "Main", main))
                scripts.write_bytes(raw)
                event = obj("CommonEvent", list=array(
                    *( (cmd(101, string("Short text")),) if version == "XP" else
                      (cmd(101, string(""), integer(0)), cmd(401, string("Short text"))) ),
                    cmd(0)))
                dialog = project / "Data" / ("CommonEvents" + extension)
                dialog.write_bytes(b"\x04\x08" + array(b"0", event))
                source = ws / "rpgm_translations.txt"
                self.assertTrue(exportar("rpgm", project, workspace).success)
                self.assertNotIn("Buy", source.read_text(encoding="utf-8"))
                result = exportar("rpgm", project, workspace, rpgm_plugin_labels=True)
                self.assertTrue(result.success, result.message)
                self.assertIn("Vocab", result.report["plugins"]["included"])
                text = source.read_text(encoding="utf-8")
                self.assertIn("Buy [PLACEHOLDER_0]", text)
                self.assertNotIn("Window.png", text)
                long = "Esta fala foi escrita para ocupar duas linhas e caber na caixa sem afetar comandos do jogo."
                source.write_text(text.replace("Buy", 'Comprar "item"').replace("Short text", long)
                                  .replace("\nYes\n", "\n" + long + "\n"), encoding="utf-8")
                result = importar("rpgm", project, workspace, source, criar_backup=True, rpgm_install_overlay=True)
                self.assertTrue(result.success, result.message)
                self.assertIn(b"\n", Reader(dialog.read_bytes()).parse().data[1].attrs["@list"].data[int(version != "XP")]
                              .attrs["@parameters"].data[0].data)
                entries = Reader(scripts.read_bytes()).parse().data
                before_remove = zlib.decompress(entries[0].data[2].data)
                self.assertIn(b'Comprar \\"item\\" %1$s', before_remove)
                self.assertTrue(zlib.decompress(entries[1].data[2].data).startswith(b"# encoding: UTF-8\n# BEGIN"))
                from translator_core.vxace_core import set_overlay
                self.assertIsNone(set_overlay(project, ws, enable=True))
                self.assertTrue(set_overlay(project, ws, enable=False))
                entries = Reader(scripts.read_bytes()).parse().data
                self.assertEqual(zlib.decompress(entries[1].data[2].data).decode(), main)
                self.assertEqual(zlib.decompress(entries[0].data[2].data), before_remove)
                self.assertIsNone(set_overlay(project, ws, enable=False))
