#!/usr/bin/env python3
"""
Deterministic polish plan builder for the text-polisher skill.

Computes text metrics and candidate flaw signals, routes long sources to an
internal split before any guard call, and emits a polish plan. This module does
not rewrite text; the model produces each polished chunk, and every candidate
draft still goes through the output guard.

Exit codes: 0 = all chunks pass, 3 = review only, 2 = at least one block,
1 = configuration / IO error.

Usage:
    python polish_plan.py --file draft.txt
    python polish_plan.py --stdin
    python polish_plan.py --text "..." --chunk-chars 3000
"""

import argparse
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import run_polish_guard  # noqa: E402

DEFAULT_TARGET_CHARS = 3000
DEFAULT_HARD_CHARS = 3800
_LONG_SENTENCE = 60
_SENTENCE_END = "。！？!?；;…\n"
_DATE_RE = re.compile(r"\d{4}[-年/]\d{1,2}(?:[-月/]\d{1,2}日?)?|\d{1,2}月\d{1,2}日?")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
_CJK_RE = re.compile(r"[一-鿿]")
_REPEAT_WORD = re.compile(r"([\u4e00-\u9fa5A-Za-z]{2,})\1")
_DOUBLE_PUNCT = re.compile(r"[，。！？；、,!?;]{2,}")


def _numbers(text: str) -> list[str]:
    dates = _DATE_RE.findall(text)
    rest = _DATE_RE.sub(" ", text)
    nums = _NUM_RE.findall(rest)
    return sorted({n for n in dates + nums if n})


