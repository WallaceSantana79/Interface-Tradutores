from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.request
import zipfile
from collections import Counter, deque
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from .models import JobResult
from .renpy_core import _repair_translation_text
from .rpgm_core import TRANSLATIONS_FILENAME as RPGM_TRANSLATIONS_FILENAME
from .unofficial_translate import (
    ARGOS_LOCAL, GOOGLE_JSON, TOKEN_RE, TranslationCancelled, _CheckpointConflict,
    _Progress, _checkpoint_conflict, _validate_result, checkpoint_path_for,
)


MODEL_ID = "translate-en_pb-1_9"
MODEL_URL = f"https://argos-net.com/v1/{MODEL_ID}.argosmodel"
MODEL_SIZE = 66_179_201
MODEL_SHA256 = "1d1cd5e9540c6b38c258bed002a42d3b311b8a189acb74feaa311ef30d175c5b"
MODEL_FILES = ("sentencepiece.model", "model/config.json", "model/model.bin", "model/shared_vocabulary.json")
BATCH_SIZE = 16
TOKEN_LIMIT = 512
_PLACEHOLDER_BOUNDARY_RE = re.compile(r"(\[PLACEHOLDER_\d+\])([.!?,:;\u2026]+ *| +)(?=[^\W\d_])")
_FRAGMENT_PREFIX_RE = re.compile(r"^ *[.!?,:;\u2026]+ *")
_GLUED_PLACEHOLDER_RE = re.compile(r"(\[PLACEHOLDER_\d+\])(?=[^\W\d_])")


@dataclass(frozen=True)
class ArgosTranslateConfig:
    input_path: Path
    model_path: Path
    cancel_event: threading.Event | None = None
    progress_callback: Callable[[int, int], None] | None = None
    download_callback: Callable[[int, int], None] | None = None
    source_scope: str = ""
    reuse_google: bool = False
    allow_download: bool = False


def model_ready(folder: Path) -> bool:
    return all((folder / name).is_file() for name in MODEL_FILES)


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise TranslationCancelled()


def _worker_layout() -> tuple[int, int]:
    cpus = os.cpu_count() or 1
    if cpus >= 16:
        return 6, 2
    if cpus >= 8:
        return 2, 2
    return 1, min(4, cpus)


def _install_model(config: ArgosTranslateConfig) -> None:
    folder = config.model_path
    if folder.exists():
        raise ValueError(f"A pasta do modelo está incompleta. Mova-a para poder baixar novamente: {folder}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".argos-", dir=folder.parent) as tmp:
        archive = Path(tmp) / "model.zip"
        staging = Path(tmp) / MODEL_ID
        digest = hashlib.sha256()
        size = 0
        request = urllib.request.Request(MODEL_URL, headers={"User-Agent": "InterfaceTradutores/1.0"})
        with urllib.request.urlopen(request, timeout=30) as response, archive.open("wb") as stream:
            while True:
                _check_cancel(config.cancel_event)
                block = response.read(256 * 1024)
                if not block:
                    break
                size += len(block)
                if size > MODEL_SIZE:
                    raise ValueError("O pacote do modelo Argos excedeu o tamanho esperado.")
                digest.update(block)
                stream.write(block)
                if config.download_callback:
                    config.download_callback(size, MODEL_SIZE)
        if size != MODEL_SIZE or digest.hexdigest() != MODEL_SHA256:
            raise ValueError("O pacote do modelo Argos não passou na verificação de integridade.")
        with zipfile.ZipFile(archive) as package:
            for name in MODEL_FILES:
                _check_cancel(config.cancel_event)
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(f"{MODEL_ID}/{name}") as original, target.open("wb") as output:
                    shutil.copyfileobj(original, output)
        _check_cancel(config.cancel_event)
        if not model_ready(folder):
            staging.rename(folder)


def _make_translator(config: ArgosTranslateConfig) -> Callable[[list[str]], list[str]]:
    try:
        import ctranslate2
        import sentencepiece
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            "O runtime do Argos não está disponível. Use um build com Argos ou instale requirements-argos.txt."
        ) from exc
    if not model_ready(config.model_path):
        if not config.allow_download:
            raise ValueError("O modelo Argos não está instalado. Autorize o download inicial e tente novamente.")
        _install_model(config)
    _check_cancel(config.cancel_event)
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(config.model_path / "sentencepiece.model"))
    workers, threads = _worker_layout()
    engine = ctranslate2.Translator(
        str(config.model_path / "model"), device="cpu", compute_type="int8",
        inter_threads=workers, intra_threads=threads,
    )

    def translate(texts: list[str]) -> list[str]:
        _check_cancel(config.cancel_event)
        tokens = tokenizer.encode(texts, out_type=str)
        accepted = [(index, row) for index, row in enumerate(tokens) if len(row) <= TOKEN_LIMIT]
        results = [""] * len(texts)
        if accepted:
            output = engine.translate_batch(
                [row for _, row in accepted], max_batch_size=BATCH_SIZE, beam_size=4,
                max_input_length=TOKEN_LIMIT, max_decoding_length=TOKEN_LIMIT,
            )
            for (index, _), item in zip(accepted, output, strict=True):
                hypothesis = item.hypotheses[0]
                if len(hypothesis) < TOKEN_LIMIT:
                    # Legacy Argos models sometimes emit literal SentencePiece whitespace.
                    results[index] = tokenizer.decode(hypothesis).replace("\u2581", " ").strip()
        return results

    return translate


