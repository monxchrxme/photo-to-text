"""CLI: сеть нужна исключительно для явной команды fetch."""

import argparse
import gc
import importlib.metadata
import json
import platform
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from .annotations import marked_pages
from .assets import MODELS, ROOT, prepare
from .data import fonts, handwritten, preview, synthetic
from .evaluation import recognize, summarize
from .models import load_reader

DEFAULT = ["v6-ru", "v5", "v6"]


def positive(value: str) -> int:
    if int(value) < 1:
        raise argparse.ArgumentTypeError("Ожидается положительное число")
    return int(value)


def slug(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
        raise argparse.ArgumentTypeError("Допустимы только буквы A–Z, цифры, дефис и подчёркивание")
    return value


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description="Локальное распознавание и сверка текста, экспорт в DOCX и сравнение OCR-моделей."
    )
    actions = root.add_subparsers(dest="action", required=True)
    actions.add_parser(
        "gui",
        help="Открыть окно локальной сверки и экспорта DOCX",
        description="Откройте фото, пробный лист или сохранённую сессию .ptts в окне приложения. "
        "Для установки интерфейса добавьте --extra gui к команде uv sync.",
    )
    fetch = actions.add_parser("fetch", help="Загрузить только перечисленные ресурсы")
    fetch.add_argument(
        "assets",
        choices=[*MODELS, "chd"],
        nargs="+",
        help="Ключи моделей для .local/models/ или chd для тестовой выборки в .local/chd/",
    )
    demo = actions.add_parser(
        "preview",
        help="Сохранить синтетический пример в .local/preview.png",
        description="Сохранить пример разметки и имитацию фото в .local/preview.png без запуска OCR.",
    )
    seed_help = "Неотрицательное целое для воспроизведения выборки, по умолчанию %(default)s"
    demo.add_argument("--seed", type=int, default=42, help=seed_help)
    bench = actions.add_parser(
        "bench",
        help="Сравнить модели офлайн на тестовых данных",
        description="Сравнить локальные модели и сохранить метрики в .local/runs/ в JSON и Markdown.",
    )
    bench.add_argument(
        "--models",
        nargs="+",
        choices=[*MODELS, "apple"],
        default=DEFAULT,
        help=f"Ключи без повторов, по умолчанию {' '.join(DEFAULT)}. "
        "Если при голосовании нет большинства, используется ответ первой модели.",
    )
    bench.add_argument(
        "--suite",
        choices=["synth", "fields", "pages", "mixed", "notes", "chd", "marks"],
        default="synth",
        help="synth — поля и страницы, fields — только поля, pages — только страницы, "
        "mixed — страницы и фрагменты рукописи, notes — только пометки, "
        "chd — исходная рукопись, marks — проверка фильтра штрихов. По умолчанию %(default)s.",
    )
    bench.add_argument(
        "--size",
        type=positive,
        default=24,
        help="Число записей или фрагментов CHD, по умолчанию %(default)s",
    )
    bench.add_argument("--seed", type=int, default=42, help=seed_help)
    bench.add_argument(
        "--preprocess",
        choices=["raw", "flat", "both"],
        default="raw",
        help="raw — исходный фрагмент, flat — выравнивание освещения, both — оба режима. "
        "По умолчанию %(default)s.",
    )
    bench.add_argument(
        "--name",
        type=slug,
        default="latest",
        help="Имя отчёта без расширения, по умолчанию %(default)s. Одноимённые отчёты заменяются.",
    )
    return root


