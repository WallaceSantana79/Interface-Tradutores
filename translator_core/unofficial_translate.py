from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from uuid import uuid4

from .models import JobResult


TOKEN_RE = re.compile(r'\[PLACEHOLDER_\d+\]|\\[nrt"\\]')
HEADER_RE = re.compile(r"^===\s+ARQUIVO_\d+\s+===$")
ENDPOINT = "https://translate.googleapis.com/translate_a/single"


@dataclass(frozen=True)
class UnofficialTranslateConfig:
    input_path: Path
    cancel_event: threading.Event | None = None
    progress_callback: Callable[[int, int], None] | None = None
    timeout_seconds: int = 30
    max_workers: int = 3
    batch_size: int = 8


def output_path_for(source: Path) -> Path:
    return source.with_name(source.stem + ".google_ptbr" + source.suffix)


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
    if (not result.strip() or HEADER_RE.fullmatch(result.strip()) or any(ord(char) < 32 or ord(char) == 127 or char in "\x85\u2028\u2029" for char in result) or Counter(TOKEN_RE.findall(source)) != Counter(TOKEN_RE.findall(result))):
        raise ValueError("O serviço alterou códigos ou quebras de linha; o progresso anterior foi preservado.")
    return result


def _translate_batch(texts: list[str], timeout: int, cancel: threading.Event | None) -> tuple[dict[str, str], int, bool]:
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Tradução cancelada.")
    requests = 0
    if len(texts) > 1:
        nonce = uuid4().hex.upper()
        while any(nonce in text for text in texts):
            nonce = uuid4().hex.upper()
        markers = [f"ZXQ{nonce}{index:04d}QXZ" for index in range(len(texts))]
        payload = "\n".join(f"{marker} {text}" for marker, text in zip(markers, texts))
        requests += 1
        try:
            response = _request_translation(payload, timeout)
            pattern = re.compile(r"ZXQ" + nonce + r"\d{4}QXZ")
            found = list(pattern.finditer(response))
            if [match.group() for match in found] != markers or response[:found[0].start()].strip():
                raise ValueError("Marcadores do lote foram alterados.")
            results = {}
            for index, match in enumerate(found):
                end = found[index + 1].start() if index + 1 < len(found) else len(response)
                results[texts[index]] = _validate_result(texts[index], response[match.end():end].strip())
            return results, requests, False
        except (ValueError, IndexError):
            # A malformed batch cannot safely be associated with its source lines.
            pass
    results = {}
    for text in texts:
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Tradução cancelada.")
        requests += 1
        results[text] = _validate_result(text, _request_translation(text, timeout))
    return results, requests, len(texts) > 1


