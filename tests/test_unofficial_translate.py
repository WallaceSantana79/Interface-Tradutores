from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from translator_core.unofficial_translate import UnofficialTranslateConfig, output_path_for, translate_renpy_unofficial


class UnofficialTranslateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests")
        self.path = Path(self.tmp.name) / "all_translations.txt"
        self.path.write_text("=== ARQUIVO_000 ===\nHello [PLACEHOLDER_0]\n\nGoodbye\n\n", encoding="utf-8-sig")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_preserves_headers_placeholders_and_line_breaks(self) -> None:
        with patch("translator_core.unofficial_translate._request_translation", side_effect=lambda text, timeout: text.replace("Hello", "Olá").replace("Goodbye", "Adeus")):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertTrue(result.success, result.message)
        self.assertEqual(output_path_for(self.path).read_text(encoding="utf-8-sig"), "=== ARQUIVO_000 ===\nOlá [PLACEHOLDER_0]\n\nAdeus\n\n")
        self.assertIn("Hello", self.path.read_text(encoding="utf-8-sig"))

    def test_cancellation_resumes_only_completed_lines(self) -> None:
        cancel = threading.Event()
        def first(text, timeout):
            cancel.set()
            return text.replace("Hello", "Olá")
        with patch("translator_core.unofficial_translate._request_translation", side_effect=first) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, cancel, max_workers=1, batch_size=1))
            self.assertFalse(result.success)
            self.assertEqual(request.call_count, 1)
        cancel.clear()
        with patch("translator_core.unofficial_translate._request_translation", return_value="Adeus") as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, cancel, max_workers=1, batch_size=1))
            self.assertTrue(result.success, result.message)
            self.assertEqual(request.call_count, 1)
        self.assertIn("Olá [PLACEHOLDER_0]", output_path_for(self.path).read_text(encoding="utf-8-sig"))

    def test_changed_placeholder_does_not_overwrite_previous_translation(self) -> None:
        output = output_path_for(self.path)
        output.write_text("arquivo anterior", encoding="utf-8")
        with patch("translator_core.unofficial_translate._request_translation", return_value="Olá sem marcador"):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        self.assertIn("alterou códigos", result.message)
        self.assertEqual(output.read_text(encoding="utf-8"), "arquivo anterior")

    def test_rejects_injected_header(self) -> None:
        self.path.write_text("=== ARQUIVO_000 ===\nHello there\n", encoding="utf-8")
        with patch("translator_core.unofficial_translate._request_translation", return_value="=== ARQUIVO_999 ==="):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        self.assertFalse(output_path_for(self.path).exists())

    def test_rate_limit_saves_progress_and_invalid_checkpoint_is_not_overwritten(self) -> None:
        checkpoint = output_path_for(self.path).with_suffix(".txt.checkpoint.json")
        with patch("translator_core.unofficial_translate._request_translation", side_effect=urllib.error.HTTPError("url", 429, "limit", {}, None)):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        self.assertTrue(checkpoint.exists())
        self.assertIn("limitado", result.message)
        checkpoint.write_text("{invalido", encoding="utf-8")
        result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        self.assertEqual(result.report["kind"], "checkpoint_conflict")
        self.assertEqual(checkpoint.read_text(encoding="utf-8"), "{invalido")

    def test_rejects_progress_for_changed_source(self) -> None:
        cancel = threading.Event()
        cancel.set()
        translate_renpy_unofficial(UnofficialTranslateConfig(self.path, cancel))
        checkpoint = output_path_for(self.path).with_suffix(".txt.checkpoint.json")
        original_checkpoint = json.loads(checkpoint.read_text(encoding="utf-8"))
        self.path.write_text("=== ARQUIVO_000 ===\nNew text\n", encoding="utf-8")
        result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        self.assertEqual(result.report["kind"], "checkpoint_conflict")
        self.assertEqual(json.loads(checkpoint.read_text(encoding="utf-8")), original_checkpoint)

    def test_batches_deduplicate_identical_lines(self) -> None:
        self.path.write_text("=== ARQUIVO_000 ===\nHello\n\nHello\n\nGoodbye\n", encoding="utf-8")
        with patch("translator_core.unofficial_translate._request_translation", side_effect=lambda text, timeout: text.replace("Hello", "Olá").replace("Goodbye", "Adeus")) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertTrue(result.success, result.message)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(output_path_for(self.path).read_text(encoding="utf-8-sig"), "=== ARQUIVO_000 ===\nOlá\n\nOlá\n\nAdeus\n")
        self.assertIn("repetições reaproveitadas: 1", result.message)

    def test_corrupted_batch_falls_back_to_individual_requests(self) -> None:
        self.path.write_text("=== ARQUIVO_000 ===\nHello [PLACEHOLDER_0]\n\nGoodbye\n", encoding="utf-8")
        def translate(text, timeout):
            if "ZXQ" in text:
                return "marcadores alterados"
            return text.replace("Hello", "Olá").replace("Goodbye", "Adeus")
        with patch("translator_core.unofficial_translate._request_translation", side_effect=translate) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=1))
        self.assertTrue(result.success, result.message)
        self.assertEqual(request.call_count, 3)
        self.assertIn("Olá [PLACEHOLDER_0]\n\nAdeus", output_path_for(self.path).read_text(encoding="utf-8-sig"))
        self.assertIn("lotes refeitos individualmente: 1", result.message)

    def test_parallel_requests_preserve_order_and_reuse_duplicates(self) -> None:
        self.path.write_text("=== ARQUIVO_000 ===\nAlpha\n\nBeta\n\nAlpha\n", encoding="utf-8")
        barrier = threading.Barrier(2)
        def translate(text, timeout):
            barrier.wait(timeout=3)
            if text == "Alpha":
                time.sleep(0.05)
            return {"Alpha": "Primeiro", "Beta": "Segundo"}[text]
        with patch("translator_core.unofficial_translate._request_translation", side_effect=translate) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=2, batch_size=1))
        self.assertTrue(result.success, result.message)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(output_path_for(self.path).read_text(encoding="utf-8-sig"), "=== ARQUIVO_000 ===\nPrimeiro\n\nSegundo\n\nPrimeiro\n")

    def test_reused_protected_text_restores_each_original_variable(self) -> None:
        from translator_core.orchestrator import exportar, importar
        project = Path(self.tmp.name) / "game_project"
        script = project / "game" / "tl" / "portuguese" / "script.rpy"
        script.parent.mkdir(parents=True)
        script.write_text('# e "Hello [player]"\ne "Hello [player]"\n# e "Hello [friend]"\ne "Hello [friend]"\n', encoding="utf-8")
        workspace = Path(self.tmp.name) / "workspace"
        with patch.dict(os.environ, {"INTERFACE_TRADUTORES_MEMORY_DIR": str(Path(self.tmp.name) / "memory")}):
            self.assertTrue(exportar("renpy", project, workspace).success)
            source = workspace / "renpy" / "all_translations.txt"
            with patch("translator_core.unofficial_translate._request_translation", side_effect=lambda text, timeout: text.replace("Hello", "Olá")) as request:
                result = translate_renpy_unofficial(UnofficialTranslateConfig(source))
            self.assertTrue(result.success, result.message)
            self.assertEqual(request.call_count, 1)
            result = importar("renpy", project, workspace, output_path_for(source), criar_backup=False)
            self.assertTrue(result.success, result.message)
        content = script.read_text(encoding="utf-8-sig")
        self.assertIn('e "Olá [player]"', content)
        self.assertIn('e "Olá [friend]"', content)
