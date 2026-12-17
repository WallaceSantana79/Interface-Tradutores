from __future__ import annotations

import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .argos_translate import BATCH_SIZE, _check_cancel, _translate_batch, _validated
from .models import JobResult
from .unofficial_translate import (
    CHROME_LOCAL, TranslationCancelled, _CheckpointConflict, _Progress,
    _checkpoint_conflict, checkpoint_path_for,
)


@dataclass(frozen=True)
class ChromeTranslateConfig:
    input_path: Path
    profile_path: Path
    cancel_event: threading.Event | None = None
    progress_callback: Callable[[int, int], None] | None = None
    setup_callback: Callable[[int], None] | None = None
    source_scope: str = ""


class _FragmentCache:
    def __init__(self, translate: Callable[[list[str]], list[str]], capacity: int = 4096) -> None:
        self.translate = translate
        self.capacity = capacity
        self.cache: OrderedDict[str, str] = OrderedDict()
        self.reused = 0

    def __call__(self, texts: list[str]) -> list[str]:
        results = {}
        missing = {}
        for text in texts:
            if text in self.cache:
                results[text] = self.cache[text]
                self.cache.move_to_end(text)
            else:
                missing[text] = None
        if missing:
            for text, result in zip(missing, self.translate(list(missing)), strict=True):
                results[text] = result
                if _validated(text, result):
                    self.cache[text] = result
                    if len(self.cache) > self.capacity:
                        self.cache.popitem(last=False)
        self.reused += len(texts) - len(missing)
        return [results[text] for text in texts]


@contextmanager
def _chrome_session(config: ChromeTranslateConfig) -> Iterator[Callable[[list[str]], list[str]]]:
    try:
        from playwright.sync_api import Error, TimeoutError as BrowserTimeout, sync_playwright
    except ImportError as exc:
        raise RuntimeError("Instale o pacote playwright ou use o executável atualizado.") from exc

    with tempfile.TemporaryDirectory(prefix="interface-tradutores-chrome-") as folder, sync_playwright() as playwright:
        page_path = Path(folder) / "translator.html"
        page_path.write_text('<!doctype html><meta charset="utf-8"><button>Start</button>', encoding="ascii")
        config.profile_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            context = playwright.chromium.launch_persistent_context(
                str(config.profile_path.resolve()), channel="chrome", headless=True,
                timeout=20_000, service_workers="block",
                ignore_default_args=["--disable-background-networking", "--disable-component-update"],
                args=["--disable-sync", "--disable-extensions"],
            )
        except Error as exc:
            raise RuntimeError("Não foi possível abrir o Chrome. Confira se ele está instalado, atualizado e se outro teste do app não está usando o perfil de tradução.") from exc
        try:
            # The local page cannot send requests. Chrome itself can fetch model files.
            context.route("**/*", lambda route: route.continue_() if route.request.url == page_path.as_uri() else route.abort())
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(page_path.as_uri(), timeout=10_000)
            if not page.evaluate("typeof Translator !== 'undefined'"):
                raise RuntimeError("A API Translator não está disponível neste Chrome. Atualize o navegador e verifique as políticas dele.")
            page.evaluate("""() => {
                document.querySelector("button").addEventListener("click", async () => {
                    try {
                        window.translator = await Translator.create({
                            sourceLanguage: "en", targetLanguage: "pt",
                            monitor(monitor) {
                                monitor.addEventListener("downloadprogress", event => {
                                    window.modelProgress = Math.floor(100 * event.loaded);
                                });
                            }
                        });
                        window.setup = {ready: true};
                    } catch (error) {
                        window.setup = {error: String(error)};
                    }
                });
            }""")
            page.get_by_role("button").click(timeout=5_000)
            deadline = time.monotonic() + 180
            previous = None
            while True:
                _check_cancel(config.cancel_event)
                try:
                    page.wait_for_function("window.setup !== undefined", timeout=500)
                    status = page.evaluate("window.setup")
                    if not status.get("ready"):
                        raise RuntimeError(f"O Chrome não conseguiu iniciar o tradutor inglês → português: {status.get('error')}")
                    break
                except BrowserTimeout:
                    percent = page.evaluate("window.modelProgress ?? -1")
                    if config.setup_callback and percent != previous:
                        config.setup_callback(percent)
                    previous = percent
                    if time.monotonic() >= deadline:
                        raise RuntimeError("O Chrome não terminou de preparar o modelo em 3 minutos. Confira a conexão e tente novamente.")

            def translate(texts: list[str]) -> list[str]:
                _check_cancel(config.cancel_event)
                return page.evaluate("""async texts => {
                    const results = [];
                    for (const text of texts) {
                        const controller = new AbortController();
                        const timeout = setTimeout(() => controller.abort(), 6000);
                        try {
                            results.push(await window.translator.translate(text, {signal: controller.signal}));
                        } catch (error) {
                            if (!["AbortError", "QuotaExceededError"].includes(error.name)) throw error;
                            results.push("");
                        } finally {
                            clearTimeout(timeout);
                        }
                    }
                    return results;
                }""", texts)

            yield translate
        except Error as exc:
            raise RuntimeError(f"O Chrome interrompeu a tradução local: {exc}") from exc
        finally:
            context.close()


