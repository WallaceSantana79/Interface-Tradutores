from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from translator_core.chrome_translate import ChromeTranslateConfig, _FragmentCache, translate_renpy_chrome
from translator_core.unofficial_translate import (
    CHROME_LOCAL, checkpoint_path_for, export_pending_renpy, import_pending_renpy, output_path_for,
)


class ChromeTranslateTests(unittest.TestCase):
    def setUp(self):
        base = Path.cwd() / ".tmp_tests"
        base.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "all_translations.txt"
        self.original = "=== ARQUIVO_000 ===\r\nHello [PLACEHOLDER_0]!\r\n\r\nGoodbye.\r\n"
        self.source.write_bytes(self.original.encode("utf-8"))
        self.config = ChromeTranslateConfig(self.source, self.root / "profile", threading.Event())

    def test_preserves_google_progress_and_reports_structurally_valid_output(self):
        google = checkpoint_path_for(self.source)
        google.write_text("keep", encoding="ascii")

        @contextmanager
        def session(config):
            yield lambda texts: ["Olá [PLACEHOLDER_0]!", "Adeus."]

        with patch("translator_core.chrome_translate._chrome_session", session):
            result = translate_renpy_chrome(self.config)
        self.assertTrue(result.success, result.message)
        self.assertEqual(result.report["validated"], 2)
        self.assertEqual(result.report["pending"], 0)
        output = output_path_for(self.source, CHROME_LOCAL)
        self.assertEqual(output.read_bytes().decode("utf-8-sig"), self.original.replace("Hello", "Olá").replace("Goodbye.", "Adeus."))
        self.assertEqual(google.read_text(encoding="ascii"), "keep")
        self.assertFalse(checkpoint_path_for(self.source, CHROME_LOCAL).exists())

    def test_unvalidated_dialogue_can_be_completed_manually(self):
        @contextmanager
        def session(config):
            yield lambda texts: ["Olá [PLACEHOLDER_0]!", ""]

        with patch("translator_core.chrome_translate._chrome_session", session):
            result = translate_renpy_chrome(self.config)
        self.assertFalse(result.success)
        self.assertEqual(result.report["pending"], 1)
        self.assertIn("Tempo ativo", result.message)
        self.assertFalse(output_path_for(self.source, CHROME_LOCAL).exists())
        result = export_pending_renpy(self.source, provider=CHROME_LOCAL)
        self.assertTrue(result.success, result.message)
        translated = Path(result.generated_files[0])
        text = translated.read_text(encoding="utf-8-sig")
        translated.write_text(text.replace("Goodbye.", "Adeus."), encoding="utf-8")
        result = import_pending_renpy(self.source, translated, provider=CHROME_LOCAL)
        self.assertTrue(result.success, result.message)
        self.assertIn("Adeus.", output_path_for(self.source, CHROME_LOCAL).read_text(encoding="utf-8-sig"))

    def test_cancel_checkpoints_the_batch(self):
        @contextmanager
        def session(config):
            def translate(texts):
                config.cancel_event.set()
                return ["Olá [PLACEHOLDER_0]!", "Adeus."]
            yield translate

        with patch("translator_core.chrome_translate._chrome_session", session):
            cancelled = translate_renpy_chrome(self.config)
        self.assertFalse(cancelled.success)
        self.assertTrue(checkpoint_path_for(self.source, CHROME_LOCAL).exists())
        self.config.cancel_event.clear()
        with patch("translator_core.chrome_translate._chrome_session") as browser:
            result = translate_renpy_chrome(self.config)
            browser.assert_not_called()
        self.assertTrue(result.success, result.message)

    def test_fragment_cache_reuses_valid_exact_text_but_does_not_store_failures(self):
        from unittest.mock import Mock

        translate = Mock(side_effect=[["Olá", ""], ["Tente novamente"]])
        cache = _FragmentCache(translate)
        self.assertEqual(cache(["Hello", "Hello", "Try again"]), ["Olá", "Olá", ""])
        self.assertEqual(cache(["Hello", "Try again"]), ["Olá", "Tente novamente"])
        self.assertEqual([call.args[0] for call in translate.call_args_list], [["Hello", "Try again"], ["Try again"]])
        self.assertEqual(cache.reused, 2)

    def test_fragment_reuse_across_batches_preserves_markers_and_spacing(self):
        self.source.write_text(
            "=== ARQUIVO_000 ===\nHello [PLACEHOLDER_0]!\n\nHello [PLACEHOLDER_1]?\n",
            encoding="utf-8",
        )
        requests = []

        @contextmanager
        def session(config):
            def translate(texts):
                requests.extend(texts)
                return ["Olá." if text == "Hello" else "Olá" for text in texts]
            yield translate

        with patch("translator_core.chrome_translate._chrome_session", session), patch("translator_core.chrome_translate.BATCH_SIZE", 1):
            result = translate_renpy_chrome(self.config)
        self.assertTrue(result.success, result.message)
        self.assertEqual(requests, ["Hello [PLACEHOLDER_0]!", "Hello", "Hello [PLACEHOLDER_1]?"])
        self.assertEqual(result.report["reused_fragments"], 1)
        self.assertEqual(result.report["recovered"], 2)
        output = output_path_for(self.source, CHROME_LOCAL).read_text(encoding="utf-8-sig")
        self.assertEqual(output, "=== ARQUIVO_000 ===\nOlá [PLACEHOLDER_0]!\n\nOlá [PLACEHOLDER_1]?\n")