def version(package: str):
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def benchmark(args) -> dict:
    if len(set(args.models)) != len(args.models):
        raise ValueError("Одна и та же модель не может голосовать дважды")
    if "vl" in args.models and (sys.platform, platform.machine()) != ("darwin", "arm64"):
        raise ValueError("Для vl требуется Mac с Apple Silicon")
    if "apple" in args.models and sys.platform != "darwin":
        raise ValueError("Apple Vision требует macOS")
    if args.suite == "chd":
        samples = list(handwritten(args.size, args.seed))
    elif args.suite == "marks":
        samples = list(marked_pages(args.size, args.seed))
    elif args.suite in {"mixed", "notes"}:
        notes = handwritten((args.size + 1) // 2, args.seed)
        samples = list(
            synthetic(args.size, args.seed, fields=False, pages=args.suite == "mixed", notes=notes)
        )
    else:
        samples = list(
            synthetic(
                args.size, args.seed, pages=args.suite != "fields", fields=args.suite != "pages"
            )
        )
    variants = ("raw", "flat") if args.preprocess == "both" else (args.preprocess,)
    runs = {variant: {} for variant in variants}
    warmup = Image.new("RGB", (192, 48), "white")
    ImageDraw.Draw(warmup).text((10, 4), "Demo 123", fill="black", font_size=28)
    for name in args.models:
        print(f"{name} · загрузка и прогрев", flush=True)
        reader = load_reader(name)
        reader(warmup)
        for variant in variants:
            rows = []
            for i, sample in enumerate(samples, 1):
                rows.append(recognize(reader, sample, variant))
                if i % 100 == 0 or i == len(samples):
                    print(f"{name} · {variant} · {i}/{len(samples)}", flush=True)
            runs[variant][name] = rows
        del reader
        gc.collect()
    return {
        "config": vars(args),
        "revisions": {
            name: (platform.mac_ver()[0] if name == "apple" else MODELS[name]["revision"])
            for name in args.models
        },
        "platform": [
            platform.system(),
            platform.release(),
            platform.machine(),
            platform.python_version(),
        ],
        "versions": {
            p: version(p)
            for p in (
                "onnxruntime",
                "opencv-python",
                "pillow",
                "numpy",
                "torch",
                "transformers",
                "mlx-vlm",
                "pyobjc-framework-Vision",
            )
        },
        "fonts": [] if args.suite == "chd" else [Path(f).name for f in fonts()],
        "results": {v: summarize(samples, run) for v, run in runs.items()},
    }


def table(report: dict) -> str:
    lines = [
        "| Режим | Группа | Модель | Точно | EM | CER | p50, мс | p95, мс | EM строк |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for variant, groups in report["results"].items():
        for group, info in groups.items():
            for model, s in info["scores"].items():
                row_em = f"{s['line_accuracy']:.1%}" if "lines" in s else "—"
                lines.append(
                    f"| {variant} | {group} | {model} | {s['exact']}/{s['n']} | "
                    f"{s['accuracy']:.1%} | {s['cer']:.2%} | {s['p50_ms']:.2f} | "
                    f"{s['p95_ms']:.2f} | {row_em} |"
                )
    return "\n".join(lines)


def markdown(report: dict) -> str:
    cfg = report["config"]
    lines = [
        f"# OCR · {cfg['suite']} · {cfg['size']} · seed {cfg['seed']}",
        "",
        table(report),
        "",
        "EM — точное совпадение. CER — сумма редакционных расстояний, делённая на число "
        "эталонных символов. Для страниц EM относится к целому листу. Время указано на один "
        "пример после прогрева. Для vote приведена сумма времён движков.",
    ]
    for mode, groups in report["results"].items():
        for group, info in groups.items():
            lines.extend(["", f"## {mode} · {group}", ""])
            if "count_matched" in info:
                lines.append(f"Число строк определено правильно на {info['count_matched']} листах.")
            if "agreement" in info:
                agreement = info["agreement"]
                lines.append(
                    f"Все движки согласились в {agreement['unanimous']} случаях. "
                    f"Ошибочных совпадений среди них — {agreement['wrong']}."
                )
            for model, scores in info["scores"].items():
                pairs = [f"`{code}` × {n}" for code, n in scores["confusions"].items()]
                if pairs:
                    lines.append(f"\n**{model}** · " + ", ".join(pairs[:5]))
    return "\n".join(lines) + "\n"


def main():
    arg_parser = parser()
    args = arg_parser.parse_args()
    try:
        if args.action == "gui":
            try:
                from .gui import launch
            except ImportError:
                arg_parser.error("Установите интерфейс командой uv sync --locked --extra gui")
            return launch()
        if args.action == "fetch":
            for asset in args.assets:
                prepare(asset)
                print(f"{asset} · готово")
            return
        if args.seed < 0:
            raise ValueError("seed должен быть неотрицательным")
        if args.action == "preview":
            ROOT.mkdir(exist_ok=True)
            path = ROOT / "preview.png"
            preview(args.seed).save(path)
            print(path)
            return
        report = benchmark(args)
        folder = ROOT / "runs"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{args.name}.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        path.with_suffix(".md").write_text(markdown(report), encoding="utf-8")
        print(table(report))
        print(f"Отчёт · {path}")
    except (OSError, ValueError, ImportError) as e:
        arg_parser.error(str(e))


if __name__ == "__main__":
    main()
