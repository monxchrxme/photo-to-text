"""Метрики без нормализации, с сохранением регистра, пробелов и системы письма."""

from collections import Counter, defaultdict
from itertools import zip_longest
from time import perf_counter

import numpy as np
from rapidfuzz.distance import Levenshtein

from .data import Sample, flatten
from .models import Reader


def recognize(reader: Reader, sample: Sample, variant: str) -> tuple[str, float]:
    start = perf_counter()
    text = "\n".join(reader(flatten(im) if variant == "flat" else im) for im in sample.images)
    return text, (perf_counter() - start) * 1000


def measure(refs: list[str], outputs: list[str], elapsed: list[float], pages: bool) -> dict:
    chars = errors = exact = lines = line_hits = 0
    ops, substitutions = Counter(), Counter()
    for ref, out in zip(refs, outputs, strict=True):
        exact += ref == out
        chars += len(ref)
        edits = Levenshtein.editops(ref, out)
        errors += len(edits)
        for tag, src, dst in edits:
            ops[tag] += 1
            if tag == "replace":
                # Сохраняем только коды отдельных подмен, без контекста и текстов.
                substitutions[f"U+{ord(ref[src]):04X}→U+{ord(out[dst]):04X}"] += 1
        if pages:
            for a, b in zip_longest(ref.split("\n"), out.split("\n")):
                lines += 1
                line_hits += a == b
    scores = {
        "n": len(refs),
        "exact": exact,
        "accuracy": exact / len(refs),
        "characters": chars,
        "cer": errors / chars,
        "edits": dict(ops),
        "confusions": dict(substitutions.most_common(10)),
        "p50_ms": round(float(np.median(elapsed)), 2),
        "p95_ms": round(float(np.percentile(elapsed, 95)), 2),
    }
    if pages:
        scores.update(lines=lines, line_hits=line_hits, line_accuracy=line_hits / lines)
    return scores


def vote(answers: tuple[str, ...]) -> str:
    """Строгое большинство за целую строку. Иначе приоритет у первого движка."""
    winner, count = Counter(answers).most_common(1)[0]
    return winner if 2 * count > len(answers) else answers[0]


def summarize(samples: list[Sample], predictions: dict[str, list[tuple[str, float]]]) -> dict:
    by_group = defaultdict(list)
    for idx, sample in enumerate(samples):
        by_group[sample.group].append(idx)
    result = {}
    for group, indices in sorted(by_group.items()):
        refs = [samples[idx].expected for idx in indices]
        pages = group.endswith("/page")
        scores = {}
        all_outputs = []
        all_times = []
        for name, rows in predictions.items():
            output = [rows[i][0] for i in indices]
            times = [rows[i][1] for i in indices]
            scores[name] = measure(refs, output, times, pages)
            all_outputs.append(output)
            all_times.append(times)
        info = {"scores": scores}
        if pages:
            info["count_matched"] = sum(
                len(samples[i].images) == samples[i].expected.count("\n") + 1 for i in indices
            )
        if len(predictions) > 1:
            same = wrong = 0
            voted = []
            for ref, answers in zip(refs, zip(*all_outputs, strict=True), strict=True):
                if len(set(answers)) == 1:
                    same += 1
                    wrong += answers[0] != ref
                voted.append(vote(answers))
            info["agreement"] = {"unanimous": same, "wrong": wrong}
            if len(predictions) >= 3:
                times = [sum(t) for t in zip(*all_times, strict=True)]
                scores["vote"] = measure(refs, voted, times, pages)
        result[group] = info
    return result
