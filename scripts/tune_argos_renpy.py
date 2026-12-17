"""Compare Argos CPU configurations on a local Ren'Py export, without importing."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from translator_core import argos_translate as argos
from translator_core.unofficial_translate import _Progress


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("settings", nargs="+", help="threads:batch[:workers]")
    parser.add_argument("--sample", type=int, default=576, help="0 uses the full export")
    args = parser.parse_args()
    if args.sample < 0 or args.output.exists():
        parser.error("Choose a non-negative sample size and a new output path.")

    import ctranslate2

    state = _Progress.load(args.source, "", argos.ARGOS_LOCAL)
    if state.completed:
        parser.error("Use a clean copy without a checkpoint.")
    texts = state.pending()
    if 0 < args.sample < len(texts):
        count = args.sample
        texts = [texts[i * len(texts) // count] for i in range(count)]
    config = argos.ArgosTranslateConfig(args.source, args.model)
    original_constructor = ctranslate2.Translator
    reference = None
    rows = []
    with args.output.open("x", encoding="utf-8") as report:
        for settings in args.settings:
            fields = list(map(int, settings.split(":")))
            if len(fields) not in (2, 3) or min(fields) < 1:
                parser.error("Each setting must be threads:batch[:workers], all positive.")
            threads, batch = fields[:2]
            replicas = fields[2] if len(fields) == 3 else 1
            start = time.perf_counter()

            def make_engine(*positional, **keywords):
                return original_constructor(*positional, **{
                    **keywords, "intra_threads": threads, "inter_threads": replicas,
                })

            with patch.object(ctranslate2, "Translator", make_engine), patch.object(argos, "BATCH_SIZE", batch):
                translate = argos._make_translator(config)
                completed = {}
                recovered = 0
                def run(group):
                    return argos._translate_batch(group, translate, recovery_batch_size=batch)

                groups = (texts[index:index + batch] for index in range(0, len(texts), batch))
                with ThreadPoolExecutor(max_workers=replicas) as executor:
                    results = executor.map(run, groups) if replicas > 1 else map(run, groups)
                    for index, (outputs, count) in enumerate(results):
                        completed.update(outputs)
                        recovered += count
                        if not args.sample and index % 125 == 0:
                            print(f"{settings}: {min((index + 1) * batch, len(texts))}/{len(texts)}", flush=True)
                del translate
            elapsed = time.perf_counter() - start
            if reference is None:
                reference = completed
            encoded = json.dumps([completed.get(text) for text in texts], ensure_ascii=False).encode("utf-8")
            row = {
                "setting": settings, "seconds": round(elapsed, 3),
                "unique": len(texts), "validated": sum(state.occurrences[text] for text in completed),
                "pending": sum(state.occurrences[text] for text in texts if text not in completed),
                "recovered": recovered,
                "differences": sum(reference.get(text) != completed.get(text) for text in texts),
                "output_sha256": hashlib.sha256(encoded).hexdigest(),
            }
            rows.append(row)
            print(json.dumps(row), flush=True)
            report.seek(0)
            json.dump(rows, report, indent=2)
            report.truncate()
            report.flush()


if __name__ == "__main__":
    main()
