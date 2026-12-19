import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translator_core import rpgm_backups, rpgm_editor
from translator_core.orchestrator import exportar, importar
from translator_core.utils import create_backup_snapshot


class RpgmEditorTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.workspace = self.root / "workspace"
        self.ws = self.workspace / "rpgm"
        self.source = self.ws / "rpgm_translations.txt"
        env = patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(self.root / "memory")})
        env.start()
        self.addCleanup(env.stop)

    def game(self, folder="Farm-v0.1"):
        game = self.root / folder
        path = game / "data/Map001.json"
        path.parent.mkdir(parents=True)
        (path.parent / "System.json").write_text('{"gameTitle":"Demo farm"}', encoding="utf-8")
        pages = [[["First line.", "Hello \\V[1] and \\N[2].", "After line."], ["Other page."]], [["Other event."]]]
        events = [None, *({"pages": [{"list": [{"code": 401, "parameters": [line]} for line in lines]}
                                     for lines in event]} for event in pages)]
        path.write_text(json.dumps({"events": events}), encoding="utf-8")
        return game, path

    def load(self, project, txt, *, export=True, memory=False):
        if export:
            result = exportar("rpgm", project, self.workspace, rpgm_safe_only=True, rpgm_use_translation_memory=memory)
            self.assertTrue(result.success, result.message)
        return rpgm_editor.load_txt(project, "", self.ws, txt)

    def test_context_and_detailed_code_diagnostics(self):
        project, _ = self.game()
        doc = self.load(project, self.source)
        self.assertEqual(doc.rows[1].location, "Mapa 1 · Evento 1 · Página 1")
        self.assertEqual(doc.rows[1].source, "Hello \\V[1] and \\N[2].")
        self.assertEqual(doc.rows[1].txt_line, 3)
        self.assertEqual(doc.neighbors(1), (0, 2))
        self.assertEqual(doc.neighbors(3), (None, None))
        for draft, detail in (
            ("Oi [PLACEHOLDER_0].", "códigos ausentes"),
            ("Oi [PLACEHOLDER_0] [PLACEHOLDER_1] \\V[3].", "códigos adicionais"),
            ("Oi [PLACEHOLDER_1] [PLACEHOLDER_0].", "fora da ordem"),
        ):
            issue, = doc.warnings({1: draft})
            self.assertTrue(issue.blocking)
            self.assertIn(detail, issue.reason)
        self.assertIn("N[2]", doc.warnings({1: "Oi [PLACEHOLDER_0]."})[0].reason)

    def test_edit_creates_copy_of_export_and_preserves_crlf_bom(self):
        project, path = self.game()
        exportar("rpgm", project, self.workspace, rpgm_safe_only=True)
        original = path.read_bytes()
        reference = self.source.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8-sig")
        self.source.write_bytes(reference)
        doc = self.load(project, self.source, export=False)
        target = rpgm_editor.save_review(doc, {0: "Primeira fala."}, self.ws)
        self.assertNotEqual(target, self.source)
        self.assertEqual(target.read_bytes(), reference.replace(b"First line.", b"Primeira fala."))
        self.assertEqual(self.source.read_bytes(), reference)
        self.assertEqual(path.read_bytes(), original)
        result = importar("rpgm", project, self.workspace, target, criar_backup=False)
        self.assertTrue(result.success, result.message)

    def test_structure_and_stale_files_cannot_be_written(self):
        project, path = self.game()
        exportar("rpgm", project, self.workspace, rpgm_safe_only=True)
        txt = self.root / "translated.txt"
        original = self.source.read_bytes()
        txt.write_bytes(original.replace(b"First line.", b"First\nline."))
        doc = self.load(project, txt, export=False)
        self.assertTrue(any(issue.blocking for issue in doc.issues))
        self.assertTrue(all(row.target is None for row in doc.rows))
        txt.write_bytes(original)
        doc = self.load(project, txt, export=False)
        txt.write_bytes(original + b"\n")
        with self.assertRaisesRegex(ValueError, "mudou fora"):
            rpgm_editor.save_review(doc, {0: "Edit"}, self.ws)
        txt.write_bytes(original)
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "mudou desde"):
            rpgm_editor.save_review(doc, {0: "Edit"}, self.ws)

    def test_reused_rows_are_read_only_and_do_not_shift_pending_text(self):
        project, _ = self.game()
        self.load(project, self.source, memory=True)
        txt = self.root / "pt.txt"
        txt.write_bytes(self.source.read_bytes().replace(b"First line.", b"Primeira."))
        self.assertTrue(importar("rpgm", project, self.workspace, txt, criar_backup=False).success)
        newer, _ = self.game("Farm-v0.2")
        doc = self.load(newer, self.source, memory=True)
        self.assertEqual(doc.rows[0].translation, "Primeira.")
        self.assertIsNone(doc.rows[0].target)
        self.assertEqual(doc.rows[1].txt_line, 2)
        self.assertFalse(doc.warnings())

    def test_game_mode_preserves_original_and_updates_memory_only_when_asked(self):
        from translator_core import rpgm_memory

        project, path = self.game()
        self.load(project, self.source, memory=True)
        txt = self.root / "pt.txt"
        txt.write_bytes(self.source.read_bytes().replace(b"First line.", b"Primeira."))
        self.assertTrue(importar("rpgm", project, self.workspace, txt, criar_backup=False).success)
        memory = rpgm_memory.memory_path(project, path.parent)
        saved = memory.read_bytes()
        before = path.read_bytes()
        doc = rpgm_editor.load_game(project, "", self.ws)
        self.assertEqual((doc.rows[0].source, doc.rows[0].translation), ("First line.", "Primeira."))
        notes = rpgm_editor.save_game_review(doc, {0: "Primeira fala."}, self.ws)
        backup = Path(notes[0].removeprefix("Backup: "))
        self.assertEqual((backup / "data/Map001.json").read_bytes(), before)
        self.assertEqual(memory.read_bytes(), saved)
        updated = rpgm_editor.load_game(project, "", self.ws)
        self.assertEqual(updated.rows[0].source, "First line.")
        self.assertEqual(updated.rows[0].translation, "Primeira fala.")
        # Replace a known stored variant, but do not overwrite a different one.
        rpgm_editor.save_game_review(updated, {0: "Primeira."}, self.ws)
        doc = rpgm_editor.load_game(project, "", self.ws)
        rpgm_editor.save_game_review(doc, {0: "Primeira corrigida."}, self.ws, update_memory=True)
        newer, _ = self.game("Farm-v0.2")
        review = self.load(newer, self.source, memory=True)
        self.assertEqual(review.rows[0].translation, "Primeira corrigida.")

    def test_game_without_reference_can_edit_choice_and_branch(self):
        project, path = self.game()
        content = json.loads(path.read_bytes())
        commands = content["events"][1]["pages"][0]["list"]
        commands += [
            {"code": 102, "indent": 0, "parameters": [["Sim", "Nao"], 1, 0]},
            {"code": 402, "indent": 0, "parameters": [0, "Sim"]},
            {"code": 402, "indent": 0, "parameters": [1, "Nao"]},
            {"code": 404, "indent": 0, "parameters": []},
        ]
        path.write_text(json.dumps(content), encoding="utf-8")
        doc = rpgm_editor.load_game(project, "", self.ws)
        index = next(i for i, row in enumerate(doc.rows) if row.translation == "Sim")
        self.assertFalse(doc.rows[index].source)
        self.assertEqual(len(doc.rows[index].linked), 1)
        rpgm_editor.save_game_review(doc, {index: "Aceitar"}, self.ws, update_memory=True)
        actual = json.loads(path.read_bytes())["events"][1]["pages"][0]["list"]
        self.assertEqual(actual[3]["parameters"], [["Aceitar", "Nao"], 1, 0])
        self.assertEqual(actual[4]["parameters"], [0, "Aceitar"])
        self.assertEqual(actual[5:], commands[5:])
        self.assertFalse((self.root / "memory/rpgm").exists())

    def test_link_clean_copy_of_mv_recovers_original_without_changing_game(self):
        project, path = self.game()
        reference, clean = self.game("Clean copy")
        for root, filename in ((project, path), (reference, clean)):
            (root / "www/js").mkdir(parents=True)
            (root / "www/js/rpg_core.js").write_bytes(b'Utils.RPGMAKER_VERSION = "1.6.2";')
            filename.parent.rename(root / "www/data")
        path = project / "www/data/Map001.json"
        path.write_bytes(path.read_bytes().replace(b"First line.", b"Primeira fala."))
        before = path.read_bytes()
        self.assertFalse(rpgm_editor.load_game(project, "", self.ws).rows[0].source)
        result = rpgm_editor.link_original(project, self.ws, reference)
        self.assertEqual((result.files, result.texts, result.skipped), (("Map001.json",), 5, ()))
        doc = rpgm_editor.load_game(project, "", self.ws)
        self.assertEqual((doc.rows[0].source, doc.rows[0].translation), ("First line.", "Primeira fala."))
        self.assertEqual(doc.rows[1].source, "Hello \\V[1] and \\N[2].")
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.root / "memory/rpgm").exists())

    def test_link_rejects_same_game_and_wrong_version_and_skips_modified_structure(self):
        project, path = self.game()
        reference, clean = self.game("Other")
        with self.assertRaisesRegex(ValueError, "diferente"):
            rpgm_editor.link_original(project, self.ws, path.parent)
        system = clean.parent / "System.json"
        system.write_bytes(b'{"gameTitle":"Other game"}')
        with self.assertRaisesRegex(ValueError, "System.json"):
            rpgm_editor.link_original(project, self.ws, reference)
        system.unlink()
        original = clean.read_bytes()
        clean.write_bytes(original.replace(b'"code": 401', b'"indent": 1, "code": 401', 1))
        result = rpgm_editor.link_original(project, self.ws, reference)
        self.assertEqual((result.texts, result.skipped), (0, ("Map001.json",)))
        clean.write_bytes(original.replace(b"V[1]", b"V[3]"))
        self.assertEqual(rpgm_editor.link_original(project, self.ws, reference).texts, 0)
        clean.write_bytes(original)
        self.assertEqual(rpgm_editor.link_original(project, self.ws, reference).texts, 5)

    def test_restore_selected_files_preserves_other_data_and_can_be_undone(self):
        project, path = self.game()
        system = path.parent / "System.json"
        save = project / "save/file1.rpgsave"
        save.parent.mkdir()
        save.write_bytes(b"keep me")
        original = path.read_bytes()
        backup = create_backup_snapshot("rpgm", project, self.ws, [path, system])
        path.write_bytes(original.replace(b"First line.", b"Primeira."))
        translated = path.read_bytes()
        system.write_bytes(b'{"gameTitle":"Demo farm","terms":{"commands":["Salvar"]}}')
        listing = rpgm_backups.list_backups(self.ws, project)
        self.assertEqual([item.path for item in listing], [backup])
        other, _ = self.game("Other")
        self.assertFalse(rpgm_backups.list_backups(self.ws, other))
        with self.assertRaisesRegex(ValueError, "não pertence"):
            rpgm_backups.restore_backup(self.ws, other, backup, ["data/Map001.json"])
        safety = rpgm_backups.restore_backup(self.ws, project, backup, ["data/Map001.json"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(save.read_bytes(), b"keep me")
        self.assertEqual(system.read_bytes(), b'{"gameTitle":"Demo farm","terms":{"commands":["Salvar"]}}')
        self.assertEqual(rpgm_backups.list_backups(self.ws, project)[0].operation, "antes de restaurar")
        rpgm_backups.restore_backup(self.ws, project, safety, ["data/Map001.json"])
        self.assertEqual(path.read_bytes(), translated)
        (backup / "data/Map001.json").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "foi alterado"):
            rpgm_backups.restore_backup(self.ws, project, backup, ["data/Map001.json"])
        self.assertEqual(path.read_bytes(), translated)
        (backup / ".interface_backup.json").unlink()
        self.assertNotIn(backup, [item.path for item in rpgm_backups.list_backups(self.ws, project)])

    def test_restore_refuses_backup_of_different_version_at_same_path(self):
        project, path = self.game()
        system = path.parent / "System.json"
        system.write_bytes(b'{"gameTitle":"Demo farm","versionId":1}')
        backup = create_backup_snapshot("rpgm", project, self.ws, [path])
        system.write_bytes(b'{"gameTitle":"Demo farm","versionId":2}')
        self.assertFalse(rpgm_backups.list_backups(self.ws, project))
        with self.assertRaisesRegex(ValueError, "versão"):
            rpgm_backups.restore_backup(self.ws, project, backup, ["data/Map001.json"])

    def test_restore_accepts_nested_data_but_not_save_directories(self):
        project, map_path = self.game()
        config = map_path.parent / "PluginData/config.json"
        save = map_path.parent / "Save/file1.json"
        for path in (config, save):
            path.parent.mkdir()
            path.write_bytes(b'{"name":"before"}')
        backup = create_backup_snapshot("rpgm", project, self.ws, [config, save])
        for path in (config, save):
            path.write_bytes(b'{"name":"after"}')
        with self.assertRaisesRegex(ValueError, "não faz parte"):
            rpgm_backups.restore_backup(self.ws, project, backup, ["data/Save/file1.json"])
        rpgm_backups.restore_backup(self.ws, project, backup, ["data/PluginData/config.json"])
        self.assertEqual(config.read_bytes(), b'{"name":"before"}')
        self.assertEqual(save.read_bytes(), b'{"name":"after"}')

    def test_restore_rolls_back_when_second_replacement_fails(self):
        project, path = self.game()
        system = path.parent / "System.json"
        backup = create_backup_snapshot("rpgm", project, self.ws, [path, system])
        path.write_bytes(path.read_bytes().replace(b"First line.", b"Primeira."))
        current = path.read_bytes()
        replace = os.replace

        def fail_last(temp, target):
            if target == system:
                raise OSError("simulated write failure")
            replace(temp, target)

        with patch("translator_core.rpgm_backups.os.replace", side_effect=fail_last), self.assertRaises(OSError):
            rpgm_backups.restore_backup(self.ws, project, backup, ["data/Map001.json", "data/System.json"])
        self.assertEqual(path.read_bytes(), current)

    def test_game_failed_validation_or_write_keeps_originals(self):
        project, path = self.game()
        system = path.parent / "System.json"
        system.write_text('{"gameTitle":"Demo farm","terms":{"commands":["Save"]}}', encoding="utf-8")
        doc = rpgm_editor.load_game(project, "", self.ws)
        originals = {p: p.read_bytes() for p in (path, system)}
        with self.assertRaises(ValueError):
            rpgm_editor.save_game_review(doc, {1: "Missing codes"}, self.ws)
        system_row = next(i for i, row in enumerate(doc.rows) if row.source == "" and row.translation == "Save")
        replace = os.replace

        def fail_staged(temp, target):
            if target == system:
                raise OSError("simulated write failure")
            replace(temp, target)

        with patch("translator_core.rpgm_editor.os.replace", side_effect=fail_staged), self.assertRaises(OSError):
            rpgm_editor.save_game_review(doc, {0: "Primeira.", system_row: "Salvar"}, self.ws)
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)
        path.write_bytes(originals[path] + b"\n")
        with self.assertRaisesRegex(ValueError, "mudou fora"):
            rpgm_editor.save_game_review(doc, {0: "Primeira."}, self.ws)
