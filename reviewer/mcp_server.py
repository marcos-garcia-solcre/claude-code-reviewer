#!/usr/bin/env python3
"""MCP server (stdio) "reviewer": a `review` tool Claude calls on its own initiative so a second
Claude, in a clean context, reviews a plan, a decision, changed files or the final work.

No dependencies: JSON-RPC 2.0 over stdin/stdout, one message per line.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import common as rc  # noqa: E402

TOOL = {
    "name": "review",
    "description": (
        f"Second-opinion reviewer: {rc.MODEL} in a fresh, isolated context (independent from the advisor). "
        "Call it on your own initiative: (1) after drafting a plan, before editing; (2) when choosing "
        "between approaches; (3) after a substantial change, passing the changed file paths; "
        "(4) before telling the user the task is done. It returns findings by severity: fix 'high' ones "
        "or explain why they are false positives; do NOT apply 'medium'/'low' ones on your own, ask the "
        "user (one question per suggestion). Takes ~5-20s."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["plan", "decision", "changes", "final"],
                     "description": "What is being reviewed."},
            "task": {"type": "string", "description": "The user's request, in their words (short)."},
            "content": {"type": "string", "description": "The plan, decision, or summary of what was done and verified."},
            "files": {"type": "array", "items": {"type": "string"},
                      "description": "Absolute paths of changed files; the reviewer reads their diff vs HEAD itself."},
            "cwd": {"type": "string", "description": "Project root, to load its CLAUDE.md rules."},
        },
        "required": ["kind", "content"],
    },
}

SYSTEM = {
    "plan": "You are a strict senior tech lead reviewing another AI agent's PLAN before it edits code. "
            "Flag wrong assumptions, missing steps, risky actions, wrong repo/file/endpoint, and conflicts with the user's rules.",
    "decision": "You are a strict senior tech lead reviewing another AI agent's technical DECISION. "
                "Flag a better alternative only if clearly better, plus risks and rule conflicts.",
    "changes": "You are a strict senior code reviewer reviewing CODE CHANGES another AI agent just made. "
               "Flag real bugs, security issues, data loss, contract mismatches and rule violations.",
    "final": "You are a strict reviewer checking whether another AI agent is really DONE. Compare its claims with the "
             "changes and the user's 'definition of done' rules; flag unverified claims, missing steps, and bugs.",
}


def review(args):
    kind = args.get("kind") if args.get("kind") in SYSTEM else "changes"
    files = [f for f in (args.get("files") or []) if isinstance(f, str)]
    skipped = [f for f in files if rc.is_secret(f)]
    diffs, partial = "", []
    for f in (f for f in files if not rc.is_secret(f)):
        d = rc.file_diff(f, max_chars=10**9)
        if not d:
            continue
        c = d if len(d) <= 15_000 else d[:15_000] + "\n... (truncated)\n"
        c = c[:max(0, 60_000 - len(diffs))]
        if len(c) < len(d) or "(file too large, skipped)" in d:
            partial.append(f)
        diffs += c
    user = (
        f"## User rules (CLAUDE.md)\n{rc.user_rules(args.get('cwd'))}\n\n"
        f"## User's request\n{(args.get('task') or '(not given)')[:3000]}\n\n"
        f"## Agent's {kind}\n{args.get('content', '')[:20_000]}\n\n"
        + (f"## Changed files\n{diffs}" if diffs else "")
    )
    t0 = time.time()
    try:
        content, usage = rc.ask(SYSTEM[kind] + "\n" + rc.JSON_CONTRACT, user, timeout=110)
        r = rc.parse_review(content)
    except Exception as e:
        rc.log(f"mcp kind={kind} error={type(e).__name__}")
        return f"{rc.LABEL} no disponible ({type(e).__name__}). Seguí sin esta revisión y avisale al usuario.", True
    findings = [f for f in r.get("findings") or [] if isinstance(f, dict)]
    rc.log(f"mcp kind={kind} files={len(files)} secs={round(time.time() - t0, 1)} findings={len(findings)} "
           f"tokens={usage.get('total_tokens')}")
    lines = [f"{rc.LABEL} — {kind}: {str(r.get('verdict') or '?').upper()} — {r.get('summary') or ''}"]
    lines += [rc.fmt(f) for f in findings] or ["(sin hallazgos)"]
    if skipped:
        lines.append(f"(No se enviaron {len(skipped)} archivo(s) sensibles.)")
    if partial:
        lines.append(f"(Revisados sólo en parte por tamaño: {', '.join(Path(f).name for f in partial)}; "
                     "lo que quedó después del corte no se revisó.)")
    return "\n".join(lines), False


def send(msg):
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        mid, method = req.get("id"), req.get("method")
        if mid is None:
            continue  # notification
        if method == "initialize":
            ver = (req.get("params") or {}).get("protocolVersion", "2025-06-18")
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": ver, "capabilities": {"tools": {}},
                "serverInfo": {"name": "reviewer", "version": "1.0.0"},
                "instructions": f"Use the `review` tool proactively as an independent reviewer ({rc.MODEL}, "
                                "fresh context), separate from the advisor.",
            }})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [TOOL]}})
        elif method == "tools/call":
            p = req.get("params") or {}
            if p.get("name") != "review":
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}})
                continue
            text, is_err = review(p.get("arguments") or {})
            send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": is_err}})
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}})


if __name__ == "__main__":
    main()
