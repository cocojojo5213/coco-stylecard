"""Command-line interface: `py -m stylecard [serve|palette|extract|config]`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import BRAND, __version__, providers
from .color import hex_to_rgb, measurement_line
from .config import DEFAULTS, apply_settings, load_config, public_settings, read_saved, save_config
from .extract import card_document, extract_style, joint_reference, load_reference
from .i18n import message_language, tr
from .imaging import find_images
from .prompt import LANGUAGES, format_prompt
from .render import render_card


def _count(value: str):
    if value == "auto":
        return value
    n = int(value)
    if not 1 <= n <= 8:
        raise argparse.ArgumentTypeError("count must be 'auto' or 1-8")
    return n


def _use_color() -> bool:
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return False
    if os.name == "nt":
        os.system("")  # enables ANSI escape sequences in the Windows console
    return True


def _swatch(hex_: str, color: bool) -> str:
    if not color:
        return ""
    r, g, b = hex_to_rgb(hex_)
    return f"\x1b[48;2;{r};{g};{b}m      \x1b[0m "


def _print_palette(palette: list[dict], color: bool) -> None:
    width = max((len(p["role"]) for p in palette), default=0)
    for p in palette:
        share = f"{p['share'] * 100:5.1f}%" if p.get("share") else ""
        print(f"  {_swatch(p['hex'], color)}{p['hex']}  {p['role']}{' ' * (width - len(p['role']))}  {share}")


def _output_base(out: Path | bool, image: Path, used: set[Path]) -> Path:
    """An output flag without DIR writes next to the source. Never reuse a name within a batch."""
    folder = out if isinstance(out, Path) else image.parent
    folder.mkdir(parents=True, exist_ok=True)
    base = folder / image.stem
    n = 2
    while base in used:
        base = folder / f"{image.stem}-{n}"
        n += 1
    used.add(base)
    return base


def cmd_serve(args) -> int:
    from .server import serve

    serve(args.port, open_browser=args.open)
    return 0


def cmd_palette(args) -> int:
    color = _use_color() and not args.json
    results, failed = [], 0
    used: set[Path] = set()
    for path in find_images(args.paths, args.recursive):
        try:
            ref = load_reference(path, box=args.box, exclude=args.exclude, detail=args.detail, with_preview=args.card is not None)
            summary = ref.summary(args.count, args.lang)
            if args.card is not None:
                base = _output_base(args.card, path, used)
                render_card(ref.preview, summary["palette"], stats=ref.analysis.stats,
                            language=args.lang).save(f"{base}.palette.png")
        except (ValueError, OSError) as err:
            failed += 1
            print(f"{path}  {tr('失败：', 'Failed: ')}{err}", file=sys.stderr)
            continue
        if args.json:
            results.append({"file": str(path), **summary})
            continue
        print(f"{path.name}  {ref.width}×{ref.height}")
        _print_palette(summary["palette"], color)
        print(f"  {measurement_line(ref.analysis.stats, args.lang)}")
        print(f"  {format_prompt(None, summary['palette'], args.lang)}\n")
    if args.json:
        print(json.dumps(results if len(results) != 1 else results[0], ensure_ascii=False, indent=2))
    return 1 if failed else 0


def cmd_extract(args) -> int:
    cfg = load_config()
    if not cfg["model"]:
        print(tr("还没有配置模型，请先在设置中选择视觉模型。",
                 "No vision model configured. Choose a model in Settings or run coco-stylecard config --help."),
              file=sys.stderr)
        return 2
    color = _use_color() and not args.json
    results, failed = [], 0
    used: set[Path] = set()
    images = find_images(args.paths, args.recursive)
    if args.joint and (args.box or args.exclude or not 2 <= len(images) <= 4):
        raise ValueError("--joint requires 2–4 images without --box or --exclude / 联合提取需要 2 至 4 张完整图片")
    batch = [images[0].with_name("joint.png")] if args.joint else images
    for i, path in enumerate(batch, 1):
        if not args.json:
            print(f"[{i}/{len(batch)}] {path.name} …", flush=True)
        try:
            ref = (joint_reference(images, detail=args.detail) if args.joint else
                   load_reference(path, box=args.box, exclude=args.exclude, detail=args.detail))
            result = extract_style(ref, cfg, count=args.count, language=args.lang, description=args.describe or "",
                                   joint=len(images) if args.joint else 1)
            card, palette = result["card"], result["palette"]
            doc = {**card_document(card, palette), "visual": ref.visual, "styleEvidence": result["styleEvidence"]}
            if args.out is not None:
                base = _output_base(args.out, path, used)
                Path(f"{base}.stylecard.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", "utf-8")
                render_card(ref.preview, palette, card, ref.analysis.stats, language=args.lang).save(f"{base}.stylecard.png")
        except (ValueError, OSError, providers.ProviderError) as err:
            failed += 1
            print(f"{path}  {tr('失败：', 'Failed: ')}{err}", file=sys.stderr)
            continue
        if args.json:
            results.append({**({"files": list(map(str, images))} if args.joint else {"file": str(path)}), **doc})
            continue
        duration = tr(f"（{result['seconds']} 秒）", f"({result['seconds']} s)")
        print(f"  {card['name']}  ·  {card['category']} / {card['subcategory']}  {duration}")
        _print_palette(palette, color)
        print("\n" + format_prompt(card, palette, "en" if args.lang == "en" else "zh"))
        if card.get("prefixEn") and args.lang == "bilingual":
            print("\n" + format_prompt(card, palette, "en"))
        print()
    if args.json:
        print(json.dumps(results if len(results) != 1 else results[0], ensure_ascii=False, indent=2))
    return 1 if failed else 0


def cmd_config(args) -> int:
    changes = {
        key: value
        for key, value in (
            ("provider", args.provider),
            ("baseUrl", args.base_url),
            ("model", args.model),
            ("apiKey", args.api_key),
            ("temperature", args.temperature),
        )
        if value is not None
    }
    if changes:
        save_config(apply_settings(changes, {**DEFAULTS, **read_saved()}))
    info = public_settings(load_config())
    provider = info["provider"]
    unset = tr("（未设置）", "(not set)")
    print(f"{tr('配置文件', 'Config')}  {info['configPath']}")
    print(f"{tr('接口类型', 'Provider')}  {tr(providers.PROVIDER_LABELS[provider], provider)}")
    print(f"Base URL  {info['baseUrl'] or info['defaultBaseUrls'][provider] + tr('（默认）', ' (default)')}")
    print(f"{tr('模型', 'Model')}  {info['model'] or unset}")
    print(f"API Key  {info['keyHint'] or unset}")
    print(f"{tr('温度', 'Temperature')}  {info['temperature'] if info['temperature'] != '' else tr('（模型默认）', '(model default)')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="coco-stylecard",
        description=f"{BRAND}: extract reusable visual styles and measured color palettes from reference images.",
    )
    parser.add_argument("--version", action="version", version=f"{BRAND} {__version__}")
    sub = parser.add_subparsers(dest="command")

    def language_flag(p, choices=("zh", "en")):
        p.add_argument("-l", "--lang", choices=choices, default="zh", help="output language (default zh)")

    p = sub.add_parser("serve", help="start the web UI (default when no command is given)")
    language_flag(p)
    p.add_argument("--port", type=int, default=5178, help="port to listen on (default 5178, next free one if taken)")
    p.add_argument("--open", action="store_true", help="open the browser after starting")
    p.set_defaults(func=cmd_serve)

    def add_inputs(p):
        p.add_argument("paths", nargs="+", help="image files or folders")
        p.add_argument("--exclude", nargs=4, type=int, action="append", metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                       help="ignore a rectangle before cropping, repeatable")
        p.add_argument("--box", nargs=4, type=int, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
                       help="crop in oriented image pixels, right and bottom exclusive")
        p.add_argument("--detail", action="store_true", help="sample more pixels and preserve small vivid accents")
        p.add_argument("-r", "--recursive", action="store_true", help="include images in subfolders")
        p.add_argument("-n", "--count", type=_count, default="auto", help="number of colors: auto or 1-8")

    p = sub.add_parser("palette", help="measure palettes locally (no model, no network)")
    add_inputs(p)
    language_flag(p)
    p.add_argument("--card", type=Path, nargs="?", const=True, metavar="DIR",
                   help="also save a palette card PNG (next to each image, or into DIR)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_palette)

    p = sub.add_parser("extract", help="extract a style card with your vision model")
    add_inputs(p)
    language_flag(p, LANGUAGES)
    p.add_argument("--joint", action="store_true", help="extract one shared style from 2–4 images")
    p.add_argument("-d", "--describe", help="optional description of the image to guide the analysis")
    p.add_argument("-o", "--out", type=Path, nargs="?", const=True, metavar="DIR",
                   help="save <name>.stylecard.json and .png (next to each image, or into DIR)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("config", help="show or change the model settings")
    language_flag(p)
    p.add_argument("--provider", choices=sorted(providers.DEFAULT_BASE_URLS), help="API format")
    p.add_argument("--base-url", help="API base URL (empty string resets to the default)")
    p.add_argument("--model", help="vision model name")
    p.add_argument("--api-key", help="API key (stored in your user config directory)")
    p.add_argument("--temperature", help="0-2, or empty string for the model default")
    p.set_defaults(func=cmd_config)
    return parser


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # Piped output on Windows defaults to the ANSI code page, which cannot encode Chinese.
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower() not in ("utf-8", "utf8"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if not args.command:
        args = build_parser().parse_args(["serve", "--open"])
    try:
        with message_language(args.lang):
            return args.func(args)
    except (OSError, ValueError) as err:
        print(err, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
