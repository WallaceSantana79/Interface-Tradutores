from __future__ import annotations

import json
import hashlib
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from translator_core.unofficial_translate import (
    UnofficialTranslateConfig,
    checkpoint_path_for,
    export_pending_renpy,
    import_pending_renpy,
    output_path_for,
    translate_renpy_unofficial,
)


class UnofficialTranslateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(dir=Path.cwd() / ".tmp_tests")
        self.path = Path(self.tmp.name) / "all_translations.txt"
        self.path.write_text("=== ARQUIVO_000 ===\nHello [PLACEHOLDER_0]\n\nGoodbye\n\n", encoding="utf-8-sig")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_rate_limit_preserves_later_batch_and_only_retries_pending(self) -> None:
        self.path.write_text("=== ARQUIVO_000 ===\nAlpha\n\nBeta\n\nGamma\n", encoding="utf-8")
        beta_started = threading.Event()
        calls: list[str] = []
        workers: list[int] = []
        failure = urllib.error.HTTPError("url", 429, "limit", {"Retry-After": "90"}, None)

        def translate(text, timeout):
            calls.append(text)
            if text == "Alpha" and calls.count("Alpha") == 1:
                if not beta_started.wait(2):
                    raise AssertionError("Beta never started")
                raise failure
            if text == "Beta":
                beta_started.set()
            return {"Alpha": "Primeiro", "Beta": "Segundo", "Gamma": "Terceiro"}[text]

        from translator_core.unofficial_translate import _run_batches

        def run_batches(state, config, concurrency, interval, *args):
            workers.append(concurrency)
            return _run_batches(state, config, concurrency, interval, *args)

        def paused(seconds, config):
            self.assertEqual(seconds, 90)
            saved = json.loads(checkpoint_path_for(self.path).read_text(encoding="utf-8"))
            self.assertEqual(saved["completed"]["3"], "Segundo")
            self.assertNotIn("1", saved["completed"])

        with patch("translator_core.unofficial_translate._request_translation", side_effect=translate), patch("translator_core.unofficial_translate._wait_for_rate_limit", side_effect=paused) as wait_limit, patch("translator_core.unofficial_translate._run_batches", side_effect=run_batches), patch("translator_core.unofficial_translate.RequestPacer.wait"):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=2, batch_size=1, rate_limit_retries=2))
        self.assertTrue(result.success, result.message)
        self.assertEqual(workers, [2, 1])
        self.assertEqual(calls.count("Beta"), 1)
        self.assertEqual(calls.count("Alpha"), 2)
        self.assertEqual(calls.count("Gamma"), 1)
        wait_limit.assert_called_once()
        self.assertEqual(output_path_for(self.path).read_text(encoding="utf-8-sig"), "=== ARQUIVO_000 ===\nPrimeiro\n\nSegundo\n\nTerceiro\n")

    def test_cancelled_rate_limit_wait_is_not_bypassed_on_restart(self) -> None:
        cancel = threading.Event()
        def pause(seconds):
            self.assertEqual(seconds, 60)
            cancel.set()

        failure = urllib.error.HTTPError("url", 429, "limit", {}, None)
        with patch("translator_core.unofficial_translate._request_translation", side_effect=failure) as request:
            stopped = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, cancel, rate_limit_retries=2, pause_callback=pause))
            self.assertIn("cancelada", stopped.message)
            request.assert_called_once()
        cancel.clear()
        with patch("translator_core.unofficial_translate._request_translation") as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        request.assert_not_called()
        self.assertEqual(result.report["kind"], "rate_limited")

    def test_bounded_rate_limit_retries_and_long_retry_after(self) -> None:
        config = UnofficialTranslateConfig(self.path, rate_limit_retries=2)
        limit = urllib.error.HTTPError("url", 429, "limit", {}, None)
        with patch("translator_core.unofficial_translate._request_translation", side_effect=limit) as request, patch("translator_core.unofficial_translate._wait_for_rate_limit") as stop, patch("translator_core.unofficial_translate.RequestPacer.wait"):
            result = translate_renpy_unofficial(config)
        self.assertFalse(result.success)
        self.assertEqual([call.args[0] for call in stop.call_args_list], [60, 120])
        self.assertEqual(request.call_count, 3)
        self.assertEqual(result.report["retry_after_seconds"], 240)
        checkpoint_path_for(self.path).unlink()
        long_limit = urllib.error.HTTPError("url", 429, "limit", {"Retry-After": "3600"}, None)
        with patch("translator_core.unofficial_translate._request_translation", side_effect=long_limit) as request, patch("translator_core.unofficial_translate._wait_for_rate_limit") as stop:
            result = translate_renpy_unofficial(config)
        request.assert_called_once()
        stop.assert_not_called()
        self.assertEqual(result.report["retry_after_seconds"], 3600)

    def test_partial_batch_is_saved_when_a_later_line_hits_rate_limit(self) -> None:
        limit = urllib.error.HTTPError("url", 429, "limit", {}, None)
        with patch("translator_core.unofficial_translate._request_translation", side_effect=["marcadores inválidos", "Olá [PLACEHOLDER_0]", limit]):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        saved = json.loads(checkpoint_path_for(self.path).read_text(encoding="utf-8"))
        self.assertEqual(saved["completed"], {"1": "Olá [PLACEHOLDER_0]"})

    def test_manual_round_trip_validates_ids_tokens_and_preserves_source(self) -> None:
        self.path.write_bytes("=== ARQUIVO_000 ===\r\nHello [PLACEHOLDER_0]\r\n\r\nGoodbye\r\n\r\nWait [PLACEHOLDER_0]\r\n\r\nGoodbye\r\n".encode())
        original = self.path.read_bytes()
        limit = urllib.error.HTTPError("url", 429, "limit", {}, None)
        config = UnofficialTranslateConfig(self.path, batch_size=1, max_workers=1, source_scope="example")
        with patch("translator_core.unofficial_translate._request_translation", side_effect=["Olá [PLACEHOLDER_0]", limit]):
            stopped = translate_renpy_unofficial(config)
        self.assertFalse(stopped.success)
        exported = export_pending_renpy(self.path, scope="example")
        self.assertTrue(exported.success, exported.message)
        pending_path = Path(exported.generated_files[0])
        pending = pending_path.read_text(encoding="utf-8-sig")
        unrelated = self.path.with_name(self.path.stem + ".pendencias-unrelated.txt")
        unrelated.write_text("Keep", encoding="utf-8")
        self.assertNotIn("Hello", pending)
        self.assertEqual(pending.count("Goodbye"), 1)
        first, second = pending.strip().split("\n\n")
        translated = self.path.with_name("manual.pt.txt")
        output = output_path_for(self.path)
        output.write_text("resultado antigo", encoding="utf-8")
        checkpoint = checkpoint_path_for(self.path)
        saved = checkpoint.read_bytes()
        for invalid in (first, pending.replace("[PLACEHOLDER_0]", ""), pending + first, pending.replace("ARQUIVO", "FILE"), first + "\nOutra linha\n\n" + second):
            translated.write_text(invalid, encoding="utf-8")
            result = import_pending_renpy(self.path, translated, scope="example")
            self.assertFalse(result.success)
            self.assertTrue(pending_path.is_file())
            self.assertEqual(output.read_text(encoding="utf-8"), "resultado antigo")
            self.assertEqual(checkpoint.read_bytes(), saved)
        translated.write_text(second.replace("Wait", "Espere") + "\n\n" + first.replace("Goodbye", "Adeus"), encoding="utf-8-sig")
        result = import_pending_renpy(self.path, translated, scope="example")
        self.assertTrue(result.success, result.message)
        self.assertFalse(pending_path.exists())
        self.assertTrue(unrelated.is_file())
        self.assertTrue(translated.is_file())
        self.assertEqual(output.read_bytes().decode("utf-8-sig"), "=== ARQUIVO_000 ===\r\nOlá [PLACEHOLDER_0]\r\n\r\nAdeus\r\n\r\nEspere [PLACEHOLDER_0]\r\n\r\nAdeus\r\n")
        self.assertFalse(checkpoint.exists())
        self.assertEqual(self.path.read_bytes(), original)

    def test_pending_rejects_previous_export_and_changed_plan_or_project(self) -> None:
        plan = self.path.parent / "renpy_export_plan.json"
        plan.write_text('{"game_key":"demo","created_at":"first"}', encoding="utf-8")
        first = export_pending_renpy(self.path, scope="project-a")
        self.assertTrue(first.success, first.message)
        plan.write_text('{"created_at":"second","game_key":"demo"}', encoding="utf-8")
        second = export_pending_renpy(self.path, scope="project-a")
        self.assertTrue(second.success, second.message)
        self.assertFalse(import_pending_renpy(self.path, Path(first.generated_files[0]), scope="project-a").success)
        self.assertFalse(export_pending_renpy(self.path, scope="project-b").success)
        plan.write_text('{"game_key":"different"}', encoding="utf-8")
        result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, source_scope="project-a"))
        self.assertEqual(result.report["kind"], "checkpoint_conflict")
        self.assertIn("plano de exportação", result.message)

    def test_preserves_headers_placeholders_and_line_breaks(self) -> None:
        with patch("translator_core.unofficial_translate._request_translation", side_effect=lambda text, timeout: text.replace("Hello", "Olá").replace("Goodbye", "Adeus")):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertTrue(result.success, result.message)
        self.assertEqual(output_path_for(self.path).read_text(encoding="utf-8-sig"), "=== ARQUIVO_000 ===\nOlá [PLACEHOLDER_0]\n\nAdeus\n\n")
        self.assertIn("Hello", self.path.read_text(encoding="utf-8-sig"))

    def test_rate_limit_stops_requests_and_saves_checkpoint(self) -> None:
        failure = urllib.error.HTTPError("url", 429, "limit", {}, None)
        with patch("translator_core.unofficial_translate._request_translation", side_effect=failure) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=1))
        self.assertFalse(result.success)
        self.assertIn("HTTP 429", result.message)
        request.assert_called_once()
        checkpoint = output_path_for(self.path).with_suffix(".txt.checkpoint.json")
        self.assertEqual(json.loads(checkpoint.read_text(encoding="utf-8"))["provider"], "google-unofficial")

    def test_transient_network_failure_is_retried_with_backoff(self) -> None:
        from translator_core.unofficial_translate import _translate_batch
        attempts = []
        delays = []
        def request(text, timeout):
            attempts.append(text)
            if len(attempts) == 1:
                raise urllib.error.URLError("falha temporária")
            return "Olá"
        with patch("translator_core.unofficial_translate._request_translation", side_effect=request), patch("translator_core.unofficial_translate.time", SimpleNamespace(sleep=delays.append)):
            result, count, _, _ = _translate_batch(["Hello"], 10, None)
        self.assertEqual(result, {"Hello": "Olá"})
        self.assertEqual(count, 2)
        self.assertEqual(delays, [1.0])

    def test_server_retry_after_is_not_ignored_for_503(self) -> None:
        from translator_core.unofficial_translate import _translate_batch
        failure = urllib.error.HTTPError("url", 503, "unavailable", {"Retry-After": "120"}, None)
        with patch("translator_core.unofficial_translate._request_translation", side_effect=failure) as request:
            with self.assertRaises(urllib.error.HTTPError):
                _translate_batch(["Hello"], 10, None)
        self.assertEqual(request.call_count, 1)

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

    def test_elapsed_time_accumulates_only_active_runs(self) -> None:
        clock = [100.0]
        fake_time = SimpleNamespace(monotonic=lambda: clock[0])
        cancel = threading.Event()
        def first(text, timeout):
            clock[0] += 7.0
            cancel.set()
            return text.replace("Hello", "Olá")
        with patch("translator_core.unofficial_translate.time", fake_time), patch("translator_core.unofficial_translate._request_translation", side_effect=first):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, cancel, max_workers=1, batch_size=1))
        self.assertFalse(result.success)
        checkpoint = output_path_for(self.path).with_suffix(".txt.checkpoint.json")
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        self.assertEqual(saved["elapsed_seconds"], 7.0)
        self.assertFalse(saved["previous_time_unknown"])
        cancel.clear()
        clock[0] = 1000.0
        def second(text, timeout):
            clock[0] += 5.0
            return "Adeus"
        with patch("translator_core.unofficial_translate.time", fake_time), patch("translator_core.unofficial_translate._request_translation", side_effect=second):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, cancel, max_workers=1, batch_size=1))
        self.assertTrue(result.success, result.message)
        self.assertIn("Tempo ativo total: 12.0 s", result.message)

    def test_old_checkpoint_reports_previous_time_as_unknown(self) -> None:
        checkpoint = output_path_for(self.path).with_suffix(".txt.checkpoint.json")
        source = self.path.read_bytes()
        first_line = source.decode("utf-8-sig").splitlines(keepends=True)[0]
        checkpoint.write_text(json.dumps({"source_sha256": hashlib.sha256(source).hexdigest(), "provider": "google-unofficial", "lines": [first_line]}), encoding="utf-8")
        with patch("translator_core.unofficial_translate._request_translation", side_effect=lambda text, timeout: text.replace("Hello", "Olá").replace("Goodbye", "Adeus")):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertTrue(result.success, result.message)
        self.assertIn("tempo anterior não disponível", result.message)

    def test_elapsed_time_is_checkpointed_while_waiting(self) -> None:
        from concurrent.futures import wait as real_wait
        from translator_core.unofficial_translate import _write_atomic
        clock = [100.0]
        saved_times = []
        def capture_write(path, text, encoding="utf-8"):
            if path.name.endswith(".checkpoint.json"):
                saved_times.append(json.loads(text)["elapsed_seconds"])
            _write_atomic(path, text, encoding)
        def simulated_wait(futures, timeout, return_when):
            clock[0] += 6.0
            return real_wait(futures, timeout=2, return_when=return_when)
        with patch("translator_core.unofficial_translate.time", SimpleNamespace(monotonic=lambda: clock[0])), patch("translator_core.unofficial_translate.wait", side_effect=simulated_wait), patch("translator_core.unofficial_translate._write_atomic", side_effect=capture_write), patch("translator_core.unofficial_translate._request_translation", side_effect=lambda text, timeout: text.replace("Hello", "Olá").replace("Goodbye", "Adeus")):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=1, batch_size=1))
        self.assertTrue(result.success, result.message)
        self.assertTrue(saved_times)
        self.assertGreaterEqual(saved_times[0], 6.0)

    def test_changed_placeholder_does_not_overwrite_previous_translation(self) -> None:
        output = output_path_for(self.path)
        output.write_text("arquivo anterior", encoding="utf-8")
        def invalid(text, timeout):
            return "Olá sem marcador" if "PLACEHOLDER" in text else "=== ARQUIVO_999 ==="
        with patch("translator_core.unofficial_translate._request_translation", side_effect=invalid):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        self.assertIn("linha 2 do TXT", result.message)
        self.assertEqual(output.read_text(encoding="utf-8"), "arquivo anterior")

    def test_recovers_altered_tokens_using_separately_translated_fragments(self) -> None:
        self.path.write_text('=== ARQUIVO_000 ===\nHello [PLACEHOLDER_0]\\nWelcome [PLACEHOLDER_1]!\n', encoding="utf-8")
        def translate(text, timeout):
            if "PLACEHOLDER" in text:
                return "Olá, códigos foram alterados"
            return text.replace("Hello", "Olá").replace("Welcome", "Bem-vindo")
        with patch("translator_core.unofficial_translate._request_translation", side_effect=translate) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertTrue(result.success, result.message)
        self.assertGreater(request.call_count, 1)
        self.assertIn('Olá [PLACEHOLDER_0]\\nBem-vindo [PLACEHOLDER_1]!', output_path_for(self.path).read_text(encoding="utf-8-sig"))
        self.assertIn("falas recuperadas por trechos: 1", result.message)

    def test_single_line_newline_from_service_is_normalized(self) -> None:
        self.path.write_text("=== ARQUIVO_000 ===\nHello there\n", encoding="utf-8")
        with patch("translator_core.unofficial_translate._request_translation", return_value="Olá\nmundo"):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertTrue(result.success, result.message)
        self.assertIn("Olá mundo\n", output_path_for(self.path).read_text(encoding="utf-8-sig"))

    def test_resume_after_unrecoverable_fragment_keeps_checkpoint(self) -> None:
        self.path.write_text("=== ARQUIVO_000 ===\nHello [PLACEHOLDER_0]\n", encoding="utf-8")
        with patch("translator_core.unofficial_translate._request_translation", side_effect=lambda text, timeout: "sem código" if "PLACEHOLDER" in text else "=== ARQUIVO_999 ==="):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=1))
        self.assertFalse(result.success)
        checkpoint = output_path_for(self.path).with_suffix(".txt.checkpoint.json")
        self.assertTrue(checkpoint.exists())
        with patch("translator_core.unofficial_translate._request_translation", side_effect=lambda text, timeout: text.replace("Hello", "Olá")):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=1))
        self.assertTrue(result.success, result.message)
        self.assertIn("Olá [PLACEHOLDER_0]", output_path_for(self.path).read_text(encoding="utf-8-sig"))
        self.assertFalse(checkpoint.exists())

    def test_rejects_injected_header(self) -> None:
        self.path.write_text("=== ARQUIVO_000 ===\nHello there\n", encoding="utf-8")
        with patch("translator_core.unofficial_translate._request_translation", return_value="=== ARQUIVO_999 ==="):
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        self.assertFalse(output_path_for(self.path).exists())

    def test_rate_limit_saves_progress_and_invalid_checkpoint_is_not_overwritten(self) -> None:
        checkpoint = output_path_for(self.path).with_suffix(".txt.checkpoint.json")
        with patch("translator_core.unofficial_translate._request_translation", side_effect=urllib.error.HTTPError("url", 429, "limit", {}, None)) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        self.assertEqual(request.call_count, 1)
        self.assertTrue(checkpoint.exists())
        self.assertIn("HTTP 429", result.message)
        self.assertIn("Aguarde", result.message)
        checkpoint.write_text("{invalido", encoding="utf-8")
        result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path))
        self.assertFalse(result.success)
        self.assertEqual(result.report["kind"], "checkpoint_conflict")
        self.assertEqual(checkpoint.read_text(encoding="utf-8"), "{invalido")

    def test_rate_limit_reports_retry_after_and_keeps_checkpoint(self) -> None:
        failure = urllib.error.HTTPError("url", 429, "limit", {"Retry-After": "90"}, None)
        with patch("translator_core.unofficial_translate._request_translation", side_effect=failure) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=1, minimum_request_interval=1.0))
        self.assertFalse(result.success)
        self.assertIn("90 segundo", result.message)
        self.assertIn("ritmo econômico", result.message)
        self.assertEqual(request.call_count, 1)
        checkpoint = output_path_for(self.path).with_suffix(".txt.checkpoint.json")
        self.assertTrue(checkpoint.is_file())
        self.assertEqual(json.loads(checkpoint.read_text(encoding="utf-8"))["source_sha256"], hashlib.sha256(self.path.read_bytes()).hexdigest())

    def test_economical_pacer_is_called_for_every_request(self) -> None:
        self.path.write_text("=== ARQUIVO_000 ===\nHello [PLACEHOLDER_0]\n\nGoodbye\n", encoding="utf-8")
        def translate(text, timeout):
            if "ZXQ" in text:
                return "marcadores alterados"
            return text.replace("Hello", "Olá").replace("Goodbye", "Adeus")
        with patch("translator_core.unofficial_translate.RequestPacer.wait") as paced, patch("translator_core.unofficial_translate._request_translation", side_effect=translate) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=1, minimum_request_interval=1.0))
        self.assertTrue(result.success, result.message)
        self.assertEqual(paced.call_count, request.call_count)
        self.assertEqual(request.call_count, 3)

    def test_pacer_respects_cancellation(self) -> None:
        from translator_core.unofficial_translate import RequestPacer
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            RequestPacer(1.0, cancel).wait()

    def test_pacer_spaces_requests(self) -> None:
        from translator_core.unofficial_translate import RequestPacer
        clock = [10.0]
        def advance(seconds):
            clock[0] += seconds
        with patch("translator_core.unofficial_translate.time", SimpleNamespace(monotonic=lambda: clock[0], sleep=advance)):
            pacer = RequestPacer(1.0, None)
            pacer.wait()
            first = clock[0]
            pacer.wait()
        self.assertGreaterEqual(clock[0] - first, 1.0)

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

    def test_valid_markers_allow_retry_of_only_invalid_dialogues(self) -> None:
        def translate(text, timeout):
            if "ZXQ" in text:
                return text.replace("Hello [PLACEHOLDER_0]", "Olá").replace("Goodbye", "Adeus no lote")
            self.assertEqual(text, "Hello [PLACEHOLDER_0]")
            return "Olá [PLACEHOLDER_0]"

        with patch("translator_core.unofficial_translate._request_translation", side_effect=translate) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=1))
        self.assertTrue(result.success, result.message)
        self.assertEqual(request.call_count, 2)
        self.assertIn("Olá [PLACEHOLDER_0]\n\nAdeus no lote", output_path_for(self.path).read_text(encoding="utf-8-sig"))
        self.assertIn("lotes com reenvio parcial: 1; reenvios individuais evitados: 1", result.message)

    def test_valid_dialogues_are_checkpointed_if_a_selective_retry_is_rate_limited(self) -> None:
        def translate(text, timeout):
            if "ZXQ" in text:
                return text.replace("Hello [PLACEHOLDER_0]", "Olá").replace("Goodbye", "Adeus no lote")
            raise urllib.error.HTTPError("url", 429, "limit", {}, None)

        with patch("translator_core.unofficial_translate._request_translation", side_effect=translate) as request:
            result = translate_renpy_unofficial(UnofficialTranslateConfig(self.path, max_workers=1))
        self.assertFalse(result.success)
        self.assertIn("HTTP 429", result.message)
        self.assertEqual(request.call_count, 2)
        self.assertFalse(output_path_for(self.path).exists())
        saved = json.loads(output_path_for(self.path).with_suffix(".txt.checkpoint.json").read_text(encoding="utf-8"))
        self.assertEqual(list(saved["completed"].values()), ["Adeus no lote"])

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
