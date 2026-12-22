"""Shared code for the Claude Code reviewer (hooks + MCP server).

The reviewer is a second Claude (Sonnet 5.6 by default, effort "low") run with `claude -p` in a
clean, isolated context: no settings (so no hooks), no MCP servers, no tools, no saved session.
It uses the same Claude Code login/subscription as the main session.

Environment overrides:
  REVIEW_MODEL         model id for the reviewer (default: claude-sonnet-5-6)
  REVIEW_EFFORT        effort level for the reviewer (default: low)
  REVIEW_LANGUAGE      language for findings (default: Spanish)
  REVIEW_DISABLE=1     turn every reviewer piece off
Never logs file contents or secrets.
"""
import contextlib
import fcntl
import fnmatch
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

MODEL = os.environ.get("REVIEW_MODEL", "claude-sonnet-5-6")
EFFORT = os.environ.get("REVIEW_EFFORT", "low")
LANGUAGE = os.environ.get("REVIEW_LANGUAGE", "Spanish")
LABEL = f"Reviewer ({MODEL})"
STATE_DIR = Path.home() / ".claude" / "reviewer-state"
LOG = STATE_DIR / "review.log"

SECRET_GLOBS = [
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks",
    "id_rsa*", "id_ed25519*", "credentials*.json", "*service-account*.json", "*secret*",
    ".npmrc", ".pypirc", ".netrc", "settings.local.json", "*.tfvars", "*.tfvars.json", "*.tfstate*",
    "credentials", "*.keystore",
]
SKIP_GLOBS = ["package-lock.json", "yarn.lock", "pnpm-lock.yaml", "composer.lock", "*.min.js",
              "*.map", "*.png", "*.jpg", "*.jpeg", "*.gif", "*.webp", "*.ico", "*.pdf", "*.zip",
              "*.woff", "*.woff2", "*.ttf", "*.mp4", "*.mov", "*.svg"]

JSON_CONTRACT = f"""Respond ONLY with JSON, no prose, no code fences:
{{"verdict":"pass|fail","summary":"<one line, {LANGUAGE}>","findings":[{{"severity":"high|medium|low","file":"<path or empty>","line":<int or 0>,"issue":"<{LANGUAGE}, concrete>","fix":"<{LANGUAGE}, short>"}}]}}
Severity: "high" = must be fixed (bug, security, data loss, explicit user rule broken, wrong plan);
"medium" = should fix; "low" = minor. Do NOT report style nits or speculative concerns."""


def disabled():
    return os.environ.get("REVIEW_DISABLE") == "1"


def log(msg):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def safe_id(value):
    return "".join(c for c in (value or "x") if c.isalnum() or c in "-_")[:64]


# --- Files and diffs ----------------------------------------------------------------------------

def is_secret(path):
    name = Path(path).name.lower()
    return any(fnmatch.fnmatch(name, g) for g in SECRET_GLOBS) or any(d in path for d in ("/.ssh/", "/.aws/", "/.gnupg/", "/.kube/"))


def is_skipped(path):
    name = Path(path).name.lower()
    return any(fnmatch.fnmatch(name, g) for g in SKIP_GLOBS)


def run(cmd, cwd):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=30)
        return p.returncode, p.stdout
    except Exception:
        return 1, ""


def git_root(path):
    d = Path(path)
    d = d if d.is_dir() else d.parent
    while not d.exists() and d != d.parent:
        d = d.parent
    code, root = run(["git", "-C", str(d), "rev-parse", "--show-toplevel"], str(d))
    return root.strip() if code == 0 and root.strip() else None


def file_diff(fp, max_chars=15_000):
    """Diff of the file vs HEAD, or full content if new/untracked/outside git. None if nothing to review."""
    p = Path(fp)
    if not p.is_file() or is_secret(fp) or is_skipped(fp):
        return None
    if p.stat().st_size > 300_000:
        return f"### {fp}\n(file too large, skipped)\n"
    root = git_root(fp)
    if root:
        rel = os.path.relpath(fp, root)
        if run(["git", "ls-files", "--error-unmatch", rel], root)[0] == 0:
            _, diff = run(["git", "diff", "HEAD", "--no-color", "--", rel], root)
            if not diff.strip():
                return None
            body = diff
        else:
            body = "(new untracked file)\n" + p.read_text(errors="replace")
    else:
        body = "(outside git: full content)\n" + p.read_text(errors="replace")
    if len(body) > max_chars:
        body = body[:max_chars] + f"\n... (truncated, {len(body) - max_chars} more chars)"
    return f"### {fp}\n{body}\n"


def user_rules(cwd=None, limit=8000):
    """The user's global CLAUDE.md plus the project's CLAUDE.md, so the reviewer checks them too."""
    parts = []
    g = Path.home() / ".claude" / "CLAUDE.md"
    if g.is_file():
        parts.append(g.read_text(errors="replace")[:limit])
    root = git_root(cwd) if cwd else None
    if root and (Path(root) / "CLAUDE.md").is_file():
        parts.append((Path(root) / "CLAUDE.md").read_text(errors="replace")[:6000])
    return "\n\n---\n\n".join(parts)


# --- Calling the reviewer -----------------------------------------------------------------------

def _claude_bin():
    return shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude")


