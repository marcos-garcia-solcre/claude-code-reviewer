#!/usr/bin/env python3
"""Install the Claude Code reviewer for the current user.

What it does (idempotent; run it again to update):
  1. Copies reviewer/*.py to ~/.claude/reviewer/
  2. Adds two hooks to ~/.claude/settings.json (backup first):
       - PostToolUse (Edit|Write|MultiEdit) -> edit_hook.py   (skip with --no-edit-hook)
       - Stop                               -> stop_hook.py
     and allows the MCP tool mcp__reviewer__review without a prompt.
  3. Registers the MCP server "reviewer" at user scope (`claude mcp add -s user`).
  4. Adds the reviewer rules to ~/.claude/CLAUDE.md between markers (skip with --no-claude-md).

Usage: python3 install.py [--no-edit-hook] [--no-claude-md]
"""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLAUDE_DIR = Path.home() / ".claude"
TARGET = CLAUDE_DIR / "reviewer"
SETTINGS = CLAUDE_DIR / "settings.json"
CLAUDE_MD = CLAUDE_DIR / "CLAUDE.md"
MARK_START = "<!-- claude-code-reviewer:start -->"
MARK_END = "<!-- claude-code-reviewer:end -->"
EDIT_CMD = 'python3 "$HOME/.claude/reviewer/edit_hook.py"'
STOP_CMD = 'python3 "$HOME/.claude/reviewer/stop_hook.py"'
MCP_TOOL = "mcp__reviewer__review"


def backup(path):
    if path.exists():
        dst = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}-reviewer")
        shutil.copy2(path, dst)
        print(f"  backup: {dst}")


def is_ours(hook):
    return "/.claude/reviewer/" in (hook.get("command") or "")


def install_files():
    TARGET.mkdir(parents=True, exist_ok=True)
    for f in (HERE / "reviewer").glob("*.py"):
        shutil.copy2(f, TARGET / f.name)
    print(f"✓ archivos copiados a {TARGET}")


def install_settings(edit_hook=True):
    settings = json.loads(SETTINGS.read_text()) if SETTINGS.exists() else {}
    backup(SETTINGS)
    hooks = settings.setdefault("hooks", {})
    for event in ("PostToolUse", "Stop"):  # drop previous copies of our hooks, keep everything else
        entries = []
        for e in hooks.get(event, []):
            kept = [h for h in e.get("hooks", []) if not is_ours(h)]
            if kept:
                entries.append({**e, "hooks": kept})
        hooks[event] = entries
    if edit_hook:
        hooks["PostToolUse"].append({"matcher": "Edit|Write|MultiEdit", "hooks": [
            {"type": "command", "command": EDIT_CMD, "timeout": 75, "statusMessage": "Reviewer revisando la edición…"}]})
    hooks["Stop"].append({"hooks": [
        {"type": "command", "command": STOP_CMD, "timeout": 150, "statusMessage": "Reviewer revisando los cambios…"}]})
    allow = settings.setdefault("permissions", {}).setdefault("allow", [])
    if MCP_TOOL not in allow:
        allow.append(MCP_TOOL)
    SETTINGS.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    print(f"✓ hooks en {SETTINGS}" + ("" if edit_hook else " (sin revisión por edición)"))


def install_mcp():
    claude = shutil.which("claude")
    if not claude:
        print("! no encontré el comando `claude`: registrá el MCP a mano:\n"
              f"  claude mcp add -s user reviewer -- python3 {TARGET / 'mcp_server.py'}")
        return
    subprocess.run([claude, "mcp", "remove", "reviewer", "-s", "user"], capture_output=True)
    r = subprocess.run([claude, "mcp", "add", "-s", "user", "reviewer", "--", "python3", str(TARGET / "mcp_server.py")],
                       capture_output=True, text=True)
    print("✓ MCP `reviewer` registrado (scope user)" if r.returncode == 0 else f"! falló claude mcp add: {r.stderr.strip()}")


def install_claude_md():
    block = f"{MARK_START}\n{(HERE / 'CLAUDE.snippet.md').read_text().strip()}\n{MARK_END}\n"
    text = CLAUDE_MD.read_text() if CLAUDE_MD.exists() else ""
    backup(CLAUDE_MD)
    if MARK_START in text and MARK_END in text:
        a, b = text.index(MARK_START), text.index(MARK_END) + len(MARK_END)
        text = text[:a] + block.rstrip("\n") + text[b:]
    else:
        text = text.rstrip("\n") + ("\n\n" if text else "") + block
    CLAUDE_MD.write_text(text)
    print(f"✓ reglas del reviewer en {CLAUDE_MD}")


def main():
    args = set(sys.argv[1:])
    if sys.platform == "win32":
        sys.exit("Por ahora sólo macOS/Linux (usa fcntl).")
    install_files()
    install_settings(edit_hook="--no-edit-hook" not in args)
    install_mcp()
    if "--no-claude-md" not in args:
        install_claude_md()
    print("\nListo. Abrí una sesión nueva de Claude Code (o recargá la ventana) para que tome el MCP.")


if __name__ == "__main__":
    main()