def _validated(source: str, result: str) -> bool:
    try:
        _validate_result(source, result)
    except ValueError:
        return False
    return True


def _keeps_placeholder_boundaries(source: str, result: str) -> bool:
    required = _PLACEHOLDER_BOUNDARY_RE.findall(source)
    if not required:
        return True
    glued = Counter(_GLUED_PLACEHOLDER_RE.findall(result)) - Counter(_GLUED_PLACEHOLDER_RE.findall(source))
    if any(token in glued for token, _ in required):
        return False
    punctuation = Counter((token, separator) for token, separator in required if separator.strip())
    return not (punctuation - Counter(_PLACEHOLDER_BOUNDARY_RE.findall(result)))


def _translate_batch(
    sources: list[str],
    translate: Callable[[list[str]], list[str]],
    *,
    translate_fragments: Callable[[list[str]], list[str]] | None = None,
    recovery_batch_size: int = BATCH_SIZE,
    protect_placeholder_boundaries: bool = True,
    repair_renpy_text: bool = False,
) -> tuple[dict[str, str], int]:
    valid = {}
    fragments = {}
    for source, target in zip(sources, translate(sources), strict=True):
        if repair_renpy_text:
            target = _repair_translation_text(source, target)
        if _validated(source, target) and (not protect_placeholder_boundaries or _keeps_placeholder_boundaries(source, target)):
            valid[source] = target
        elif TOKEN_RE.search(source):
            fragments[source] = re.split(f"({TOKEN_RE.pattern})", source)
    work = []
    for source, parts in fragments.items():
        for index, part in enumerate(parts):
            if TOKEN_RE.fullmatch(part) or not any(char.isalpha() for char in part):
                continue
            prefix = part[:len(part) - len(part.lstrip())]
            if protect_placeholder_boundaries and index and parts[index - 1].startswith("[PLACEHOLDER_"):
                # Leading punctuation can belong to the placeholder, not the next sentence.
                separator = _FRAGMENT_PREFIX_RE.match(part)
                if separator:
                    prefix = separator.group()
            body = part[len(prefix):].rstrip()
            trailing = part[len(part.rstrip()):]
            work.append((source, index, body, prefix, trailing))
    invalid = set()
    recover = translate_fragments or translate
    for start in range(0, len(work), recovery_batch_size):
        batch = work[start:start + recovery_batch_size]
        for (source, index, body, prefix, trailing), translated in zip(
            batch, recover([body for _, _, body, _, _ in batch]), strict=True,
        ):
            if not _validated(body, translated):
                invalid.add(source)
                continue
            if body[-1].isalnum():
                translated = translated.removesuffix(".")
            fragments[source][index] = prefix + translated + trailing
    recovered = 0
    for source, parts in fragments.items():
        target = "".join(parts)
        if source not in invalid and _validated(source, target):
            valid[source] = target
            recovered += 1
    return valid, recovered


def _translate_argos_batches(
    sources: list[str],
    translate: Callable[[list[str]], list[str]],
    cancel: threading.Event | None,
    *,
    repair_renpy_text: bool = False,
) -> Iterator[tuple[dict[str, str], int]]:
    workers, _ = _worker_layout()
    batches = (sources[start:start + BATCH_SIZE] for start in range(0, len(sources), BATCH_SIZE))
    run = partial(_translate_batch, translate=translate, repair_renpy_text=repair_renpy_text)
    if workers == 1:
        for batch in batches:
            _check_cancel(cancel)
            yield run(batch)
        return
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="argos") as pool:
        active = deque()

        def submit() -> None:
            if cancel is not None and cancel.is_set():
                return
            batch = next(batches, None)
            if batch is not None:
                active.append(pool.submit(run, batch))

        for _ in range(workers):
            submit()
        while active:
            yield active.popleft().result()
            submit()


