from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from queue import Empty, SimpleQueue
from typing import Callable
from uuid import uuid4

from .models import JobResult
from .renpy_core import EXPORT_PLAN_FILENAME, MAP_FILENAME, PLACEHOLDERS_FILENAME
from .renpy_ui_terms import UI_TERMS_FILENAME, menu_label
from . import godot_core, rpgm_core


TOKEN_RE = re.compile(r'\[PLACEHOLDER_\d+\]|\\[nrt"\\]')
HEADER_RE = re.compile(r"^===\s+ARQUIVO_\d+\s+===$")
ENDPOINT = "https://translate.googleapis.com/translate_a/single"
GOOGLE_JSON = "google-unofficial"
ARGOS_LOCAL = "argos-local"
CHROME_LOCAL = "chrome-local"
MAX_AUTOMATIC_WAIT = 15 * 60


@dataclass(frozen=True)
class UnofficialTranslateConfig:
    input_path: Path
    cancel_event: threading.Event | None = None
    progress_callback: Callable[[int, int], None] | None = None
    timeout_seconds: int = 30
    max_workers: int = 3
    batch_size: int = 8
    minimum_request_interval: float = 0.0
    rate_limit_retries: int = 0
    pause_callback: Callable[[int], None] | None = None
    source_scope: str = ""


def output_path_for(source: Path, provider: str = GOOGLE_JSON) -> Path:
    suffix = {GOOGLE_JSON: ".google_ptbr", ARGOS_LOCAL: ".argos_ptbr", CHROME_LOCAL: ".chrome_pt"}[provider]
    return source.with_name(source.stem + suffix + source.suffix)


def checkpoint_path_for(source: Path, provider: str = GOOGLE_JSON) -> Path:
    output = output_path_for(source, provider)
    return output.with_suffix(output.suffix + ".checkpoint.json")


def _checkpoint_conflict(checkpoint: Path, reason: str) -> JobResult:
    return JobResult(False, f"{reason}: {checkpoint}", report={"kind": "checkpoint_conflict", "checkpoint": str(checkpoint)})