def translate_renpy_chrome(config: ChromeTranslateConfig) -> JobResult:
    source = Path(config.input_path)
    checkpoint = checkpoint_path_for(source, CHROME_LOCAL)
    state = None
    started = last_write = time.monotonic()
    setup_seconds = 0.0
    translation_seconds = 0.0
    fragments = None
    recovered = 0

    def elapsed() -> float:
        return state.elapsed + time.monotonic() - started

    def save() -> None:
        nonlocal last_write
        state.assert_current()
        state.save(elapsed())
        last_write = time.monotonic()

    def report() -> None:
        if config.progress_callback:
            config.progress_callback(state.completed_occurrences, state.occurrences.total())

    def details() -> dict:
        return {
            "elapsed_seconds": elapsed(), "setup_seconds": setup_seconds,
            "translation_seconds": translation_seconds,
            "validated": state.completed_occurrences,
            "pending": state.occurrences.total() - state.completed_occurrences,
            "recovered": recovered,
            "reused_fragments": fragments.reused if fragments is not None else 0,
        }

    def incomplete(message: str, *, force_save: bool = False) -> JobResult:
        if state is None:
            return JobResult(False, message)
        if state.completed or force_save:
            try:
                save()
            except (OSError, ValueError) as exc:
                message += f"\nNão foi possível atualizar o progresso: {exc}"
            else:
                message += f"\nProgresso salvo em: {checkpoint}"
        message += f"\nTempo ativo acumulado: {elapsed():.1f} s."
        return JobResult(False, message, report=details())

    try:
        state = _Progress.load(source, config.source_scope, CHROME_LOCAL)
        _check_cancel(config.cancel_event)
        pending = state.pending()
        if pending:
            report()
            before_setup = time.monotonic()
            with _chrome_session(config) as translate:
                before_translation = time.monotonic()
                setup_seconds = before_translation - before_setup
                fragments = _FragmentCache(translate)
                try:
                    for start in range(0, len(pending), BATCH_SIZE):
                        results, count = _translate_batch(
                            pending[start:start + BATCH_SIZE], translate, translate_fragments=fragments,
                            protect_placeholder_boundaries=False,
                        )
                        recovered += count
                        for text, result in results.items():
                            state.record(text, result)
                        if time.monotonic() - last_write >= 5:
                            save()
                        _check_cancel(config.cancel_event)
                        report()
                finally:
                    translation_seconds = time.monotonic() - before_translation
        _check_cancel(config.cancel_event)
        missing = state.occurrences.total() - state.completed_occurrences
        if missing:
            return incomplete(f"O Chrome não validou {missing} fala(s). Use «Exportar pendências» para resolvê-las.", force_save=True)
        output = state.finish()
        return JobResult(
            True, f"Tradução Chrome concluída: {output}\nTempo ativo total: {elapsed():.1f} s. "
            f"Preparação nesta execução: {setup_seconds:.1f} s; tradução e validação: {translation_seconds:.1f} s. "
            f"Falas recuperadas por trechos: {recovered}; traduções de trechos reaproveitadas: {fragments.reused if fragments is not None else 0}.",
            warnings=["Revise o resultado antes de importar: a validação não verifica o sentido da tradução."],
            generated_files=[str(output)], report=details(),
        )
    except _CheckpointConflict as exc:
        return _checkpoint_conflict(checkpoint, str(exc))
    except TranslationCancelled:
        return incomplete("Tradução Chrome cancelada.")
    except (OSError, RuntimeError, ValueError) as exc:
        return incomplete(f"Falha na tradução Chrome: {exc}")
