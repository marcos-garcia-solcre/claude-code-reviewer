#!/usr/bin/env python3
"""PostToolUse hook (Edit|Write|MultiEdit): the reviewer checks each edit right after it happens.

- Reviews the concrete change (old/new strings or written content) plus the whole-file diff vs HEAD.
- high -> returned to Claude as a block (the edit is already done: Claude must fix it now).
- medium/low -> stored as pending; at the end of the turn the Stop hook makes Claude ask the user
  which ones to apply. pass -> silent.
- Fail-open and silent if the reviewer does not answer (the Stop hook still reviews at the end).
- Skips secrets, binaries, lockfiles and files that are not code/config.
Env: REVIEW_EDIT_DISABLE=1 (only this hook), REVIEW_DISABLE=1 (everything), REVIEW_EDIT_TIMEOUT (60 s).
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import common as rc  # noqa: E402

CODE_EXT = {".ts", ".tsx", ".js", ".mjs", ".cjs", ".jsx", ".php", ".py", ".html", ".scss", ".css",
            ".sql", ".prisma", ".tf", ".yml", ".yaml", ".sh", ".go", ".java", ".kt", ".swift", ".vue",
            ".json", ".rb", ".cs", ".rs"}
TIMEOUT = int(os.environ.get("REVIEW_EDIT_TIMEOUT", "60"))

SYSTEM = ("You are a strict senior code reviewer. Another AI agent just made ONE edit to a file, possibly "
          "mid-task (the work may be intentionally incomplete — do not flag missing pieces that are obviously "
          "coming next). Flag only real bugs, security issues, data loss, broken contracts and explicit "
          "violations of the user's rules in THIS edit.\n" + rc.JSON_CONTRACT)


def main():
    if rc.disabled() or os.environ.get("REVIEW_EDIT_DISABLE") == "1":
        return
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    inp = data.get("tool_input") or {}
    fp = inp.get("file_path") or ""
    if not fp or rc.is_secret(fp) or rc.is_skipped(fp) or Path(fp).suffix.lower() not in CODE_EXT:
        return

    if "content" in inp:
        edit = f"(Write: whole file)\n{inp['content'][:15_000]}"
    elif "edits" in inp:
        edit = "\n\n".join(f"- OLD:\n{e.get('old_string', '')}\n+ NEW:\n{e.get('new_string', '')}"
                           for e in inp["edits"])[:15_000]
    else:
        edit = f"- OLD:\n{inp.get('old_string', '')}\n+ NEW:\n{inp.get('new_string', '')}"[:15_000]

    session = data.get("session_id") or "x"
    sig = hashlib.sha256((fp + edit).encode()).hexdigest()
    seen_file = rc.STATE_DIR / f"edits-{rc.safe_id(session)}.txt"
    try:
        if sig in seen_file.read_text().split():
            return
    except Exception:
        pass

    user = (f"## User rules (CLAUDE.md)\n{rc.user_rules(data.get('cwd'), limit=6000)}\n\n"
            f"## The edit to {fp}\n{edit}\n\n"
            f"## Whole-file diff vs HEAD (context)\n{rc.file_diff(fp, max_chars=12_000) or ''}")
    t0 = time.time()
    try:
        content, usage = rc.ask(SYSTEM, user, timeout=TIMEOUT)
        review = rc.parse_review(content)
    except Exception as e:
        rc.log(f"edit session={session} file={Path(fp).name} error={type(e).__name__}")
        return
    rc.STATE_DIR.mkdir(parents=True, exist_ok=True)
    with seen_file.open("a") as f:
        f.write(sig + "\n")
    high, rest = rc.split_findings(review)
    rc.log(f"edit session={session} file={Path(fp).name} secs={round(time.time() - t0, 1)} "
           f"high={len(high)} other={len(rest)} tokens={usage.get('total_tokens')}")
    rc.add_pending(session, rest, "edit")

    if high:
        print(json.dumps({"decision": "block", "reason":
            f"{rc.LABEL} revisó tu edición en {fp} y encontró problemas graves:\n" +
            "\n".join(rc.fmt(f) for f in high) +
            "\nVerificalo contra el código y corregilo si es real; si es un falso positivo, seguí y "
            "mencionáselo al usuario."}, ensure_ascii=False))


if __name__ == "__main__":
    main()