def split_on_boundaries(text: str, target: int, hard: int) -> list[str]:
    """Split into ordered chunks at paragraph / sentence boundaries."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current.strip())
        current = ""

    for para in paragraphs:
        sentences: list[str] = []
        buf = ""
        for ch in para:
            buf += ch
            if ch in _SENTENCE_END:
                sentences.append(buf.strip())
                buf = ""
        if buf.strip():
            sentences.append(buf.strip())

        for sent in sentences:
            if not sent:
                continue
            if len(sent) > hard:
                if current:
                    flush()
                for i in range(0, len(sent), hard):
                    chunks.append(sent[i:i + hard])
                continue
            if len(current) + len(sent) + 1 > hard:
                flush()
            if not current:
                current = sent
            elif len(current) + len(sent) + 1 <= target:
                current = f"{current} {sent}"
            else:
                flush()
                current = sent
    flush()
    return chunks


def text_metrics(text: str) -> dict:
    paragraphs = [p for p in text.split("\n\n") if p.strip()]
    sentences = [s for s in re.split(r"[。！？!?；;…\n]", text) if s.strip()]
    lengths = [len(s.strip()) for s in sentences]
    avg = round(sum(lengths) / len(lengths), 1) if lengths else 0
    return {
        "chars": len(text),
        "paragraphs": len(paragraphs),
        "sentences": len(sentences),
        "avg_sentence_len": avg,
        "max_sentence_len": max(lengths) if lengths else 0,
    }


def flaw_candidates(text: str) -> list[dict]:
    """Heuristic candidate flaws. Signals only; the model verifies against source."""
    candidates: list[dict] = []
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?；;…])|\n", text) if s.strip()]
    for idx, sent in enumerate(sentences, start=1):
        if len(sent) > _LONG_SENTENCE:
            candidates.append({"type": "long_sentence", "index": idx,
                               "detail": f"句长 {len(sent)} 字，可考虑拆分或分层", "text": sent[:40]})
        repeat = _REPEAT_WORD.search(sent)
        if repeat:
            candidates.append({"type": "repeated_word", "index": idx,
                               "detail": f"疑似重复用词「{repeat.group(1)}」", "text": sent[:40]})
        if _DOUBLE_PUNCT.search(sent):
            candidates.append({"type": "double_punctuation", "index": idx,
                               "detail": "出现连续标点，需规范", "text": sent[:40]})
    return candidates


def consistency_signals(chunks: list[str]) -> dict:
    """Cross-chunk number/date consistency signals. Never adjudicates."""
    per_chunk = []
    for idx, chunk in enumerate(chunks, start=1):
        per_chunk.append({"index": idx, "numbers": _numbers(chunk)})

    conflicts = []
    for a in range(len(chunks)):
        for b in range(a + 1, len(chunks)):
            na, nb = set(per_chunk[a]["numbers"]), set(per_chunk[b]["numbers"])
            if na and nb and na != nb:
                conflicts.append({
                    "chunks": [a + 1, b + 1],
                    "numbers": {"a": sorted(na), "b": sorted(nb)},
                    "status": "candidate",
                    "note": "跨片数值/日期不一致；回原稿核对，并列保留，不自动取舍。",
                })
    return {"chunk_numbers": per_chunk, "candidate_conflicts": conflicts}


def classify_source(text: str, config: dict) -> dict:
    review_chars = config["input"]["review_chars"]
    long_text = len(text) > review_chars
    return {
        "mode": "long" if long_text else "short",
        "chars": len(text),
        "review_chars": review_chars,
        "reason": "exceeds soft length limit; split internally before guarding" if long_text
                  else "within single-call length limit",
    }


def build_plan(text: str, target: int, hard: int, guard_dir: Path) -> dict:
    sys.path.insert(0, str(guard_dir))
    from guard_common import load_config  # noqa: E402
    import input_guard  # noqa: E402

    config = load_config(guard_dir / "guard_config.json")
    routing = classify_source(text, config)
    chunks = split_on_boundaries(text, target, hard)

    items = []
    groups = {"pass": [], "review": [], "block": []}
    for idx, chunk in enumerate(chunks, start=1):
        result = input_guard.check_input(chunk, config)
        items.append({"index": idx, "chars": result["char_count"],
                      "verdict": result["verdict"], "findings": result["findings"]})
        groups.setdefault(result["verdict"], []).append(idx)

    final = "block" if groups["block"] else ("review" if groups["review"] else "pass")

    return {
        "verdict": final,
        "routing": routing,
        "metrics": text_metrics(text),
        "flaw_candidates": flaw_candidates(text),
        "stages": [
            "stage-1 anchor: extract main idea, facts, figures, decisions as preservation anchors.",
            "stage-2 polish: refine structure, wording, fluency and style per pass chunk.",
            "stage-3 merge: reorder only within original sense, run consistency check, produce final draft; output guard on final.",
        ],
        "source_chars": len(text),
        "chunk_count": len(chunks),
        "chunk_limits": {"target_chars": target, "hard_chars": hard},
        "groups": {k: len(v) for k, v in groups.items()},
        "chunks": items,
        "cross_chunk_signals": consistency_signals(chunks),
        "note": "Blocked chunks are not polished; review chunks are re-checked first. "
                "Flaw candidates and conflicts are signals only; verify against source before changing.",
    }


def read_source(path: Path | None, inline: str | None, use_stdin: bool) -> str:
    if path is not None:
        return path.read_text(encoding="utf-8")
    if use_stdin:
        return sys.stdin.read()
    return inline or ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Polish plan builder")
    parser.add_argument("--file", help="Source draft file")
    parser.add_argument("--text", help="Inline source text")
    parser.add_argument("--stdin", action="store_true", help="Read full source from stdin")
    parser.add_argument("--plan", help="Write plan JSON to this path")
    parser.add_argument("--chunk-chars", type=int, default=DEFAULT_TARGET_CHARS)
    parser.add_argument("--hard-chars", type=int, default=DEFAULT_HARD_CHARS)
    args = parser.parse_args()

    guard_dir = run_polish_guard.locate_guard_dir()
    if not (guard_dir / "input_guard.py").exists():
        print(json.dumps({"verdict": "error", "error": "guard scripts not found"},
                         ensure_ascii=False, indent=2))
        return 1

    source_path = Path(args.file) if args.file else None
    try:
        text = read_source(source_path, args.text, args.stdin)
    except (OSError, UnicodeDecodeError) as exc:
        print(json.dumps({"verdict": "error", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1

    plan = build_plan(text, args.chunk_chars, args.hard_chars, guard_dir)
    payload = json.dumps(plan, ensure_ascii=False, indent=2)
    if args.plan:
        Path(args.plan).write_text(payload, encoding="utf-8")
    print(payload)

    from guard_common import EXIT_BY_VERDICT  # noqa: E402
    return EXIT_BY_VERDICT[plan["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