def _request_translation(text: str, timeout: int) -> str:
    if len(text) > 4000:
        raise ValueError("Uma fala ultrapassa o limite seguro de 4.000 caracteres; traduza-a manualmente.")
    query = urllib.parse.urlencode({"client": "gtx", "sl": "auto", "tl": "pt", "dt": "t", "q": text})
    request = urllib.request.Request(ENDPOINT + "?" + query, headers={"User-Agent": "InterfaceTradutores/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, list) or not data or not isinstance(data[0], list):
        raise ValueError("Resposta inesperada do serviço não oficial.")
    parts = [part[0] for part in data[0] if isinstance(part, list) and part and isinstance(part[0], str)]
    if not parts:
        raise ValueError("O serviço retornou uma tradução vazia.")
    return "".join(parts)


def _write_atomic(path: Path, text: str, encoding: str = "utf-8") -> None:
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding=encoding, newline="", dir=path.parent, prefix=".translation_", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(text)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _validate_result(source: str, result: str) -> str:
    if not result.strip():
        raise ValueError("o serviço retornou uma tradução vazia")
    if HEADER_RE.fullmatch(result.strip()):
        raise ValueError("o serviço retornou um marcador de arquivo no lugar da fala")
    if any(ord(char) < 32 or ord(char) == 127 or char in "\x85\u2028\u2029" for char in result):
        raise ValueError("a tradução contém quebras de linha ou caracteres de controle inválidos")
    if Counter(TOKEN_RE.findall(source)) != Counter(TOKEN_RE.findall(result)):
        raise ValueError("o serviço alterou ou removeu códigos protegidos")
    return result


class TranslationValidationError(ValueError):
    def __init__(self, source: str, reason: str) -> None:
        super().__init__(reason)
        self.source = source


class TranslationCancelled(Exception):
    pass


class RequestPacer:
    def __init__(self, interval: float, cancel: threading.Event | None) -> None:
        self.interval = interval
        self.cancel = cancel
        self.lock = threading.Lock()
        self.next_request = 0.0
        self.halted = threading.Event()

    def check(self) -> None:
        if self.halted.is_set() or (self.cancel is not None and self.cancel.is_set()):
            raise InterruptedError("Fila de tradução interrompida.")

    def wait(self) -> None:
        self.check()
        if self.interval <= 0:
            return
        with self.lock:
            while True:
                self.check()
                remaining = self.next_request - time.monotonic()
                if remaining <= 0:
                    self.next_request = time.monotonic() + self.interval
                    return
                if self.cancel is not None:
                    if self.cancel.wait(min(remaining, 0.2)):
                        raise InterruptedError("Tradução cancelada.")
                else:
                    time.sleep(min(remaining, 0.2))


def _retry_after_seconds(exc: urllib.error.HTTPError) -> int | None:
    value = exc.headers.get("Retry-After") if exc.headers else None
    if not value:
        return None
    try:
        seconds = max(0, int(value))
    except (ValueError, OverflowError):
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = max(0, math.ceil((date - datetime.now(timezone.utc)).total_seconds()))
        except (ValueError, TypeError, OverflowError):
            return None
    return seconds


def _normalize_single_response(result: str) -> str:
    return re.sub(r"[\r\n\t\x85\u2028\u2029]+", " ", result).strip()


def _translate_batch(texts: list[str], timeout: int, cancel: threading.Event | None, pacer: RequestPacer | None = None, validated: SimpleQueue[tuple[str, str]] | None = None) -> tuple[dict[str, str], int, int, int]:
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Tradução cancelada.")
    requests = 0
    def request(text: str) -> str:
        nonlocal requests
        for attempt in range(3):
            if pacer is not None:
                pacer.wait()
                pacer.check()
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Tradução cancelada.")
            requests += 1
            try:
                return _request_translation(text, timeout)
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and pacer is not None:
                    pacer.halted.set()
                if exc.code not in {500, 502, 503, 504} or (exc.headers and exc.headers.get("Retry-After")) or attempt == 2:
                    raise
            except (urllib.error.URLError, TimeoutError):
                if attempt == 2:
                    raise
            delay = float(2 ** attempt)
            if cancel is not None:
                if cancel.wait(delay):
                    raise InterruptedError("Tradução cancelada.")
            else:
                time.sleep(delay)
        raise RuntimeError("Não foi possível completar a requisição.")
    results = {}
    retry = texts
    if len(texts) > 1:
        nonce = uuid4().hex.upper()
        while any(nonce in text for text in texts):
            nonce = uuid4().hex.upper()
        markers = [f"ZXQ{nonce}{index:04d}QXZ" for index in range(len(texts))]
        payload = "\n".join(f"{marker} {text}" for marker, text in zip(markers, texts))
        try:
            response = request(payload)
            pattern = re.compile(r"ZXQ" + nonce + r"\d{4}QXZ")
            found = list(pattern.finditer(response))
            if [match.group() for match in found] != markers or response[:found[0].start()].strip():
                raise ValueError("Marcadores do lote foram alterados.")
        except (ValueError, IndexError):
            # A malformed batch cannot safely be associated with its source lines.
            pass
        else:
            retry = []
            for index, match in enumerate(found):
                text = texts[index]
                end = found[index + 1].start() if index + 1 < len(found) else len(response)
                try:
                    results[text] = _validate_result(text, response[match.end():end].strip())
                except ValueError:
                    retry.append(text)
                else:
                    if validated is not None:
                        validated.put((text, results[text]))
    recovered = 0
    for text in retry:
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Tradução cancelada.")
        response = _normalize_single_response(request(text))
        try:
            results[text] = _validate_result(text, response)
            if validated is not None:
                validated.put((text, results[text]))
            continue
        except ValueError as exc:
            reason = str(exc)
        parts = re.split(f"({TOKEN_RE.pattern})", text)
        if len(parts) == 1:
            raise TranslationValidationError(text, reason)
        translated_parts = []
        for part in parts:
            if TOKEN_RE.fullmatch(part) or not any(char.isalpha() for char in part):
                translated_parts.append(part)
                continue
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Tradução cancelada.")
            leading = part[:len(part) - len(part.lstrip())]
            trailing = part[len(part.rstrip()):]
            fragment = _normalize_single_response(request(part.strip()))
            try:
                translated_parts.append(leading + _validate_result(part.strip(), fragment) + trailing)
            except ValueError as exc:
                raise TranslationValidationError(text, str(exc)) from exc
        try:
            results[text] = _validate_result(text, "".join(translated_parts))
        except ValueError as exc:
            raise TranslationValidationError(text, str(exc)) from exc
        recovered += 1
        if validated is not None:
            validated.put((text, results[text]))
    return results, requests, len(retry) if len(texts) > 1 else 0, recovered


def _needs_translation(text: str) -> bool:
    return bool(text.strip()) and not HEADER_RE.fullmatch(text.strip()) and any(char.isalpha() for char in TOKEN_RE.sub("", text))


def _export_fingerprint(source: Path, provider: str) -> dict[str, str]:
    fingerprint = {}
    names = (EXPORT_PLAN_FILENAME, MAP_FILENAME, PLACEHOLDERS_FILENAME)
    if source.name == godot_core.TRANSLATIONS_FILENAME:
        names = (godot_core.PLAN_FILENAME,)
        if not (source.parent / names[0]).is_file():
            raise ValueError("Gere uma exportação Godot antes de traduzir.")
    if provider == ARGOS_LOCAL and source.name == "all_translations.txt":
        names += (UI_TERMS_FILENAME,)
    if source.name == rpgm_core.TRANSLATIONS_FILENAME:
        plan = rpgm_core.VXACE_PLAN_FILENAME
        if not (source.parent / plan).is_file():
            plan = rpgm_core.SAFE_EXPORT_FILENAME
        names = (plan, rpgm_core.MAP_FILENAME, rpgm_core.PLACEHOLDERS_FILENAME)
        if not all((source.parent / name).is_file() for name in names):
            raise ValueError("Gere uma nova exportação RPG Maker no app antes de traduzir.")
    for name in names:
        path = source.parent / name
        if not path.is_file():
            continue
        data = path.read_bytes()
        if name == EXPORT_PLAN_FILENAME:
            plan = json.loads(data.decode("utf-8-sig"))
            if not isinstance(plan, dict):
                raise ValueError("Plano de exportação Ren'Py inválido.")
            # An equivalent re-export may have a different timestamp.
            plan.pop("created_at", None)
            data = json.dumps(plan, sort_keys=True, ensure_ascii=False).encode("utf-8")
        fingerprint[name] = hashlib.sha256(data).hexdigest()
    return fingerprint


class _CheckpointConflict(ValueError):
    pass


@dataclass
class _Progress:
    source: Path
    scope: str
    digest: str
    fingerprint: dict[str, str]
    lines: list[str]
    first_line: dict[str, int]
    occurrences: Counter[str]
    provider: str = GOOGLE_JSON
    completed: dict[str, str] = field(default_factory=dict)
    completed_occurrences: int = 0
    elapsed: float = 0.0
    previous_time_unknown: bool = False
    blocked_until: float = 0.0
    manual: dict | None = None
    warnings: list[str] = field(default_factory=list)

    def validate(self, source: str, result: str) -> str:
        result = _validate_result(source, result)
        if self.source.name == rpgm_core.TRANSLATIONS_FILENAME:
            rpgm_core.validate_safe_translation(source, result)
        if self.source.name == godot_core.TRANSLATIONS_FILENAME:
            if TOKEN_RE.findall(source) != TOKEN_RE.findall(result):
                raise ValueError('A tradução Godot alterou a ordem dos marcadores.')
        return result

    @classmethod
    def load(cls, source: Path, scope: str, provider: str = GOOGLE_JSON, *, require_scope: bool = False) -> _Progress:
        original = source.read_bytes()
        lines = original.decode("utf-8-sig").splitlines(keepends=True)
        if not any(HEADER_RE.fullmatch(line.strip()) for line in lines):
            raise ValueError("O TXT não contém blocos de exportação reconhecidos. Exporte novamente.")
        first_line = {}
        occurrences: Counter[str] = Counter()
        for index, line in enumerate(lines):
            text = line.rstrip("\r\n")
            if _needs_translation(text):
                first_line.setdefault(text, index)
                occurrences[text] += 1
        state = cls(source, scope, hashlib.sha256(original).hexdigest(), _export_fingerprint(source, provider), lines, first_line, occurrences, provider=provider)
        checkpoint = checkpoint_path_for(source, provider)
        if not checkpoint.exists():
            return state
        try:
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            if require_scope and isinstance(saved, dict) and "version" not in saved:
                raise _CheckpointConflict("O progresso antigo não identifica o projeto")
            state._restore(saved)
        except _CheckpointConflict:
            raise
        except (ValueError, TypeError, OverflowError) as exc:
            raise _CheckpointConflict("O progresso salvo está corrompido ou contém falas inválidas") from exc
        return state

    def _restore(self, saved: object) -> None:
        if not isinstance(saved, dict) or saved.get("source_sha256") != self.digest or saved.get("provider") != self.provider:
            raise _CheckpointConflict("O progresso salvo não corresponde a este TXT")
        if "version" not in saved and self.provider != GOOGLE_JSON:
            raise _CheckpointConflict("A versão do progresso salvo não é compatível")
        if "version" in saved:
            if saved["version"] != 2:
                raise _CheckpointConflict("A versão do progresso salvo não é compatível")
            if saved.get("export_fingerprint") != self.fingerprint or saved.get("source_scope") != self.scope:
                raise _CheckpointConflict("O progresso salvo não corresponde ao projeto ou plano de exportação")
            entries = saved.get("completed")
            if not isinstance(entries, dict):
                raise ValueError("invalid completed entries")
            index_to_text = {str(index): text for text, index in self.first_line.items()}
            for index, translation in entries.items():
                if index not in index_to_text or not isinstance(translation, str):
                    raise ValueError("invalid completed dialogue")
                text = index_to_text[index]
                self.completed[text] = self.validate(text, translation)
            until = saved.get("blocked_until", 0)
            if type(until) not in (int, float) or not math.isfinite(until) or until < 0:
                raise ValueError("invalid cooldown")
            self.blocked_until = until
            manual = saved.get("manual")
            if manual is not None:
                if not isinstance(manual, dict) or not isinstance(manual.get("token"), str) or not re.fullmatch(r"\d{12}", manual["token"]):
                    raise ValueError("invalid pending export token")
                indices = manual.get("indices")
                if not isinstance(indices, list) or not indices or any(type(index) is not int or str(index) not in index_to_text for index in indices) or len(indices) != len(set(indices)):
                    raise ValueError("invalid pending export indices")
                self.manual = manual
        else:
            old_lines = saved.get("lines")
            if not isinstance(old_lines, list) or len(old_lines) > len(self.lines):
                raise ValueError("invalid legacy checkpoint")
            for original, translated in zip(self.lines, old_lines):
                if not isinstance(translated, str):
                    raise ValueError("invalid legacy dialogue")
                text = original.rstrip("\r\n")
                if not _needs_translation(text):
                    if original != translated:
                        raise ValueError("invalid legacy separator")
                    continue
                result = translated.rstrip("\r\n")
                if translated[len(result):] != original[len(text):]:
                    raise ValueError("invalid legacy line ending")
                self.completed.setdefault(text, _validate_result(text, result))
        elapsed = saved.get("elapsed_seconds")
        try:
            valid_elapsed = type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0
        except OverflowError:
            valid_elapsed = False
        if valid_elapsed:
            self.elapsed = float(elapsed)
            self.previous_time_unknown = saved.get("previous_time_unknown") is True
        else:
            self.previous_time_unknown = True
            if "elapsed_seconds" in saved:
                self.warnings.append("O tempo salvo anteriormente era inválido; a contagem começa nesta execução.")
        self.completed_occurrences = sum(self.occurrences[text] for text in self.completed)

    def record(self, text: str, result: str) -> None:
        if text not in self.completed:
            self.completed_occurrences += self.occurrences[text]
            self.completed[text] = result

    def save(self, elapsed: float) -> None:
        payload = {
            "version": 2,
            "source_sha256": self.digest,
            "export_fingerprint": self.fingerprint,
            "source_scope": self.scope,
            "provider": self.provider,
            "completed": {str(self.first_line[text]): result for text, result in self.completed.items()},
            "elapsed_seconds": elapsed,
            "previous_time_unknown": self.previous_time_unknown,
            "blocked_until": self.blocked_until,
            "manual": self.manual,
        }
        _write_atomic(checkpoint_path_for(self.source, self.provider), json.dumps(payload, ensure_ascii=False))

    def pending(self) -> list[str]:
        return [text for text in self.first_line if text not in self.completed]

    def assert_current(self) -> None:
        if hashlib.sha256(self.source.read_bytes()).hexdigest() != self.digest or _export_fingerprint(self.source, self.provider) != self.fingerprint:
            raise ValueError("O TXT ou o plano de exportação mudou durante a operação. Confira a exportação atual.")

    def argos_ui_labels(self) -> dict[int, str]:
        if UI_TERMS_FILENAME not in self.fingerprint:
            return {}
        entries = json.loads((self.source.parent / UI_TERMS_FILENAME).read_bytes())
        files = json.loads((self.source.parent / MAP_FILENAME).read_bytes())
        if not isinstance(entries, dict) or not isinstance(files, dict):
            raise ValueError("Metadados de rótulos Ren'Py inválidos. Exporte novamente.")
        labels = {}
        section = ""
        for index, line in enumerate(self.lines):
            text = line.rstrip("\r\n")
            if HEADER_RE.fullmatch(text):
                section = text.split()[1]
            entry = entries.get(str(index))
            file = files.get(section)
            if not isinstance(entry, list) or len(entry) not in (3, 4) or not isinstance(file, str):
                continue
            expected_section, expected_text, expected_label = entry[:3]
            placeholders = entry[3] if len(entry) == 4 else []
            if (section == expected_section and text == expected_text and isinstance(placeholders, list)
                    and all(isinstance(ph, str) for ph in placeholders)):
                label = menu_label(file, text, placeholders)
                if label is not None and label == expected_label:
                    labels[index] = self.validate(text, label)
        if len(labels) != len(entries):
            raise ValueError("Os rótulos Ren'Py não correspondem ao TXT original. Exporte novamente.")
        return labels

    def finish(self) -> Path:
        self.assert_current()
        if self.pending():
            raise ValueError("Ainda há falas pendentes.")
        output = output_path_for(self.source, self.provider)
        contents = []
        labels = self.argos_ui_labels()
        for index, line in enumerate(self.lines):
            text = line.rstrip("\r\n")
            contents.append(labels.get(index, self.completed.get(text, text)) + line[len(text):])
        encoding = "utf-8" if self.source.name == rpgm_core.TRANSLATIONS_FILENAME else "utf-8-sig"
        text = "".join(contents)
        if self.source.name == godot_core.TRANSLATIONS_FILENAME:
            plan = json.loads((self.source.parent / godot_core.PLAN_FILENAME).read_bytes())
            lines = godot_core.read_translation(plan, text, automatic=True)
            text = godot_core.render_translation(godot_core.pending_lines(plan, lines))
        _write_atomic(output, text, encoding=encoding)
        checkpoint_path_for(self.source, self.provider).unlink(missing_ok=True)
        return output


def _manual_header(token: str, index: int) -> str:
    return f"=== ARQUIVO_{token}{index:08d} ==="


def _manual_export_path(source: Path, token: str) -> Path:
    return source.with_name(f"{source.stem}.pendencias-{token}.txt")


def export_pending_renpy(source: Path, *, scope: str = "", provider: str = GOOGLE_JSON) -> JobResult:
    try:
        state = _Progress.load(source, scope, provider)
        pending = state.pending()
        if not pending:
            return JobResult(False, "Não há falas pendentes para exportar.")
        token = f"{uuid4().int % 10**12:012d}"
        indices = [state.first_line[text] for text in pending]
        target = _manual_export_path(source, token)
        contents = "".join(f"{_manual_header(token, index)}\n{text}\n\n" for index, text in zip(indices, pending))
        state.assert_current()
        _write_atomic(target, contents, encoding="utf-8-sig")
        state.manual = {"token": token, "indices": indices}
        state.save(state.elapsed)
        return JobResult(True, f"{len(indices)} fala(s) pendente(s) exportada(s). Preserve os cabeçalhos e placeholders:\n{target}", generated_files=[str(target)])
    except (OSError, ValueError) as exc:
        return JobResult(False, f"Não foi possível exportar as pendências: {exc}")


def import_pending_renpy(source: Path, translated: Path, *, scope: str = "", provider: str = GOOGLE_JSON) -> JobResult:
    try:
        state = _Progress.load(source, scope, provider)
        if state.manual is None:
            return JobResult(False, "Nenhum TXT de pendências foi gerado para esta exportação.")
        token = state.manual["token"]
        expected = {_manual_header(token, index): index for index in state.manual["indices"]}
        lines = translated.read_text(encoding="utf-8-sig").split("\n")
        results: dict[str, str] = {}
        found: set[str] = set()
        header = None
        for line in lines:
            if not line.strip():
                continue
            stripped = line.strip(" ")
            if stripped in expected:
                if header is not None or stripped in found:
                    raise ValueError("O TXT contém cabeçalhos duplicados ou falas vazias.")
                header = stripped
                continue
            if header is None or "=== " in stripped:
                raise ValueError("Cabeçalho desconhecido ou fala dividida. Use o último TXT de pendências sem alterar sua estrutura.")
            index = expected[header]
            original = state.lines[index].rstrip("\r\n")
            try:
                results[original] = state.validate(original, stripped)
            except ValueError as exc:
                raise ValueError(f"Linha {index + 1} do TXT original: {exc}.") from exc
            found.add(header)
            header = None
        if found != expected.keys():
            raise ValueError(f"Faltam {len(expected) - len(found)} fala(s) do TXT de pendências.")
        for text, result in results.items():
            state.record(text, result)
        state.manual = None
        output = state.finish()
        message = f"TXT completo preparado em:\n{output}\nNenhum arquivo do jogo foi alterado."
        warnings = []
        exported = _manual_export_path(source, token)
        try:
            if exported.is_file() and not exported.is_symlink():
                exported.unlink()
                message += "\nO TXT de pendências gerado pelo app foi removido."
        except OSError as exc:
            warnings.append(f"O TXT completo foi salvo, mas não foi possível remover as pendências: {exc}")
        return JobResult(True, message, warnings=warnings, generated_files=[str(output)])
    except (OSError, ValueError) as exc:
        return JobResult(False, f"Não foi possível importar as pendências: {exc}")


def _make_batches(texts: list[str], batch_size: int) -> list[list[str]]:
    batches: list[list[str]] = []
    batch: list[str] = []
    size = 0
    for text in texts:
        if batch and (len(batch) >= batch_size or size + len(text) + 48 > 3000):
            batches.append(batch)
            batch, size = [], 0
        batch.append(text)
        size += len(text) + 48
    if batch:
        batches.append(batch)
    return batches


@dataclass
class _Stats:
    requests: int = 0
    full_retries: int = 0
    partial_retries: int = 0
    spared: int = 0
    recovered: int = 0


def _run_batches(state: _Progress, config: UnofficialTranslateConfig, workers: int, interval: float, stats: _Stats, report: Callable[[], None], checkpoint_if_due: Callable[[], None]) -> None:
    batches = iter(_make_batches(state.pending(), config.batch_size))
    pacer = RequestPacer(interval, config.cancel_event)
    validated: SimpleQueue[tuple[str, str]] = SimpleQueue()
    active: set[Future] = set()
    failure: Exception | None = None
    exhausted = False
    with ThreadPoolExecutor(max_workers=workers) as executor:
        while active or not exhausted:
            if config.cancel_event is not None and config.cancel_event.is_set():
                pacer.halted.set()
            while not exhausted and not pacer.halted.is_set() and len(active) < workers:
                batch = next(batches, None)
                if batch is None:
                    exhausted = True
                    break
                active.add(executor.submit(_translate_batch, batch, config.timeout_seconds, config.cancel_event, pacer, validated))

            done, active = wait(active, timeout=0.15, return_when=FIRST_COMPLETED)
            for future in done:
                try:
                    results, requests, retried, recovered = future.result()
                    for text, result in results.items():
                        state.record(text, result)
                    stats.requests += requests
                    if retried == len(results):
                        stats.full_retries += 1
                    elif retried:
                        stats.partial_retries += 1
                        stats.spared += len(results) - retried
                    stats.recovered += recovered
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    pacer.halted.set()
                    rate_limit = isinstance(exc, urllib.error.HTTPError) and exc.code == 429
                    if failure is None or rate_limit and (
                        not isinstance(failure, urllib.error.HTTPError)
                        or failure.code != 429
                        or (_retry_after_seconds(exc) or 0) > (_retry_after_seconds(failure) or 0)
                    ):
                        failure = exc
            # A worker can validate some rows before a later request in its batch fails.
            while True:
                try:
                    text, result = validated.get_nowait()
                except Empty:
                    break
                state.record(text, result)
            report()
            checkpoint_if_due()
            if not active and pacer.halted.is_set():
                break
    if isinstance(failure, urllib.error.HTTPError) and failure.code == 429:
        raise failure
    if config.cancel_event is not None and config.cancel_event.is_set():
        raise TranslationCancelled()
    if isinstance(failure, TranslationValidationError):
        raise ValueError(f"linha {state.first_line[failure.source] + 1} do TXT: {failure}; o progresso anterior foi preservado") from failure
    if failure is not None:
        raise failure


def _wait_for_rate_limit(seconds: float, config: UnofficialTranslateConfig) -> None:
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        if config.pause_callback is not None:
            config.pause_callback(math.ceil(remaining))
        if config.cancel_event is not None:
            if config.cancel_event.wait(min(1, remaining)):
                raise TranslationCancelled()
        else:
            time.sleep(min(1, remaining))
    if config.cancel_event is not None and config.cancel_event.is_set():
        raise TranslationCancelled()


def translate_renpy_unofficial(config: UnofficialTranslateConfig) -> JobResult:
    source = Path(config.input_path)
    checkpoint = checkpoint_path_for(source)
    started = last_checkpoint_at = time.monotonic()
    state = None
    paused = 0.0

    def elapsed() -> float:
        return state.elapsed + max(0.0, time.monotonic() - started - paused)

    def save_checkpoint() -> None:
        nonlocal last_checkpoint_at
        state.save(elapsed())
        last_checkpoint_at = time.monotonic()

    def save_after_failure() -> str:
        if state is None:
            return ""
        try:
            save_checkpoint()
        except OSError as exc:
            return f" Não foi possível atualizar o progresso: {exc}."
        return f" O progresso foi salvo em: {checkpoint}"

    def report_limit(remaining: int, note: str) -> JobResult:
        return JobResult(
            False, f"O serviço não oficial limitou as requisições (HTTP 429). {note} "
            f"Aguarde antes de tentar novamente e use o ritmo econômico.{save_after_failure()}",
            report={"kind": "rate_limited", "retry_after_seconds": remaining},
        )

    try:
        if not 1 <= config.max_workers <= 4 or not 1 <= config.batch_size <= 12 or not math.isfinite(config.minimum_request_interval) or not 0 <= config.minimum_request_interval <= 60 or not 0 <= config.rate_limit_retries <= 3:
            return JobResult(False, "Configuração inválida de processamento paralelo, lote ou retomada.")
        state = _Progress.load(source, config.source_scope)
        stats = _Stats()
        total = state.occurrences.total()
        done = -1

        def report() -> None:
            nonlocal done
            current = state.completed_occurrences
            if current != done:
                done = current
                if config.progress_callback:
                    config.progress_callback(current, total)

        def checkpoint_if_due() -> None:
            if time.monotonic() - last_checkpoint_at >= 5.0:
                save_checkpoint()

        def pause(seconds: float) -> None:
            nonlocal paused, done
            before = time.monotonic()
            try:
                _wait_for_rate_limit(seconds, config)
            finally:
                paused += max(0.0, time.monotonic() - before)
            state.assert_current()
            done = -1
            report()

        def stop_or_pause(remaining: float) -> bool:
            if remaining > MAX_AUTOMATIC_WAIT or not config.rate_limit_retries:
                return False
            if remaining > 0:
                pause(remaining)
            return True

        report()
        if config.cancel_event is not None and config.cancel_event.is_set():
            raise TranslationCancelled()
        workers, interval = config.max_workers, config.minimum_request_interval
        if state.pending() and state.blocked_until:
            remaining = state.blocked_until - time.time()
            if remaining > 0 and not stop_or_pause(remaining):
                return report_limit(math.ceil(remaining), f"A pausa ainda está ativa por {math.ceil(remaining)} segundo(s).")
            workers, interval = 1, max(1.0, interval)
        retries = 0
        while state.pending():
            try:
                _run_batches(state, config, workers, interval, stats, report, checkpoint_if_due)
                break
            except urllib.error.HTTPError as exc:
                if exc.code != 429:
                    raise
                requested = _retry_after_seconds(exc)
                delay = max(1, requested) if requested is not None else 60 * (2 ** retries)
                # store even when cancelled, so a restart cannot skip the cooldown
                state.blocked_until = time.time() + min(delay, 10**12)
                if config.cancel_event is not None and config.cancel_event.is_set():
                    raise TranslationCancelled()
                if retries >= config.rate_limit_retries or delay > MAX_AUTOMATIC_WAIT:
                    note = (f"O serviço solicitou aguardar pelo menos {requested} segundo(s)." if requested is not None
                            else f"O serviço não informou prazo; aguarde pelo menos {delay} segundo(s).")
                    return report_limit(delay, note)
                save_checkpoint()
                pause(delay)
                retries += 1
                workers, interval = 1, max(1.0, interval)
        output = state.finish()
        time_label = "Tempo ativo acumulado (tempo anterior não disponível)" if state.previous_time_unknown else "Tempo ativo total"
        wait_note = f"\nEspera por limite nesta execução: {paused:.1f} s." if paused else ""
        return JobResult(
            True, f"Tradução concluída: {output}\n{time_label}: {elapsed():.1f} s.{wait_note}\n"
            f"Requisições de lotes concluídos: {stats.requests}; repetições reaproveitadas: {total - len(state.first_line)}; "
            f"lotes refeitos individualmente: {stats.full_retries}; lotes com reenvio parcial: {stats.partial_retries}; "
            f"reenvios individuais evitados: {stats.spared}; falas recuperadas por trechos: {stats.recovered}.\n"
            "As estatísticas de requisições, lotes e trechos referem-se a esta execução.",
            warnings=state.warnings, generated_files=[str(output)],
        )
    except _CheckpointConflict as exc:
        return _checkpoint_conflict(checkpoint, str(exc))
    except TranslationCancelled:
        return JobResult(False, f"Tradução cancelada.{save_after_failure()}", generated_files=[str(checkpoint)] if checkpoint.is_file() else [])
    except (OSError, ValueError, TypeError, KeyError) as exc:
        message = "O serviço não oficial pode estar indisponível. " if isinstance(exc, (urllib.error.URLError, TimeoutError)) else ""
        return JobResult(False, f"{message}Falha na tradução: {exc}.{save_after_failure()}")