def ask(system, user, timeout=110):
    """Run the reviewer with `claude -p` in an isolated context. Returns (text, usage)."""
    env = {**os.environ, "REVIEW_DISABLE": "1"}  # belt and braces against recursive reviews
    for k in ("ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
              "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_SMALL_FAST_MODEL",
              "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"):
        env.pop(k, None)  # go straight to Anthropic with the Claude Code login, not a gateway or foreign key
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(
        [_claude_bin(), "-p", "--model", MODEL, "--effort", EFFORT, "--tools", "",
         "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence", "--output-format", "json"],
        input=system + "\n\n" + user, capture_output=True, text=True, timeout=max(5, timeout),
        cwd=str(STATE_DIR), env=env,
    )
    d = json.loads(p.stdout)
    if d.get("is_error") or p.returncode != 0:
        raise RuntimeError(f"claude -p: {str(d.get('result'))[:120]}")
    u = d.get("usage") or {}
    return d.get("result") or "", {"total_tokens": (u.get("input_tokens") or 0) + (u.get("output_tokens") or 0),
                                   "cost_usd": d.get("total_cost_usd")}


def parse_review(text):
    """First JSON object with "verdict"/"findings" in the text (tolerates fences and prose)."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    dec = json.JSONDecoder()
    i = text.find("{")
    while i != -1:
        try:
            obj, _ = dec.raw_decode(text, i)
            if isinstance(obj, dict) and ("findings" in obj or "verdict" in obj):
                return obj
        except Exception:
            pass
        i = text.find("{", i + 1)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        (STATE_DIR / "last-unparsed.txt").write_text(text[-4000:])  # debugging aid; model output only
    except Exception:
        pass
    raise ValueError("response without JSON")


def fmt(f):
    loc = (f.get("file") or "") + (f":{f['line']}" if f.get("line") else "")
    fix = f" → {f['fix']}" if f.get("fix") else ""
    return f"- [{f.get('severity', '?')}] {loc + ' — ' if loc else ''}{f.get('issue', '')}{fix}"


def split_findings(review):
    findings = [f for f in review.get("findings") or [] if isinstance(f, dict)]
    high = [f for f in findings if str(f.get("severity")).lower() == "high"]
    rest = [f for f in findings if str(f.get("severity")).lower() != "high"]
    return high, rest


# --- Non-blocking suggestions waiting to be asked to the user (per session) ---------------------

def _pending_file(session):
    return STATE_DIR / f"pending-{safe_id(session)}.json"


def _asked_file(session):
    return STATE_DIR / f"asked-{safe_id(session)}.json"


@contextlib.contextmanager
def _pending_lock(session):
    """Exclusive per-session lock so parallel hooks (e.g. subagent edits) don't overwrite each other."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(str(_pending_file(session)) + ".lock", "w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _finding_key(f):
    """Key used to avoid asking twice: file name + every 4+ letter word of the finding
    (ignores punctuation, word order and the path; the line number does not count)."""
    words = re.findall(r"[a-záéíóúñ_0-9]{4,}", (f.get("issue") or "").lower())
    return (Path(f.get("file") or "").name, " ".join(sorted(set(words))))


def _asked_list(session):
    try:
        return [list(k) for k in json.loads(_asked_file(session).read_text())]
    except Exception:
        return []


def add_pending(session, findings, source):
    """Store medium/low findings to ask the user at the end of the turn (no duplicates, never re-asked)."""
    if not findings:
        return
    pf = _pending_file(session)
    with _pending_lock(session):
        try:
            items = json.loads(pf.read_text())
        except Exception:
            items = []
        keys = {_finding_key(i) for i in items} | {tuple(k) for k in _asked_list(session)}
        for f in findings:
            k = _finding_key(f)
            if k not in keys:
                keys.add(k)
                items.append({**f, "source": source})
        pf.write_text(json.dumps(items[-30:], ensure_ascii=False))


def pop_pending(session):
    """Take the pending suggestions and remember them as asked for this session."""
    pf = _pending_file(session)
    with _pending_lock(session):
        try:
            items = json.loads(pf.read_text())
        except Exception:
            items = []
        try:
            pf.unlink()
        except Exception:
            pass
        if items:
            keys = _asked_list(session)  # insertion order: trimming drops the oldest
            for k in (list(_finding_key(i)) for i in items):
                if k not in keys:
                    keys.append(k)
            _asked_file(session).write_text(json.dumps(keys[-200:], ensure_ascii=False))
    return items


def ask_user_reason(items):
    """Instruction that blocks the Stop so Claude asks the user, one question per suggestion."""
    lista = "\n".join(f"{n}. {fmt(f)[2:]}" for n, f in enumerate(items, 1))
    return (
        f"{LABEL} dejó {len(items)} sugerencia(s) no bloqueante(s) sobre lo que cambiaste:\n\n{lista}\n\n"
        "NO apliques ninguna por tu cuenta. Revisá rápido cada una contra el código y descartá los falsos "
        "positivos (decí por qué en una línea). Con las que queden, preguntale al usuario UNA PREGUNTA POR "
        "SUGERENCIA, nunca varias sugerencias juntas en la misma pregunta: si tenés la herramienta "
        "AskUserQuestion, armá una entrada en `questions` por cada sugerencia (multiSelect: false, header "
        "corto con el número, la pregunta explica esa sugerencia en una o dos frases) con exactamente dos "
        "opciones: \"Aplicar\" (description: qué cambiarías) y \"No aplicar\". Máximo 4 preguntas por "
        "llamada: si hay más de 4 sugerencias, hacé otra llamada con las siguientes. Si no tenés la "
        "herramienta, listalas numeradas en tu mensaje final y pedí un sí/no por cada una. "
        "Aplicá sólo las que el usuario marque \"Aplicar\". Si ninguna sobrevive a tu verificación, decilo y terminá."
    )
