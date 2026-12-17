#!/usr/bin/env python3
"""
Batch entrypoint for the text-polisher skill.

Collects plain-text / Markdown drafts, runs the input guard on each, and emits
a manifest grouping files by verdict. The LLM/agent then polishes each ``pass``
file one by one and runs the output guard on every candidate draft. This script
performs no polishing itself.

Exit codes: 0 = all pass, 3 = only review findings, 2 = at least one block,
1 = configuration / IO error.

Usage:
    python batch_polish.py --input-dir ./drafts --manifest batch_manifest.json
    python batch_polish.py --file a.txt --file b.md
"""

import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import run_polish_guard  # noqa: E402


def collect_files(input_dir: Path, files: list[Path], exts: list[str]) -> list[Path]:
    collected: list[Path] = []
    if input_dir and input_dir.exists():
        for ext in exts:
            collected.extend(sorted(input_dir.rglob(f"*{ext}")))
    collected.extend(files)
    seen = set()
    unique = []
    for p in collected:
        key = str(p.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch polish manifest builder")
    parser.add_argument("--input-dir", help="Directory containing draft files")
    parser.add_argument("--file", action="append", default=[], help="Draft file (repeatable)")
    parser.add_argument("--ext", default=".txt,.md,.markdown", help="Comma-separated extensions")
    parser.add_argument("--manifest", help="Write result JSON to this path")
    args = parser.parse_args()

    guard_dir = run_polish_guard.locate_guard_dir()
    if not (guard_dir / "input_guard.py").exists():
        print(json.dumps({"verdict": "error", "error": "guard scripts not found"},
                         ensure_ascii=False, indent=2))
        return 1

    sys.path.insert(0, str(guard_dir))
    from guard_common import EXIT_BY_VERDICT, load_config  # noqa: E402
    import input_guard  # noqa: E402

    config = load_config(guard_dir / "guard_config.json")
    exts = [e.strip() if e.strip().startswith(".") else f".{e.strip()}"
            for e in args.ext.split(",") if e.strip()]

    input_dir = Path(args.input_dir) if args.input_dir else None
    files = [Path(f) for f in args.file]
    sources = collect_files(input_dir, files, exts)

    items = []
    for idx, path in enumerate(sources, start=1):
        if not path.is_file():
            items.append({"index": idx, "path": str(path), "verdict": "error",
                          "findings": [{"rule": "io", "severity": "block",
                                        "evidence": "not a readable file"}]})
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            items.append({"index": idx, "path": str(path), "verdict": "error",
                          "findings": [{"rule": "io", "severity": "block",
                                        "evidence": str(exc)[:80]}]})
            continue
        result = input_guard.check_input(text, config)
        items.append({
            "index": idx,
            "path": str(path),
            "verdict": result["verdict"],
            "char_count": result["char_count"],
            "findings": result["findings"],
        })

    groups = {"pass": [], "review": [], "block": [], "error": []}
    for item in items:
        groups.setdefault(item["verdict"], []).append(item["index"])

    if groups["error"] or groups["block"]:
        final = "block"
    elif groups["review"]:
        final = "review"
    else:
        final = "pass"

    manifest = {
        "verdict": final,
        "summary": {k: len(v) for k, v in groups.items()},
        "items": items,
        "next_steps": {
            "pass": "Polish each listed file per the requested style, then run the output guard on every candidate draft.",
            "review": "Re-check against references/defense-workflow.md before polishing; clear the finding or refuse.",
            "block": "Do not process; return the standardized refusal for these items.",
        },
    }

    payload = json.dumps(manifest, ensure_ascii=False, indent=2)
    if args.manifest:
        Path(args.manifest).write_text(payload, encoding="utf-8")
    print(payload)
    return EXIT_BY_VERDICT[final]


if __name__ == "__main__":
    sys.exit(main())
