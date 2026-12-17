#!/usr/bin/env python3
"""
Controlled self-iteration channel for the text-polisher skill.

Safety boundary (mirrors dialogue-defense-guard's review-gated, offline-first
updater):
  - Network is disabled: proposals are local files only, no fetch.
  - Only whitelisted prompt/playbook resources may be rewritten.
  - Skill code (.py), the defense guard skill, guard config and wordlists are
    locked and must never be self-modified.
  - A proposal must pass schema + sha256 checks; apply backs up, runs the
    bundled test suite, and rolls back on any failure.
  - Code changes or any guard relaxation require explicit human approval
    outside this script.

Subcommands:
    status                 Show version, policy, writable/locked targets, log.
    dry-run --proposal p.json   Validate proposal, show planned writes.
    apply --proposal p.json [--yes]  Stage, test, activate; roll back on failure.

Exit codes: 0 = ok, 1 = validation / test / IO error.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
STATE_PATH = SKILL_DIR / "assets" / "skill_state.json"
BACKUP_DIR = SKILL_DIR / "assets" / ".iteration_backup"
TEST_FILE = SKILL_DIR / "scripts" / "test_polish_guard.py"

WRITABLE = {
    "assets/polish_templates.md",
    "references/polish-playbooks.md",
    "references/style-adaptation.md",
}
LOCKED_GLOBS = ("scripts/", "../dialogue-defense-guard/")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_state() -> dict:
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def _save_state(state: dict) -> None:
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                          encoding="utf-8")


def _resolve_target(rel: str) -> Path:
    target = (SKILL_DIR / rel).resolve()
    skill_root = SKILL_DIR.resolve()
    if skill_root not in target.parents and target != skill_root:
        raise ValueError(f"target escapes skill dir: {rel}")
    return target


def _validate_proposal(proposal: dict) -> list[dict]:
    if not isinstance(proposal, dict):
        raise ValueError("proposal must be an object")
    changes = proposal.get("changes")
    if not isinstance(changes, list) or not changes:
        raise ValueError("proposal.changes must be a non-empty list")
    staged = []
    for item in changes:
        rel = item.get("path", "")
        if rel not in WRITABLE:
            raise ValueError(f"target not writable by self-iteration: {rel}")
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError(f"{rel}: content must be a non-empty string")
        expected = item.get("sha256")
        if not expected:
            raise ValueError(f"{rel}: missing sha256")
        actual = _sha256_text(content)
        if actual != expected:
            raise ValueError(f"{rel}: sha256 mismatch")
        staged.append({"path": rel, "content": content, "sha256": actual})
    return staged


def _run_tests() -> tuple[bool, str]:
    proc = subprocess.run(
        [sys.executable, str(TEST_FILE)],
        capture_output=True, text=True, encoding="utf-8",
    )
    return proc.returncode == 0, (proc.stdout + proc.stderr).strip()


def cmd_status() -> int:
    state = _load_state()
    print(json.dumps({
        "version": state["version"],
        "policy": state["policy"],
        "writable_targets": sorted(WRITABLE),
        "locked_targets": state["locked_targets"],
        "last_log": state["iteration_log"][-1] if state["iteration_log"] else None,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_dry_run(proposal_path: str) -> int:
    proposal = json.loads(Path(proposal_path).read_text(encoding="utf-8"))
    staged = _validate_proposal(proposal)
    plan = [{"path": s["path"], "chars": len(s["content"]), "sha256": s["sha256"]}
            for s in staged]
    print(json.dumps({"channel": "offline-local", "planned_changes": plan,
                      "note": "dry-run: nothing written; apply requires tests to pass."},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_apply(proposal_path: str, assume_yes: bool) -> int:
    proposal = json.loads(Path(proposal_path).read_text(encoding="utf-8"))
    staged = _validate_proposal(proposal)
    state = _load_state()

    if not assume_yes:
        plan = [{"path": s["path"], "chars": len(s["content"])} for s in staged]
        print(json.dumps({"plan": plan}, ensure_ascii=False, indent=2))
        confirm = input("Apply this self-iteration? [y/N] ").strip().lower()
        if confirm != "y":
            print("aborted.")
            return 1

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = BACKUP_DIR / stamp
    backup.mkdir(parents=True, exist_ok=True)
    previous: dict[str, Path] = {}
    try:
        for item in staged:
            target = _resolve_target(item["path"])
            if target.exists():
                rel_backup = backup / item["path"]
                rel_backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, rel_backup)
                previous[item["path"]] = target
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item["content"], encoding="utf-8")

        ok, log = _run_tests()
        if not ok:
            raise ValueError("bundled tests failed after stage; rolled back.\n" + log)

        state["version"] = proposal.get("proposal_version", state["version"])
        state["iteration_log"].append({
            "version": state["version"],
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "actor": "self-update proposal",
            "reason": proposal.get("reason", ""),
            "files": [s["path"] for s in staged],
            "tests": "pass",
        })
        _save_state(state)
        print(json.dumps({"applied": True, "version": state["version"],
                          "backup": str(backup)}, ensure_ascii=False, indent=2))
        return 0
    except Exception:
        for rel, target in previous.items():
            rel_backup = backup / rel
            if rel_backup.exists():
                shutil.copy2(rel_backup, target)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Controlled skill self-iteration")
    parser.add_argument("command", choices=["status", "dry-run", "apply"])
    parser.add_argument("--proposal", help="Local proposal JSON path")
    parser.add_argument("--yes", action="store_true", help="Skip confirmation")
    args = parser.parse_args()

    try:
        if args.command == "status":
            return cmd_status()
        if not args.proposal:
            raise ValueError("--proposal is required for this command")
        if args.command == "dry-run":
            return cmd_dry_run(args.proposal)
        return cmd_apply(args.proposal, args.yes)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"verdict": "error", "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