def translate_renpy_argos(config: ArgosTranslateConfig) -> JobResult:
    source = config.input_path
    checkpoint = checkpoint_path_for(source, ARGOS_LOCAL)
    started = last_save = time.monotonic()
    state = None
    recovered = 0
    ui_labels = 0

    def elapsed() -> float:
        return state.elapsed + time.monotonic() - started

    def save_progress() -> None:
        nonlocal last_save
        state.assert_current()
        state.save(elapsed())
        last_save = time.monotonic()

    def failed(message: str) -> JobResult:
        if state is not None and state.completed:
            try:
                save_progress()
            except (OSError, ValueError) as exc:
                return JobResult(False, f"{message}\nNão foi possível atualizar o progresso: {exc}")
            message += f"\nProgresso Argos salvo em: {checkpoint}"
        if state is None:
            return JobResult(False, message)
        result = details()
        return JobResult(False, f"{message}\nTempo ativo acumulado: {result['elapsed_seconds']:.1f} s.", report=result)

    def details() -> dict:
        return {
            "elapsed_seconds": elapsed(), "validated": state.completed_occurrences,
            "pending": state.occurrences.total() - state.completed_occurrences, "recovered": recovered,
            "ui_labels": ui_labels,
        }

    try:
        state = _Progress.load(source, config.source_scope, ARGOS_LOCAL)
        _check_cancel(config.cancel_event)
        labels = state.argos_ui_labels()
        ui_labels = len(labels)
        # The checkpoint deduplicates by original text. Skip model work only when
        # every occurrence is a label; mixed dialogue/label results split at output.
        label_counts = Counter(state.lines[index].rstrip("\r\n") for index in labels)
        for text, count in label_counts.items():
            if count == state.occurrences[text]:
                state.record(text, state.validate(text, labels[state.first_line[text]]))
        google_count = 0
        if config.reuse_google:
            try:
                google = _Progress.load(source, config.source_scope, GOOGLE_JSON, require_scope=True)
            except _CheckpointConflict as exc:
                return JobResult(False, f"Não foi possível aproveitar o progresso do Google: {exc}. Desmarque a opção para usar só o Argos.")
            for text in state.pending():
                if text in google.completed:
                    state.record(text, google.completed[text])
                    google_count += state.occurrences[text]
        total = state.occurrences.total()

        def report() -> None:
            if config.progress_callback:
                config.progress_callback(state.completed_occurrences, total)

        report()
        pending = state.pending()
        if pending:
            translate = _make_translator(config)
            for results, count in _translate_argos_batches(
                pending, translate, config.cancel_event, repair_renpy_text=source.name != RPGM_TRANSLATIONS_FILENAME,
            ):
                recovered += count
                for text, result in results.items():
                    try:
                        state.record(text, state.validate(text, result))
                    except ValueError:
                        # Keep invalid lines pending instead of publishing an unimportable TXT.
                        continue
                if time.monotonic() - last_save >= 5:
                    save_progress()
                _check_cancel(config.cancel_event)
                report()
        _check_cancel(config.cancel_event)
        missing = total - state.completed_occurrences
        if missing:
            if not state.completed:
                save_progress()
                result = details()
                return JobResult(False, f"O Argos não validou {missing} fala(s). Use «Exportar pendências» para traduzi-las manualmente.\n"
                                 f"Tempo ativo acumulado: {result['elapsed_seconds']:.1f} s.", report=result)
            return failed(f"O Argos não validou {missing} fala(s). Use «Exportar pendências» para traduzi-las manualmente.")
        output = state.finish()
        return JobResult(
            True, f"Tradução Argos concluída: {output}\nTempo ativo total: {elapsed():.1f} s. "
            f"Falas recuperadas por trechos nesta execução: {recovered}; aproveitadas do Google: {google_count}."
            + (f" Textos de interface resolvidos sem o modelo: {ui_labels}." if ui_labels else ""),
            warnings=["Revise o resultado: a validação de códigos não verifica o sentido da tradução."],
            generated_files=[str(output)], report=details(),
        )
    except _CheckpointConflict as exc:
        return _checkpoint_conflict(checkpoint, str(exc))
    except TranslationCancelled:
        return failed("Tradução Argos cancelada.")
    except (OSError, RuntimeError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        return failed(f"Falha na tradução Argos: {exc}")
