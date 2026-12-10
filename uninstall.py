#!/usr/bin/env python3
"""Uninstall the Claude Code reviewer: removes its hooks, MCP server, CLAUDE.md block and files.
Backs up settings.json and CLAUDE.md first. Keeps the logs in ~/.claude/reviewer-state/ (delete by hand).

Usage: python3 uninstall.py
"""
import json
import shutil
import subprocess

from install import CLAUDE_MD, MARK_END, MARK_START, MCP_TOOL, SETTINGS, TARGET, backup, is_ours


def main():
    if SETTINGS.exists():
        settings = json.loads(SETTINGS.read_text())
        backup(SETTINGS)
        hooks = settings.get("hooks", {})
        for event in list(hooks):
            entries = []
            for e in hooks[event]:
                kept = [h for h in e.get("hooks", []) if not is_ours(h)]
                if kept:
                    entries.append({**e, "hooks": kept})
            hooks[event] = entries
        allow = settings.get("permissions", {}).get("allow", [])
        if MCP_TOOL in allow:
            allow.remove(MCP_TOOL)
        SETTINGS.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
        print(f"✓ hooks quitados de {SETTINGS}")
    claude = shutil.which("claude")
    if claude:
        subprocess.run([claude, "mcp", "remove", "reviewer", "-s", "user"], capture_output=True)
        print("✓ MCP `reviewer` quitado")
    if CLAUDE_MD.exists():
        text = CLAUDE_MD.read_text()
        if MARK_START in text and MARK_END in text:
            backup(CLAUDE_MD)
            a, b = text.index(MARK_START), text.index(MARK_END) + len(MARK_END)
            CLAUDE_MD.write_text((text[:a].rstrip("\n") + "\n" + text[b:].lstrip("\n")).rstrip("\n") + "\n")
            print(f"✓ bloque quitado de {CLAUDE_MD}")
    if TARGET.exists():
        shutil.rmtree(TARGET)
        print(f"✓ borrado {TARGET}")


if __name__ == "__main__":
    main()
