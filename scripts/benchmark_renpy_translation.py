"""Compare translation engines on synthetic Ren'Py text, outside the app."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from translator_core.unofficial_translate import (
    TOKEN_RE,
    UnofficialTranslateConfig,
    _validate_result,
    translate_renpy_unofficial,
)


SAMPLES = (
    "Good morning, [PLACEHOLDER_0].",
    "I saw [PLACEHOLDER_0] near the station, but they didn't see me.",
    "The door is [PLACEHOLDER_0]closed[PLACEHOLDER_1].",
    "[PLACEHOLDER_0]You have [PLACEHOLDER_1] coins.[PLACEHOLDER_2]",
    "Take the key from [PLACEHOLDER_0], not [PLACEHOLDER_1].",
    "You found [PLACEHOLDER_0] in [PLACEHOLDER_0]'s bag.",
    "No way. You're messing with me, right?",
    "Come on, spill the beans.",
    "I didn't mean to stand you up.",
    "You've got to be kidding me.",
    "He blew me off again.",
    "She's got your back. I promise.",
    'She said \\"wait here\\", not \\"follow me\\".',
    "Hold on... what the hell was that?",
    "Damn it, [PLACEHOLDER_0]! Not now.",
    "We can talk later.\\nRight now, just breathe.",
    "Did you get home all right?",
    "They said you'd be here by now.",
    "I told her I'd be late, but she left anyway.",
    "The boss is in the lobby. Don't let them see you.",
    "Wait, are you saying I'm the one who messed up?",
    "I've been waiting for you all night.",
    "Nothing's wrong. I just need a minute.",
    "I thought you weren't coming.",
    "I'll pay you back next Friday.",
    "You owe me one, [PLACEHOLDER_0].",
    "Where were we before the power went out?",
    "Are you sure you want to overwrite this save?",
    "Load an earlier save",
    "Return to the main menu",
    "Back",
    "Skip unread text",
    "Turn the music down",
    "Keep the letter",
    "Tell her the truth",
    "Pretend you didn't hear anything",
    "Stay with [PLACEHOLDER_0] until morning",
    "Slot [PLACEHOLDER_0]: [PLACEHOLDER_1]",
    "Press [PLACEHOLDER_0] to continue.",
    "Saved on [PLACEHOLDER_0] at [PLACEHOLDER_1].",
    "You don't have enough money to buy that.",
    "I'd rather not talk about it.",
    "Would you mind giving us a hand?",
    "Somebody's been through my things.",
    "You're not getting away with this.",
    "Let's call it a night.",
    "It's not a big deal. Forget I asked.",
    "See you around, [PLACEHOLDER_0].",
)


def google(samples: tuple[str, ...]) -> tuple[list[str], str]:
    with tempfile.TemporaryDirectory(prefix="renpy-benchmark-") as folder:
        source = Path(folder) / "sample.txt"
        source.write_text("=== ARQUIVO_000 ===\n" + "\n\n".join(samples) + "\n", encoding="utf-8")
        result = translate_renpy_unofficial(UnofficialTranslateConfig(
            source, max_workers=1, minimum_request_interval=1.0,
        ))
        if not result.success:
            raise RuntimeError(result.message)
        output = Path(result.generated_files[0]).read_text(encoding="utf-8-sig")
        return output.split("\n", 1)[1].rstrip("\n").split("\n\n"), result.message.split("\n", 1)[-1]


def chrome(samples: tuple[str, ...], target: str) -> tuple[list[tuple[str, str]], str]:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory(prefix="renpy-chrome-benchmark-") as folder, sync_playwright() as playwright:
        path = Path(folder) / "benchmark.html"
        path.write_text('<!doctype html><meta charset="utf-8"><button>Start</button>', encoding="ascii")
        browser = playwright.chromium.launch(
            channel="chrome", headless=True, timeout=30_000,
            ignore_default_args=["--disable-background-networking", "--disable-component-update"],
        )
        try:
            page = browser.new_page()
            page.goto(path.as_uri(), timeout=15_000)
            options = {"sourceLanguage": "en", "targetLanguage": target}
            availability = page.evaluate("opts => Translator.availability(opts)", options)
            setup = time.perf_counter()
            page.evaluate(
                """opts => {
                    document.querySelector("button").addEventListener("click", () => {
                        Translator.create({
                            ...opts,
                            monitor(monitor) {
                                monitor.addEventListener("downloadprogress", e => {
                                    window.downloadProgress = e.loaded;
                                });
                            }
                        }).then(translator => {
                            window.translator = translator;
                            window.setupResult = "ready";
                        }).catch(error => { window.setupResult = String(error); });
                    });
                }""",
                options,
            )
            page.get_by_role("button").click(timeout=10_000)
            try:
                page.wait_for_function("window.setupResult !== undefined", timeout=90_000)
            except PlaywrightTimeout as exc:
                progress = page.evaluate("window.downloadProgress ?? null")
                raise RuntimeError(
                    f"Chrome translator setup timed out (availability: {availability}, download: {progress})."
                ) from exc
            result = page.evaluate("window.setupResult")
            if result != "ready":
                raise RuntimeError(f"Chrome translator setup failed ({availability}): {result}")
            setup = time.perf_counter() - setup
            began = time.perf_counter()

            def translate(texts: list[str]) -> list[str]:
                return page.evaluate("""async texts => {
                    const results = [];
                    for (const text of texts) {
                        let timer;
                        try {
                            results.push(await Promise.race([
                                window.translator.translate(text),
                                new Promise((_, reject) => {
                                    timer = setTimeout(() => reject(Error("Translation timed out")), 10000);
                                })
                            ]));
                        } finally {
                            clearTimeout(timer);
                        }
                    }
                    return results;
                }""", texts)

            results, recovered = measure_local(samples, translate)
            return results, f"setup/download: {setup:.2f}s; inference with recovery: {time.perf_counter() - began:.2f}s; recovered: {recovered}"
        finally:
            browser.close()


def argos(samples: tuple[str, ...], model: Path) -> tuple[list[tuple[str, str]], str]:
    import ctranslate2
    import sentencepiece

    began = time.perf_counter()
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(model / "sentencepiece.model"))
    translator = ctranslate2.Translator(str(model / "model"), device="cpu", compute_type="int8")
    setup = time.perf_counter() - began
    began = time.perf_counter()

    def translate(texts: list[str]) -> list[str]:
        results = translator.translate_batch(
            tokenizer.encode(texts, out_type=str), max_batch_size=16, beam_size=4,
        )
        # Legacy Argos packages may emit SentencePiece whitespace as literal text.
        return [tokenizer.decode(result.hypotheses[0]).replace("\u2581", " ").strip() for result in results]

    results, recovered = measure_local(samples, translate)
    return results, f"model load: {setup:.2f}s; inference with recovery: {time.perf_counter() - began:.2f}s; recovered: {recovered} (CPU, batch 16, beam 4)"


def validation_error(source: str, result: str) -> str | None:
    try:
        _validate_result(source, result)
    except ValueError as exc:
        return str(exc)
    return None


def measure_local(
    samples: tuple[str, ...],
    translate: Callable[[list[str]], list[str]],
) -> tuple[list[tuple[str, str]], int]:
    raw = translate(list(samples))
    rows = [(target, target) for target in raw]
    fragments = {}
    for index, (source, target) in enumerate(zip(samples, raw, strict=True)):
        if validation_error(source, target) and TOKEN_RE.search(source):
            fragments[index] = re.split(f"({TOKEN_RE.pattern})", source)
    work = [
        (index, part_index, part)
        for index, parts in fragments.items()
        for part_index, part in enumerate(parts)
        if not TOKEN_RE.fullmatch(part) and any(char.isalpha() for char in part)
    ]
    failed = set()
    if work:
        translations = translate([part.strip() for _, _, part in work])
        for (index, part_index, part), translation in zip(work, translations, strict=True):
            if validation_error(part.strip(), translation.strip()):
                failed.add(index)
                continue
            leading = part[:len(part) - len(part.lstrip())]
            trailing = part[len(part.rstrip()):]
            fragments[index][part_index] = leading + translation.strip() + trailing
    recovered = 0
    for index, parts in fragments.items():
        rebuilt = "".join(parts)
        if index not in failed and not validation_error(samples[index], rebuilt):
            rows[index] = (raw[index], rebuilt)
            recovered += 1
    return rows, recovered


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=("google", "chrome", "argos"))
    parser.add_argument("--output", type=Path, required=True, help="New JSON file for the results")
    parser.add_argument("--argos-model", type=Path, help="Extracted English to Brazilian Portuguese .argosmodel folder")
    parser.add_argument("--chrome-target", default="pt", help="Chrome target language (documented code: pt)")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output path.")
    began = time.perf_counter()
    if args.engine == "google":
        results, note = google(SAMPLES)
        results = [(result, result) for result in results]
    elif args.engine == "chrome":
        results, note = chrome(SAMPLES, args.chrome_target)
    else:
        if not args.argos_model:
            parser.error("--argos-model is required for Argos.")
        results, note = argos(SAMPLES, args.argos_model)
    elapsed = time.perf_counter() - began
    if len(results) != len(SAMPLES):
        raise RuntimeError(f"Expected {len(SAMPLES)} results, received {len(results)}.")
    rows = []
    raw_measured = args.engine != "google"
    for source, (raw, result) in zip(SAMPLES, results, strict=True):
        rows.append({"source": source, "raw": raw if raw_measured else None, "translation": result,
                     "raw_validation_error": validation_error(source, raw) if raw_measured else None,
                     "validation_error": validation_error(source, result)})
    valid = sum(row["validation_error"] is None for row in rows)
    raw_valid = sum(row["raw_validation_error"] is None for row in rows) if raw_measured else None
    with args.output.open("x", encoding="utf-8") as output:
        json.dump({"engine": args.engine, "seconds": elapsed, "raw_valid": raw_valid, "valid": valid, "details": note, "rows": rows}, output, ensure_ascii=False, indent=2)
    before = f" ({raw_valid} before local recovery)" if raw_measured else ""
    print(f"{args.engine}: {valid}/{len(rows)} valid{before}; {elapsed:.2f}s total; {note}")


if __name__ == "__main__":
    main()
