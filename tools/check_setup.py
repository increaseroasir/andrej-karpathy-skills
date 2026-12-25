#!/usr/bin/env python3
"""Read-only: counts known time and token wastes in this machine's Claude Code logs. Changes and sends nothing.

Usage: python3 tools/check_setup.py [days]     (default 21)
Prints FOUND, NOT FOUND or CAN'T CHECK with counts and dates, never the text of a command or chat.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import waste_guard  # noqa: E402

CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
BIG_CHAT = 150_000
REWRITTEN = re.compile(r"\A.{0,80}classifier gave no verdict.{0,40}a hook changed this call's input", re.S)
TIMED_OUT = re.compile(r"^Command (timed out after|did not complete within its)", re.M)
CHECKS = {
    "disk": "whole-disk searches",
    "build": "image builds in the foreground or without a time limit",
    "rewrite": "commands refused because a hook rewrote them in auto mode",
    "timeout": "commands that hit the time limit",
    "big": f"chats that grew past {BIG_CHAT:,} tokens",
}


def records(path):
    with open(path, encoding="utf-8", errors="ignore") as file:
        for line in file:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                yield record


def text_of(content):
    if isinstance(content, list):
        content = "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content or "")


def scan(path, since):
    """Return (kind, day) for each problem in one chat log."""
    found, bash_calls, largest = [], set(), (0, "")
    for record in records(path):
        day = str(record.get("timestamp") or "")[:10]
        message = record.get("message")
        if day < since or not isinstance(message, dict):
            continue
        usage = message.get("usage") or {}
        size = sum(usage.get(key) or 0 for key in
                   ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        largest = max(largest, (size, day))
        for block in message.get("content") if isinstance(message.get("content"), list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") == "Bash" and block.get("id") not in bash_calls:
                bash_calls.add(block.get("id"))
                call = block.get("input") or {}
                reason = waste_guard.check(str(call.get("command") or ""), call.get("run_in_background") is True,
                                           cwd=record.get("cwd") or "/unknown")
                if reason:
                    found.append(("disk" if reason == waste_guard.DISK else "build", day))
            if block.get("type") == "tool_result" and block.get("tool_use_id") in bash_calls:
                text = text_of(block.get("content"))
                if REWRITTEN.search(text):
                    found.append(("rewrite", day))
                elif TIMED_OUT.search(text[-600:]):
                    found.append(("timeout", day))
    if largest[0] > BIG_CHAT:
        found.append(("big", largest[1]))
    return found


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 21
    start = time.time() - days * 86400
    since = time.strftime("%Y-%m-%d", time.gmtime(start))
    logs = [path for path in (CLAUDE / "projects").glob("**/*.jsonl") if path.stat().st_mtime >= start]
    print(f"Claude Code logs since {since}: {len(logs)} files")
    results = [(kind, day, path) for path in logs for kind, day in scan(path, since)]
    for kind, label in CHECKS.items():
        hits = [(day, path) for found, day, path in results if found == kind]
        if not logs:
            print(f"CAN'T CHECK  {label}: no logs")
        elif hits:
            print(f"FOUND        {label}: {len(hits)} in {len({path for _, path in hits})} log files, "
                  f"latest {max(day for day, _ in hits)}")
        else:
            print(f"NOT FOUND    {label}")
    try:
        installed = "waste_guard.py" in (CLAUDE / "settings.json").read_text(encoding="utf-8")
        print(f"Hook that blocks the first two: {'installed' if installed else 'not installed'}")
    except OSError:
        print("Hook that blocks the first two: not installed (no settings file)")


if __name__ == "__main__":
    main()
