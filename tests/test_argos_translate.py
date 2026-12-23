import hashlib
import io
import os
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from translator_core.argos_translate import (
    MODEL_FILES, MODEL_ID, ArgosTranslateConfig, _install_model, _translate_argos_batches, _translate_batch,
    model_ready, translate_renpy_argos,
)
from translator_core.unofficial_translate import (
    ARGOS_LOCAL, _Progress, checkpoint_path_for, export_pending_renpy, import_pending_renpy, output_path_for,
)


class ArgosTests(unittest.TestCase):
    def test_worker_layout_keeps_smaller_cpu_budgets(self):
        from translator_core.argos_translate import _worker_layout

        for cpus, expected in ((None, (1, 1)), (4, (1, 4)), (8, (2, 2)), (15, (2, 2)), (16, (6, 2)), (32, (6, 2))):
            with self.subTest(cpus=cpus), patch("translator_core.argos_translate.os.cpu_count", return_value=cpus):
                self.assertEqual(_worker_layout(), expected)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "all_translations.txt"
        self.original = "=== ARQUIVO_000 ===\r\nHello [PLACEHOLDER_0]!\r\n\r\nGoodbye.\r\n\r\nHello [PLACEHOLDER_0]!\r\n"
        self.source.write_bytes(self.original.encode("utf-8"))
        self.model = self.root / "models" / MODEL_ID

    def test_renpy_screen_labels_do_not_change_identical_dialogue_or_reuse_generic_memory(self):
        from translator_core import renpy_core as renpy

        project = self.root / "Game"
        tl = project / "game/tl/portuguese"
        tl.mkdir(parents=True)
        screens = tl / "screens.rpy"
        script = tl / "script.rpy"
        glossary = {"Back": "Voltar", "History": "História", "Skip": "Pular", "Auto": "Auto",
                    "Save": "Salvar", "Load": "Carregar", "Menu": "Menu", "Quit": "Sair"}
        screens.write_text("translate portuguese strings:\n" + "".join(f'    old "{s}"\n    new ""\n' for s in glossary), encoding="utf-8")
        script.write_text('translate portuguese scene_1:\n    # e "Back"\n    e ""\n', encoding="utf-8")

        with patch.dict(os.environ, {renpy.MEMORY_ENV_VAR: str(self.root / "memory")}):
            renpy._save_translation_memory(project, {"entries": {renpy._source_hash("Save"): {
                "source": "Save", "translation": "Salve", "placeholders": [],
            }}})
            for reuse in (False, True):
                with self.subTest(reuse=reuse):
                    export = renpy.exportar_renpy(project, self.root, use_translation_memory=reuse)
                    self.assertTrue(export.success, export.message)
                    with patch("translator_core.argos_translate._make_translator") as make:
                        make.return_value.return_value = ["Para trás"]
                        result = translate_renpy_argos(ArgosTranslateConfig(self.source, self.model))
                        make.return_value.assert_called_once_with(["Back"])
                    self.assertTrue(result.success, result.message)
                    self.assertEqual(result.report["ui_labels"], len(glossary))
                    target = Path(result.generated_files[0])
                    blocks = renpy.carregar_traducoes_global(target)
                    self.assertEqual(blocks["ARQUIVO_000"], list(glossary.values()))
                    self.assertEqual(blocks["ARQUIVO_001"], ["Para trás"])
            result = renpy.importar_renpy(project, self.root, target)
            self.assertTrue(result.success, result.message)
            self.assertIn('new "Salvar"', screens.read_text(encoding="utf-8-sig"))
            self.assertIn('e "Para trás"', script.read_text(encoding="utf-8-sig"))
            memory = renpy._load_translation_memory(project)["entries"]
            self.assertEqual(memory[renpy._source_hash("Save")]["translation"], "Salve")
            self.assertEqual(memory[renpy._source_hash("Save", ui_label=True)]["translation"], "Salvar")
            export = renpy.exportar_renpy(project, self.root)
            self.assertEqual(export.report["new"], 0)

    def test_renpy_glossary_preserves_save_dates_and_escaped_confirmations(self):
        from translator_core import renpy_core as renpy

        project = self.root / "Game"
        tl = project / "game/tl/portuguese"
        tl.mkdir(parents=True)
        common = {
            "Quick save complete.": "Salvamento rápido concluído.",
            "Are you sure you want to overwrite your save?": "Quer substituir este salvamento?",
            r"LOADING WILL LOSE UNSAVED PROGRESS.\nARE YOU SURE YOU WANT TO DO THIS?":
                r"CARREGAR O JOGO DESCARTARÁ O PROGRESSO NÃO SALVO.\nQUER CONTINUAR?",
            "{#weekday}Monday": "{#weekday}Monday",
            "{#month_short}Oct": "{#month_short}Oct",
            "%b %d, %H:%M": "%b %d, %H:%M",
        }
        screens = {"Text Speed": "Velocidade do texto", "Q.Load": "Carregar ráp.",
                   "{#file_time}%d": "{#file_time}%d"}
        for file, entries in (("common.rpy", common), ("screens.rpy", screens)):
            (tl / file).write_text("translate portuguese strings:\n" + "".join(
                f'    old "{source}"\n    new ""\n' for source in entries
            ), encoding="utf-8")
        (tl / "script.rpy").write_text('translate portuguese strings:\n    old "Text Speed"\n    new ""\n', encoding="utf-8")

        with patch.dict(os.environ, {renpy.MEMORY_ENV_VAR: str(self.root / "memory")}):
            source, phs = renpy.proteger_placeholders("{#weekday}Monday")
            renpy._save_translation_memory(project, {"entries": {renpy._source_hash(source, ui_label=True): {
                "source": source, "translation": "[PLACEHOLDER_0]Segunda-feira", "placeholders": phs,
            }}})
            export = renpy.exportar_renpy(project, self.root)
            self.assertTrue(export.success, export.message)
            self.assertEqual(export.report["reused"], 0)
            with patch("translator_core.argos_translate._make_translator") as make:
                make.return_value.return_value = ["Ritmo da escrita"]
                result = translate_renpy_argos(ArgosTranslateConfig(self.source, self.model))
                self.assertTrue(result.success, result.message)
                make.return_value.assert_called_once_with(["Text Speed"])
            self.assertEqual(result.report["ui_labels"], len(common) + len(screens))
            imported = renpy.importar_renpy(project, self.root, result.generated_files[0])
            self.assertTrue(imported.success, imported.message)
            for file, entries in (("common.rpy", common), ("screens.rpy", screens)):
                actual = (tl / file).read_text(encoding="utf-8-sig")
                for target in entries.values():
                    self.assertIn(f'new "{target}"', actual)
            self.assertIn('new "Ritmo da escrita"', (tl / "script.rpy").read_text(encoding="utf-8-sig"))

    def test_argos_opens_screen_glossary_metadata_from_previous_release(self):
        from translator_core import renpy_core as renpy
        from translator_core.renpy_ui_terms import UI_TERMS_FILENAME

        self.source.write_text("=== ARQUIVO_000 ===\nBack\n", encoding="utf-8")
        (self.root / renpy.MAP_FILENAME).write_text('{"ARQUIVO_000":"game/tl/portuguese/screens.rpy"}', encoding="utf-8")
        (self.root / UI_TERMS_FILENAME).write_text('{"1":["ARQUIVO_000","Back","Voltar"]}', encoding="utf-8")
        with patch("translator_core.argos_translate._make_translator") as make:
            result = translate_renpy_argos(ArgosTranslateConfig(self.source, self.model))
            self.assertTrue(result.success, result.message)
            make.assert_not_called()
        self.assertIn("Voltar", Path(result.generated_files[0]).read_text(encoding="utf-8-sig"))

    def test_continue_google_without_modifying_its_checkpoint(self):
        google = _Progress.load(self.source, "project")
        google.record("Hello [PLACEHOLDER_0]!", "Olá [PLACEHOLDER_0]!")
        google.save(50)
        checkpoint = checkpoint_path_for(self.source)
        saved = checkpoint.read_bytes()
        config = ArgosTranslateConfig(self.source, self.model, source_scope="project", reuse_google=True)
        with patch("translator_core.argos_translate._make_translator") as make:
            make.return_value.return_value = ["Adeus."]
            result = translate_renpy_argos(config)
            make.return_value.assert_called_once_with(["Goodbye."])
        self.assertTrue(result.success, result.message)
        output = output_path_for(self.source, ARGOS_LOCAL)
        self.assertEqual(output.read_bytes().decode("utf-8-sig"), self.original.replace("Hello", "Olá").replace("Goodbye.", "Adeus."))
        self.assertEqual(checkpoint.read_bytes(), saved)

    def test_renpy_argos_restores_matching_quote_escapes_without_retranslation(self):
        source = r'\"Have fun at work!\"'
        self.source.write_text(f"=== ARQUIVO_000 ===\n{source}\n\n", encoding="utf-8")
        with patch("translator_core.argos_translate._make_translator") as make:
            make.return_value.return_value = ['"Divirta-se no trabalho!"']
            result = translate_renpy_argos(ArgosTranslateConfig(self.source, self.model))
            self.assertTrue(result.success, result.message)
            make.return_value.assert_called_once_with([source])
        output = Path(result.generated_files[0]).read_text(encoding="utf-8-sig")
        self.assertIn(r'\"Divirta-se no trabalho!\"', output)

    def test_quote_escape_repair_leaves_ambiguous_quotes_unchanged(self):
        from translator_core.renpy_core import _restore_matching_quote_escapes

        for source, target in (("Hello", '"Oi"'), (r'\"Hello\"', '"Oi'),
                               (r'\"Hello\"', 'Disse "oi"'), (r'\"Hello\"', '"Oi "aí"!"'),
                               ("Hello", 'Disse " " e não ouviu'), ("Hello", 'Texto"colado"demais')):
            with self.subTest(source=source, target=target):
                self.assertEqual(_restore_matching_quote_escapes(source, target), target)

    def test_quote_escape_repair_keeps_clear_pairs_without_changing_words(self):
        from translator_core.renpy_core import _restore_matching_quote_escapes

        for source, target, expected in (
            ("Just say yes.", 'É só dizer "sim".', r'É só dizer \"sim\".'),
            (r'He said \"yes\"', 'Ele disse "sim".', r'Ele disse \"sim\".'),
            ("Say yes or no.", 'Diga "sim" ou "não".', r'Diga \"sim\" ou \"não\".'),
        ):
            with self.subTest(source=source, target=target):
                self.assertEqual(_restore_matching_quote_escapes(source, target), expected)
                self.assertEqual(_restore_matching_quote_escapes(source, expected), expected)

    def test_renpy_repairs_clear_lost_breaks_and_malformed_quotes(self):
        from translator_core.renpy_core import _repair_translation_text

        for source, target, expected in (
            (r'\nCopied.', 'Copiado.', r'\nCopiado.'),
            (r'That is done. \nNext step.', 'Terminei. Próximo passo.', r'Terminei. \nPróximo passo.'),
            (r'\"And one more thing.', '"E mais uma coisa."', r'\"E mais uma coisa.'),
            (r'...\"second opinion\", first.', '...segunda opinião", primeiro.', r'...\"segunda opinião\", primeiro.'),
            (r'That is done. \nNext step.', 'Terminei. Muito bem. Próximo passo.', 'Terminei. Muito bem. Próximo passo.'),
            (r'Left\t \nRight', 'Esquerda direita', 'Esquerda direita'),
            (r'He said \"hi\".', 'Ele disse "oi.', 'Ele disse "oi.'),
        ):
            with self.subTest(source=source, target=target):
                self.assertEqual(_repair_translation_text(source, target), expected)
                self.assertEqual(_repair_translation_text(source, expected), expected)

    def test_renpy_argos_applies_break_repair_before_accepting_batch(self):
        source = r'\nDone.'
        self.source.write_text(f"=== ARQUIVO_000 ===\n{source}\n\n", encoding="utf-8")
        with patch("translator_core.argos_translate._make_translator") as make:
            make.return_value.return_value = ["Concluído."]
            result = translate_renpy_argos(ArgosTranslateConfig(self.source, self.model))
            self.assertTrue(result.success, result.message)
            make.return_value.assert_called_once_with([source])
        self.assertIn(r'\nConcluído.', Path(result.generated_files[0]).read_text(encoding="utf-8-sig"))
        self.assertFalse(output_path_for(self.source).exists())

    def test_conflicting_google_scope_is_not_reused(self):
        _Progress.load(self.source, "other game").save(9)
        config = ArgosTranslateConfig(self.source, self.model, source_scope="project", reuse_google=True)
        with patch("translator_core.argos_translate._make_translator") as make:
            result = translate_renpy_argos(config)
            make.assert_not_called()
        self.assertFalse(result.success)
        self.assertIn("Google", result.message)
        self.assertFalse(checkpoint_path_for(self.source, ARGOS_LOCAL).exists())

    def test_legacy_google_progress_without_a_project_is_not_reused(self):
        import json

        google = _Progress.load(self.source, "")
        checkpoint_path_for(self.source).write_text(json.dumps({
            "source_sha256": google.digest, "provider": google.provider,
            "lines": ["=== ARQUIVO_000 ===\r\n", "Olá [PLACEHOLDER_0]!\r\n"],
        }), encoding="utf-8")
        config = ArgosTranslateConfig(self.source, self.model, source_scope="project", reuse_google=True)
        with patch("translator_core.argos_translate._make_translator") as make:
            result = translate_renpy_argos(config)
            make.assert_not_called()
        self.assertFalse(result.success)
        self.assertIn("não identifica o projeto", result.message)

    def test_recover_fragments_and_finish_invalid_dialogues_manually(self):
        config = ArgosTranslateConfig(self.source, self.model)
        previous = output_path_for(self.source, ARGOS_LOCAL)
        previous.write_text("keep old", encoding="ascii")
        with patch("translator_core.argos_translate._make_translator") as make:
            make.return_value.side_effect = [["Olá!", ""], ["Olá."]]
            result = translate_renpy_argos(config)
        self.assertFalse(result.success)
        self.assertEqual(previous.read_text(encoding="ascii"), "keep old")
        self.assertEqual(_Progress.load(self.source, "", ARGOS_LOCAL).completed, {"Hello [PLACEHOLDER_0]!": "Olá [PLACEHOLDER_0]!"})
        pending = export_pending_renpy(self.source, provider=ARGOS_LOCAL)
        self.assertTrue(pending.success, pending.message)
        path = Path(pending.generated_files[0])
        path.write_text(path.read_text(encoding="utf-8-sig").replace("Goodbye.", "Adeus."), encoding="utf-8-sig")
        result = import_pending_renpy(self.source, path, provider=ARGOS_LOCAL)
        self.assertTrue(result.success, result.message)
        self.assertIn("Adeus.", previous.read_text(encoding="utf-8-sig"))
        self.assertFalse(checkpoint_path_for(self.source, ARGOS_LOCAL).exists())

    def test_recovery_keeps_punctuation_after_player_name(self):
        from translator_core.orchestrator import exportar, importar

        project = self.root / "game_project"
        script = project / "game" / "tl" / "portuguese" / "script.rpy"
        script.parent.mkdir(parents=True)
        script.write_text(
            'translate portuguese example:\n    # mc "[player_name]. We... emailed?"\n'
            '    mc "[player_name]. We... emailed?"\n',
            encoding="utf-8",
        )
        workspace = self.root / "workspace"
        translated = "Nós... mandamos um e-mail?"

        def translate(texts):
            self.assertIn(texts, [["[PLACEHOLDER_0]. We... emailed?"], ["We... emailed?"]])
            return [translated]

        with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(self.root / "memory")}):
            exported = exportar("renpy", project, workspace)
            self.assertTrue(exported.success, exported.message)
            source = workspace / "renpy" / "all_translations.txt"
            with patch("translator_core.argos_translate._make_translator", return_value=translate):
                result = translate_renpy_argos(ArgosTranslateConfig(source, self.model))
            self.assertTrue(result.success, result.message)
            imported = importar("renpy", project, workspace, Path(result.generated_files[0]), criar_backup=False)
            self.assertTrue(imported.success, imported.message)
        self.assertIn(f'mc "[player_name]. {translated}"', script.read_text(encoding="utf-8-sig"))

    def test_direct_results_with_glued_words_use_recovery_but_valid_results_do_not(self):
        bad = "[PLACEHOLDER_0], listen to me."
        good = "[PLACEHOLDER_1]: please hurry."
        spaced = "Ask [PLACEHOLDER_2] tomorrow."
        reordered = "Ask [PLACEHOLDER_3] for help."
        replacements = iter([
            ["[PLACEHOLDER_0]Escute.", "[PLACEHOLDER_1]: Depressa.", "Pergunte [PLACEHOLDER_2]amanhã.", "Peça ajuda a [PLACEHOLDER_3]."],
            ["Escute.", "Pergunte.", "amanhã."],
        ])

        def translate(texts):
            if len(texts) == 3 and texts[0] != bad:
                self.assertEqual(texts, ["listen to me.", "Ask", "tomorrow."])
            return next(replacements)

        result, recovered = _translate_batch([bad, good, spaced, reordered], translate)
        self.assertEqual(result, {
            bad: "[PLACEHOLDER_0], Escute.", good: "[PLACEHOLDER_1]: Depressa.",
            spaced: "Pergunte [PLACEHOLDER_2] amanhã.",
            reordered: "Peça ajuda a [PLACEHOLDER_3].",
        })
        self.assertEqual(recovered, 2)

    def test_cancel_saves_valid_batch_and_resume_does_not_translate_it_again(self):
        cancel = threading.Event()
        config = ArgosTranslateConfig(self.source, self.model, cancel)

        def first_batch(sources):
            self.assertEqual(sources, ["Hello [PLACEHOLDER_0]!"])
            cancel.set()
            return ["Olá [PLACEHOLDER_0]!"]

        with patch("translator_core.argos_translate._make_translator", return_value=first_batch), patch("translator_core.argos_translate.BATCH_SIZE", 1):
            result = translate_renpy_argos(config)
        self.assertFalse(result.success)
        self.assertIn("cancelada", result.message)
        self.assertTrue(checkpoint_path_for(self.source, ARGOS_LOCAL).exists())
        cancel.clear()
        with patch("translator_core.argos_translate._make_translator") as make:
            make.return_value.return_value = ["Adeus."]
            result = translate_renpy_argos(config)
            make.return_value.assert_called_once_with(["Goodbye."])
        self.assertTrue(result.success, result.message)

    def test_parallel_batches_preserve_input_order(self):
        barrier = threading.Barrier(2)

        def translate(texts):
            barrier.wait(timeout=3)
            return [f"Translated {text}" for text in texts]

        with patch("translator_core.argos_translate._worker_layout", return_value=(2, 2)), patch(
            "translator_core.argos_translate.BATCH_SIZE", 1,
        ):
            results = list(_translate_argos_batches(["First", "Second"], translate, None))
        self.assertEqual(results, [({"First": "Translated First"}, 0), ({"Second": "Translated Second"}, 0)])

    def test_download_checks_integrity_and_extracts_only_expected_files(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zf:
            for name in MODEL_FILES:
                zf.writestr(f"{MODEL_ID}/{name}", "model data")
            zf.writestr(f"{MODEL_ID}/../../do-not-write", "unexpected")
        data = archive.getvalue()
        config = ArgosTranslateConfig(self.source, self.model)
        with patch("translator_core.argos_translate.MODEL_SIZE", len(data)), patch("translator_core.argos_translate.urllib.request.urlopen") as request:
            request.return_value = io.BytesIO(data)
            with self.assertRaisesRegex(ValueError, "integridade"):
                _install_model(config)
            self.assertFalse(self.model.exists())
            request.return_value = io.BytesIO(data)
            with patch("translator_core.argos_translate.MODEL_SHA256", hashlib.sha256(data).hexdigest()):
                _install_model(config)
        self.assertTrue(model_ready(self.model))
        self.assertFalse((self.model.parent / "do-not-write").exists())
