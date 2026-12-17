#!/usr/bin/env python3
"""
Style label resolution for the text-polisher skill.

Deterministic only: maps a user style label (or a scene default) onto the five
style knobs and a preset pack. The actual rewrite is produced by the model;
this module never edits source text itself.

Knob order: tone, person, rhythm, energy, expertise.
"""

import argparse
import json
import sys
from pathlib import Path

PRESETS = {
    "formal": {
        "label_zh": "正式",
        "knobs": {"tone": "formal", "person": "first_plural", "rhythm": "expansive",
                  "energy": "restrained", "expertise": "professional"},
        "notes": "用词严谨、句式完整，无网络用语；适合公文、对外函件、声明。",
    },
    "lively": {
        "label_zh": "活泼",
        "knobs": {"tone": "friendly", "person": "first", "rhythm": "short",
                  "energy": "bright", "expertise": "general"},
        "notes": "短句、有温度、情绪上扬；适合笔记、活动推荐、生活类文案。",
    },
    "professional": {
        "label_zh": "专业",
        "knobs": {"tone": "neutral", "person": "third", "rhythm": "expansive",
                  "energy": "restrained", "expertise": "professional"},
        "notes": "术语与数据驱动，表述客观；适合方案、报告、技术说明。",
    },
    "warm": {
        "label_zh": "亲切",
        "knobs": {"tone": "friendly", "person": "first", "rhythm": "mixed",
                  "energy": "warm", "expertise": "general"},
        "notes": "共情陪伴、语气柔和；适合私信、关怀类、生活方式文案。",
    },
    "concise": {
        "label_zh": "简洁",
        "knobs": {"tone": "neutral", "person": "second", "rhythm": "short",
                  "energy": "restrained", "expertise": "balanced"},
        "notes": "去冗余、短句直给；适合通知、摘要、产品卖点。",
    },
    "rigorous": {
        "label_zh": "严谨",
        "knobs": {"tone": "formal", "person": "third", "rhythm": "expansive",
                  "energy": "restrained", "expertise": "professional"},
        "notes": "限定清晰、措辞克制；适合合同条款、制度、评审意见。",
    },
    "neutral": {
        "label_zh": "中性",
        "knobs": {"tone": "neutral", "person": "second", "rhythm": "mixed",
                  "energy": "restrained", "expertise": "balanced"},
        "notes": "清晰为上、不偏不倚；通用默认风格。",
    },
}

# Alias words mapped to preset keys. Substring match on lowercased label.
ALIASES = {
    "formal": ["正式", "庄重", "公文", "书面", "formal", "official"],
    "lively": ["活泼", "欢快", "热情", "种草", "lively", "cheerful", "bubbly"],
    "professional": ["专业", "行业", "技术", "professional", "expert"],
    "warm": ["亲切", "温暖", "闺蜜", "友好", "warm", "friendly", "warmth"],
    "concise": ["简洁", "简练", "精炼", "直白", "short", "concise", "brief"],
    "rigorous": ["严谨", "严谨", "规范", "审慎", "rigorous", "strict"],
    "neutral": ["中性", "客观", "平实", "neutral", "plain"],
}

SCENE_DEFAULTS = {
    "email": "formal",
    "official": "rigorous",
    "speech": "formal",
    "wechat": "neutral",
    "note": "warm",
    "product": "concise",
    "technical": "professional",
}


def resolve_style(label: str | None, scene: str | None = None) -> dict:
    """Resolve a style label to a preset pack.

    Unknown labels fall back to the scene default, then to neutral. The
    fallback flag marks that no explicit preset matched, so the caller can
    note the default was assumed.
    """
    key = None
    matched_alias = None
    normalized = (label or "").strip().lower()
    if normalized:
        for preset, words in ALIASES.items():
            if any(w.lower() in normalized for w in words):
                key = preset
                matched_alias = next(w for w in words if w.lower() in normalized)
                break

    fallback = False
    if key is None:
        scene_key = (scene or "").strip().lower()
        key = SCENE_DEFAULTS.get(scene_key, "neutral")
        fallback = True

    preset = PRESETS[key]
    return {
        "preset": key,
        "label_zh": preset["label_zh"],
        "knobs": preset["knobs"],
        "matched_alias": matched_alias,
        "fallback": fallback,
        "notes": preset["notes"],
        "preserved": ["事实", "数据", "日期", "人名机构名", "术语与品牌名", "原稿立场"],
    }


def build_skeleton(label: str | None, scene: str | None, source: str) -> dict:
    """Deterministic polish skeleton: resolved style + preservation anchors."""
    style = resolve_style(label, scene)
    return {
        "style": style,
        "source_chars": len(source),
        "anchors": {
            "must_keep": style["preserved"],
            "must_not_add": ["原稿没有的观点", "新增数据", "虚构资质或承诺"],
        },
        "note": "骨架仅提供风格与保留约束；实际润色由模型按 polish-playbooks 执行。",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Resolve polish style preset")
    parser.add_argument("--style", help="User style label")
    parser.add_argument("--scene", help="Source scene")
    parser.add_argument("--text", help="Source text (length only)")
    args = parser.parse_args()

    skeleton = build_skeleton(args.style, args.scene, args.text or "")
    print(json.dumps(skeleton, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