def translate_renpy_unofficial(config: UnofficialTranslateConfig) -> JobResult:
    source = Path(config.input_path)
    output = output_path_for(source)
    checkpoint = output.with_suffix(output.suffix + ".checkpoint.json")
    checkpoint_ready = False
    started = time.monotonic()
    try:
        if not 1 <= config.max_workers <= 4 or not 1 <= config.batch_size <= 12:
            return JobResult(False, "Configuração inválida de processamento paralelo ou tamanho do lote.")
        original = source.read_bytes()
        content = original.decode("utf-8-sig")
        digest = hashlib.sha256(original).hexdigest()
        lines = content.splitlines(keepends=True)
        if not any(HEADER_RE.fullmatch(line.strip()) for line in lines):
            return JobResult(False, "O TXT não contém blocos Ren'Py reconhecidos. Exporte novamente.")
        translated: list[str] = []
        if checkpoint.exists():
            try:
                saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return _checkpoint_conflict(checkpoint, "O progresso salvo está corrompido")
            if not isinstance(saved, dict) or saved.get("source_sha256") != digest or saved.get("provider") != "google-unofficial" or not isinstance(saved.get("lines"), list) or not all(isinstance(line, str) for line in saved["lines"]) or len(saved["lines"]) > len(lines):
                return _checkpoint_conflict(checkpoint, "O progresso salvo não corresponde a este TXT")
            translated = saved["lines"]
            for before, after in zip(lines, translated):
                if (not before.strip() or HEADER_RE.fullmatch(before.strip())) and before != after:
                    return _checkpoint_conflict(checkpoint, "Os separadores do progresso salvo foram alterados")
                if Counter(TOKEN_RE.findall(before)) != Counter(TOKEN_RE.findall(after)) or len(before.splitlines()) != len(after.splitlines()):
                    return _checkpoint_conflict(checkpoint, "O progresso salvo contém códigos ou linhas inválidos")
        checkpoint_ready = True
        def save_checkpoint() -> None:
            _write_atomic(checkpoint, json.dumps({"source_sha256": digest, "provider": "google-unofficial", "lines": translated}, ensure_ascii=False))
        if config.progress_callback:
            config.progress_callback(len(translated), len(lines))
        def needs_translation(text: str) -> bool:
            return bool(text.strip()) and not HEADER_RE.fullmatch(text.strip()) and any(char.isalpha() for char in TOKEN_RE.sub("", text))

        cache: dict[str, str] = {}
        for original_line, output_line in zip(lines, translated):
            text = original_line.rstrip("\r\n")
            if needs_translation(text):
                cache.setdefault(text, output_line.rstrip("\r\n"))

        pending_texts: list[str] = []
        seen = set(cache)
        occurrences = 0
        all_seen: set[str] = set()
        for line in lines:
            text = line.rstrip("\r\n")
            if not needs_translation(text):
                continue
            occurrences += 1
            all_seen.add(text)
            if text not in seen:
                pending_texts.append(text)
                seen.add(text)

        batches: list[list[str]] = []
        batch: list[str] = []
        size = 0
        for text in pending_texts:
            if batch and (len(batch) >= config.batch_size or size + len(text) + 48 > 3000):
                batches.append(batch)
                batch, size = [], 0
            batch.append(text)
            size += len(text) + 48
        if batch:
            batches.append(batch)

        def commit_ready() -> None:
            while len(translated) < len(lines):
                line = lines[len(translated)]
                text = line.rstrip("\r\n")
                if needs_translation(text) and text not in cache:
                    break
                translated.append((cache[text] if needs_translation(text) else text) + line[len(text):])
                if len(translated) % 200 == 0:
                    save_checkpoint()
                if config.progress_callback:
                    config.progress_callback(len(translated), len(lines))

        commit_ready()
        request_count = 0
        fallback_count = 0
        with ThreadPoolExecutor(max_workers=config.max_workers) as executor:
            active = set()
            batch_cursor = 0
            while batch_cursor < len(batches) or active:
                if config.cancel_event is not None and config.cancel_event.is_set():
                    for future in active:
                        future.cancel()
                    save_checkpoint()
                    return JobResult(False, f"Tradução cancelada. Progresso salvo para retomar em: {checkpoint}", generated_files=[str(checkpoint)])
                while batch_cursor < len(batches) and len(active) < config.max_workers:
                    active.add(executor.submit(_translate_batch, batches[batch_cursor], config.timeout_seconds, config.cancel_event))
                    batch_cursor += 1
                done, active = wait(active, timeout=0.15, return_when=FIRST_COMPLETED)
                for future in done:
                    try:
                        results, requests, fallback = future.result()
                    except InterruptedError:
                        if config.cancel_event is not None and config.cancel_event.is_set():
                            save_checkpoint()
                            return JobResult(False, f"Tradução cancelada. Progresso salvo para retomar em: {checkpoint}", generated_files=[str(checkpoint)])
                        raise
                    cache.update(results)
                    request_count += requests
                    fallback_count += int(fallback)
                    commit_ready()
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError("O TXT original foi alterado durante a tradução; exporte novamente.")
        _write_atomic(output, "".join(translated), encoding="utf-8-sig")
        checkpoint.unlink(missing_ok=True)
        elapsed = time.monotonic() - started
        return JobResult(True, f"Tradução concluída em {elapsed:.1f} s: {output}\nRequisições: {request_count}; repetições reaproveitadas: {occurrences - len(all_seen)}; lotes refeitos individualmente: {fallback_count}.", generated_files=[str(output)])
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        if checkpoint_ready:
            try:
                _write_atomic(checkpoint, json.dumps({"source_sha256": digest, "provider": "google-unofficial", "lines": translated}, ensure_ascii=False))
            except OSError:
                pass
        message = "O serviço não oficial pode estar indisponível ou ter limitado as requisições. " if isinstance(exc, (urllib.error.URLError, TimeoutError)) else ""
        return JobResult(False, f"{message}Falha na tradução: {exc}. Progresso, se disponível: {checkpoint}")
