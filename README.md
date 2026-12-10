# Claude Code Reviewer

Un **segundo Claude que revisa lo que hace Claude Code**, en un contexto limpio, automáticamente.

Por defecto usa **Claude Sonnet 5.5 con esfuerzo `low`**: en nuestras pruebas encontró los mismos bugs que Opus 5.5
(8 de 8 en un diff con bugs plantados) en ~11 s y a la mitad de costo. Corre con `claude -p` usando **tu login de
Claude Code** (la suscripción), así que no necesita API key.

## Qué hace

| Pieza | Cuándo corre | Qué hace |
|---|---|---|
| Hook `PostToolUse` | Después de cada `Edit`/`Write`/`MultiEdit` de código | Revisa esa edición. Lo grave (`high`) se lo devuelve a Claude para que lo corrija en el momento. |
| Hook `Stop` | Al cerrar cada turno | Revisa el diff de todos los archivos que tocó la sesión (incluidos subagentes) contra tus reglas de `CLAUDE.md` y el mensaje final de Claude. Lo grave bloquea el cierre hasta que Claude lo corrija (máximo 3 rondas). |
| MCP `reviewer` (tool `review`) | Cuando Claude lo decide | Claude le pide opinión sobre un plan, una decisión, cambios o el trabajo final. |

**Sugerencias no graves (`medium`/`low`):** no se aplican solas. Se juntan durante el turno y, al cerrarlo, Claude te
pregunta **una por una** si aplicarla o no ("Aplicar" / "No aplicar"). Lo que ya te preguntó no te lo vuelve a preguntar
en la misma sesión.

**Seguridad:** nunca le manda al reviewer `.env*`, claves, certificados ni credenciales; los logs no guardan contenido.
El reviewer corre sin herramientas, sin MCP, sin hooks (no se revisa a sí mismo) y sin guardar sesión.
Si falla o tarda, no bloquea: avisa que esa revisión no se hizo.

## Requisitos

- macOS o Linux, `python3` (sin dependencias extra).
- Claude Code instalado y logueado (`claude` en el PATH).

## Instalar

```bash
git clone <este repo> && cd claude-code-reviewer
python3 install.py
```

Después abrí una sesión nueva de Claude Code (o recargá la ventana del IDE).

El instalador:
1. copia `reviewer/*.py` a `~/.claude/reviewer/`;
2. agrega los dos hooks a `~/.claude/settings.json` (con backup) y permite la tool `mcp__reviewer__review`;
3. registra el MCP `reviewer` (`claude mcp add -s user`);
4. agrega a `~/.claude/CLAUDE.md` (con backup, entre marcadores) las reglas para que Claude lo use solo.

Opciones: `--no-edit-hook` (sólo revisión al cerrar el turno, más barato) y `--no-claude-md`.
Para actualizar, volvé a correr `python3 install.py`. Para sacarlo: `python3 uninstall.py`.

## Configuración (variables de entorno)

Se pueden poner en `env` de `~/.claude/settings.json`:

| Variable | Default | Para qué |
|---|---|---|
| `REVIEW_MODEL` | `claude-sonnet-5-5` | Modelo del reviewer (ej. `claude-opus-5-5`, `claude-haiku-5-5`). |
| `REVIEW_EFFORT` | `low` | Esfuerzo del reviewer. |
| `REVIEW_LANGUAGE` | `Spanish` | Idioma de los hallazgos. |
| `REVIEW_DISABLE` | — | `1` apaga todo. |
| `REVIEW_EDIT_DISABLE` | — | `1` apaga sólo la revisión por edición. |
| `REVIEW_MAX_ROUNDS` | `3` | Bloqueos máximos por sesión del hook `Stop`. |
| `REVIEW_TIMEOUT` / `REVIEW_EDIT_TIMEOUT` | `110` / `60` | Segundos máximos por revisión. |

## Costo

Cada revisión es una llamada a Sonnet con el diff y tus reglas (~5–20k tokens). Con la suscripción consume de tu
cuota; con `--no-edit-hook` se hace una sola revisión por turno en vez de una por edición.

## Logs y estado

`~/.claude/reviewer-state/review.log` (una línea por revisión: archivos, tiempo, cantidad de hallazgos, tokens; sin
contenido). Ahí también quedan las sugerencias pendientes por sesión.

## Límites

- Los cambios hechos por `Bash` (sed, scripts) no se revisan por edición; el hook `Stop` sólo ve archivos tocados con
  `Edit`/`Write`.
- Sin `AskUserQuestion` (ej. `claude -p`), las sugerencias se listan numeradas en el mensaje final.
