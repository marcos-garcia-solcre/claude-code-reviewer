#!/usr/bin/env python3
"""Stop hook: the reviewer checks everything Claude changed in the turn (generate -> review -> fix loop).

- Collects the files THIS session touched (Edit/Write/MultiEdit/NotebookEdit in the transcript,
  subagents included), builds their diff vs HEAD (or full content if new / outside git) and sends it
  to the reviewer together with the user's CLAUDE.md rules and Claude's final message.
- "high" findings block the Stop: Claude must fix them (or explain why they are false positives).
- medium/low findings (from this review and from every edit during the turn) are not applied: the
  Stop is blocked once so Claude asks the user, one question per suggestion, which ones to apply.
- Loop guard: the same diff is never reviewed twice; at most REVIEW_MAX_ROUNDS blocks per session.
- Fail-open: timeout or unreadable answer -> never blocks for that, just warns.
- Never sends .env*, keys or certificates. Never logs contents or secrets.

Env: REVIEW_DISABLE=1, REVIEW_TIMEOUT (default 110 s, below the hook timeout), REVIEW_MAX_ROUNDS (3).
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import common as rc  # noqa: E402

TIMEOUT = int(os.environ.get("REVIEW_TIMEOUT", "110"))
MAX_ROUNDS = int(os.environ.get("REVIEW_MAX_ROUNDS", "3"))
MAX_DIFF_CHARS = 60_000
MAX_FILE_CHARS = 15_000
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}

SYSTEM_PROMPT = f"""You are a strict senior code reviewer.
Another AI agent (Claude) just made the changes below. Review ONLY those changes.
Look for: real bugs, broken logic, security issues (injection, secrets, authz), data loss,
API contract mismatches, missing error handling that will crash, and clear violations of the
user's rules (given below). Do NOT report style nits or speculative concerns.
Also check the agent's final message: flag it if it claims something the diff contradicts.
{rc.JSON_CONTRACT}"""


def out(obj):
    print(json.dumps(obj, ensure_ascii=False))


def touched_files(transcript_path):
    """Files touched by Edit/Write in the session transcript and its subagents' transcripts."""
    if not transcript_path:
        return []
    tp = Path(transcript_path)
    sources = [tp]
    sub_dir = tp.with_suffix("") / "subagents"
    if sub_dir.is_dir():
        sources += sorted(sub_dir.glob("*.jsonl"))
    files = []
    for src in sources:
        try:
            lines = src.read_text(errors="replace").splitlines()
        except Exception:
            continue
        for line in lines:
            if '"tool_use"' not in line:
                continue
            try:
                entry = json.loads(line)
            except Exception:
                continue
            content = (entry.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in EDIT_TOOLS:
                    inp = block.get("input") or {}
                    fp = inp.get("file_path") or inp.get("notebook_path")
                    if fp and fp not in files:
                        files.append(fp)
    return files


def ask_pending_or(session, warning=None):
    """If there are suggestions not yet asked, block so Claude asks the user. Returns True if it blocked."""
    pending = rc.pop_pending(session)
    if pending:
        reason = rc.ask_user_reason(pending)
        result = {"decision": "block"}
        if warning:
            reason = f"AVISO: {warning} Decíselo al usuario.\n\n" + reason
            result["systemMessage"] = f"{rc.LABEL}: {warning}"
        result["reason"] = reason
        out(result)
    return bool(pending)


def main():
    if rc.disabled():
        return
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    session = data.get("session_id") or "unknown"
    cwd = data.get("cwd") or os.getcwd()

    files = [f for f in touched_files(data.get("transcript_path")) if not rc.is_skipped(f)]
    secret = [f for f in files if rc.is_secret(f)]
    files = [f for f in files if not rc.is_secret(f)]
    full = [(f, d) for f, d in ((f, rc.file_diff(f, max_chars=10**9)) for f in files) if d]
    if not full:
        ask_pending_or(session)
        return
    chunks, partial, total = [], [], 0
    for f, d in full:  # cap per file and in total; remember what was not reviewed completely
        c = d
        if len(c) > MAX_FILE_CHARS:
            c = c[:MAX_FILE_CHARS] + f"\n... (truncated, {len(d) - MAX_FILE_CHARS} more chars)\n"
        if total + len(c) > MAX_DIFF_CHARS:
            c = c[:max(0, MAX_DIFF_CHARS - total)] + "\n... (whole diff truncated)\n"
        if len(c) < len(d) or "(file too large, skipped)" in d:
            partial.append(f)
        if total < MAX_DIFF_CHARS:
            chunks.append(c)
            total += len(c)
    diff = "".join(chunks)

    rc.STATE_DIR.mkdir(parents=True, exist_ok=True)
    state_file = rc.STATE_DIR / f"{rc.safe_id(session)}.json"
    try:
        state = json.loads(state_file.read_text())
    except Exception:
        state = {"rounds": 0, "sigs": []}
    sig = hashlib.sha256("".join(d for _, d in full).encode()).hexdigest()  # whole diff, not the truncated one
    if sig in state.get("sigs", []):
        ask_pending_or(session)  # diff already reviewed; still ask what the edits left pending
        return

    last_msg = (data.get("last_assistant_message") or "")[:3000]
    user_msg = (
        f"## User rules (CLAUDE.md)\n{rc.user_rules(cwd)}\n\n"
        f"## Agent's final message this turn\n{last_msg or '(none)'}\n\n"
        f"## Changes ({len(chunks)} file(s))\n{diff}"
    )

    t0 = time.time()
    try:
        content, usage = rc.ask(SYSTEM_PROMPT, user_msg, timeout=TIMEOUT)
        review = rc.parse_review(content)
    except Exception as e:
        rc.log(f"stop session={session} files={len(chunks)} error={type(e).__name__}")
        warning = f"la revisión final del diff no se pudo hacer ({type(e).__name__}); quedó sin revisar."
        if not ask_pending_or(session, warning):
            out({"systemMessage": f"{rc.LABEL}: {warning}"})
        return
    secs = round(time.time() - t0, 1)
    state.setdefault("sigs", []).append(sig)  # only a successful review marks the diff as reviewed
    state["sigs"] = state["sigs"][-20:]
    state_file.write_text(json.dumps(state))

    high, rest = rc.split_findings(review)
    rc.log(f"stop session={session} files={len(chunks)} secs={secs} high={len(high)} other={len(rest)} "
           f"tokens={usage.get('total_tokens')} round={state['rounds']}")
    note_secret = (f"\n(No se enviaron {len(secret)} archivo(s) sensibles: "
                   f"{', '.join(Path(s).name for s in secret)})") if secret else ""
    if partial:
        note_secret += (f"\n(Revisados sólo en parte por tamaño: {', '.join(Path(f).name for f in partial)}; "
                        "lo que quedó después del corte no se revisó.)")

    if high and state["rounds"] < MAX_ROUNDS:
        state["rounds"] += 1
        state_file.write_text(json.dumps(state))
        rc.add_pending(session, rest, "stop")  # asked once nothing serious is left
        out({"decision": "block", "reason": (
            f"{rc.LABEL} (ronda {state['rounds']}/{MAX_ROUNDS}) encontró problemas graves en lo que "
            f"cambiaste:\n\n" + "\n".join(rc.fmt(f) for f in high) +
            "\n\nVerificá cada hallazgo contra el código. Si es real, corregilo. Si es un falso positivo, "
            "explicale al usuario por qué y terminá: el mismo diff no se vuelve a revisar. "
            "(Las sugerencias no bloqueantes se le van a preguntar al usuario al final; no las apliques ahora.)"
            + note_secret)})
        return

    if high:  # round cap reached: warn about the serious ones and keep the suggestions visible
        rc.add_pending(session, rest, "stop")
        pending = rc.pop_pending(session)
        msg = (f"{rc.LABEL}: tope de {MAX_ROUNDS} rondas alcanzado; quedan {len(high)} hallazgo(s) graves "
               f"sin resolver:\n" + "\n".join(rc.fmt(f) for f in high))
        if pending:
            msg += "\n\nSugerencias no bloqueantes sin decidir:\n" + "\n".join(rc.fmt(f) for f in pending)
        out({"systemMessage": msg + note_secret})
        return

    rc.add_pending(session, rest, "stop")
    pending = rc.pop_pending(session)
    if pending:
        out({"decision": "block", "reason": rc.ask_user_reason(pending) + note_secret})
    else:
        out({"systemMessage": f"{rc.LABEL}: ✓ sin hallazgos en {len(chunks)} archivo(s) ({secs}s)." + note_secret})


if __name__ == "__main__":
    main()
