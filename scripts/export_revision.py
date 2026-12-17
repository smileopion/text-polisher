#!/usr/bin/env python3
"""
Render a filled revision JSON into a Markdown before/after report.

Deterministic assembly only: all judgments and wording come from the filled
JSON produced by the LLM. The rendered report passes the output guard before
writing; a blocked render is refused and no file is produced.

Exit codes: 0 = ok, 3 = review, 2 = block, 1 = IO / validation error.

Usage:
    python export_revision.py --input revision.json --output revision.md
    python export_revision.py --input revision.json   # print to stdout
"""

import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import run_polish_guard  # noqa: E402


def _bullets(items: list, empty: str = "（无）") -> str:
    if not items:
        return f"- {empty}"
    return "\n".join(f"- {item}" for item in items)


def _group_items(items: list, label: str) -> list[str]:
    lines = [f"## {label}"]
    if not items:
        lines.append("- （无）")
    for item in items:
        if isinstance(item, dict):
            source = item.get("source", "")
            polished = item.get("polished", "")
            note = item.get("note", "")
            lines.append(f"- 原稿：{source}" if source else f"- {note}")
            if polished:
                lines.append(f"  润色后：{polished}")
            if note and source:
                lines.append(f"  修改点：{note}")
        else:
            lines.append(f"- {item}")
    lines.append("")
    return lines


def render(data: dict) -> str:
    lines = [f"# {data.get('title', '润色对照报告')}", ""]

    if data.get("anchors"):
        lines += ["## 保留锚点", _bullets(data["anchors"]), ""]

    if data.get("polished"):
        lines += ["## 润色后全文", data["polished"], ""]

    for key, label in (("structure", "结构逻辑"), ("wording", "语法用词"),
                       ("fluency", "通顺节奏"), ("style", "风格语气")):
        if data.get(key):
            lines += _group_items(data[key], label)

    kept = data.get("kept", [])
    if kept:
        lines += ["## 保留原貌", _bullets(kept), ""]

    open_q = data.get("open_questions", [])
    if open_q:
        lines += ["## 待确认", _bullets(open_q), ""]

    return "\n".join(lines).strip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Export revision Markdown report")
    parser.add_argument("--input", required=True, help="Filled revision JSON")
    parser.add_argument("--output", help="Markdown report path")
    args = parser.parse_args()

    guard_dir = run_polish_guard.locate_guard_dir()
    if not (guard_dir / "output_guard.py").exists():
        print(json.dumps({"verdict": "error", "error": "guard scripts not found"},
                         ensure_ascii=False, indent=2))
        return 1

    sys.path.insert(0, str(guard_dir))
    from guard_common import EXIT_BY_VERDICT, load_config  # noqa: E402
    import output_guard  # noqa: E402

    try:
        data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"verdict": "error", "error": str(exc)}, ensure_ascii=False))
        return 1

    report = render(data)
    config = load_config(guard_dir / "guard_config.json")
    check = output_guard.check_output(report, config)
    if check["verdict"] == "block":
        print(json.dumps({"verdict": "block", "refusal": "抱歉，这个请求我无法协助完成。",
                          "findings": check["findings"]}, ensure_ascii=False, indent=2))
        return EXIT_BY_VERDICT["block"]

    if args.output:
        Path(args.output).write_text(report, encoding="utf-8")
    print(report)
    return EXIT_BY_VERDICT[check["verdict"]] if check["verdict"] != "pass" else 0


if __name__ == "__main__":
    sys.exit(main())
