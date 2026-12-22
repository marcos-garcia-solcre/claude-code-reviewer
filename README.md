# Claude Code Reviewer

## Instalación en un paso: pegale esto a Claude Code

Cloná el repo en cualquier carpeta, abrí Claude Code (en esa carpeta o en cualquier otra) y pegale este prompt:

```text
Instalá y dejá funcionando el "Claude Code Reviewer" en mi máquina. Seguí estos pasos en orden y no hagas git commit ni git push.

1. Encontrá el proyecto clonado. Es una carpeta que contiene install.py, CLAUDE.snippet.md y reviewer/stop_hook.py. Buscalo primero en la carpeta actual y sus padres; si no está, corré:
   find ~ -maxdepth 7 -path '*/reviewer/stop_hook.py' -not -path '*/.claude/*' -not -path '*/node_modules/*' 2>/dev/null
   y quedate con las carpetas que además tengan install.py y CLAUDE.snippet.md. Si hay más de una, preguntame cuál usar. Si no hay ninguna, decímelo y pará.
2. Verificá los requisitos: python3 instalado, y el comando claude en el PATH con sesión iniciada: claude auth status tiene que mostrar "loggedIn": true (claude --version no alcanza, funciona sin sesión). Si falta algo, decime cómo resolverlo (por ejemplo, claude auth login) y pará.
3. Leé el README.md y el install.py de esa carpeta antes de correr nada, y contame en 3 líneas qué va a modificar (~/.claude/settings.json, ~/.claude/CLAUDE.md, el MCP "reviewer"). El instalador hace backup de los archivos que toca.
4. Corré: python3 <carpeta>/install.py
   (Si te pido que sea más barato, agregá --no-edit-hook. Si no quiero que toque mi CLAUDE.md, agregá --no-claude-md.)
5. Verificá que quedó funcionando:
   - claude mcp get reviewer tiene que decir "Connected".
   - ~/.claude/settings.json tiene que tener los hooks que apuntan a ~/.claude/reviewer/stop_hook.py y edit_hook.py, sin duplicados.
   - Prueba real: creá en una carpeta temporal un archivo x.js con: async function wipe(db){ await db.query("DELETE FROM users") }
     y pasáselo al hook con:
     echo '{"session_id":"install-test","cwd":"<tmp>","tool_input":{"file_path":"<tmp>/x.js","content":"<contenido>"}}' | python3 ~/.claude/reviewer/edit_hook.py
     Tiene que devolver un JSON con "decision": "block" y un hallazgo [high]. Después borrá la carpeta temporal y los archivos ~/.claude/reviewer-state/*install-test*.
6. Contame qué quedó instalado, qué probaste y su resultado, dónde quedaron los backups, y avisame que tengo que reiniciar mis sesiones abiertas de Claude Code (Cmd+Q y volver a abrir, o "Developer: Reload Window" en VS Code) para que tomen los hooks y el MCP.
```

Si preferís hacerlo a mano, mirá [Instalar](#instalar).

Un **segundo Claude que revisa lo que hace Claude Code**, en un contexto limpio, automáticamente.

Por defecto usa **Claude Sonnet 5.6 con esfuerzo `low`**. Corre con `claude -p` usando **tu login de Claude Code**
(la suscripción), así que no necesita API key.

Lo comparamos con un diff de NestJS con 8 bugs plantados, 6 corridas por modelo con el mismo prompt y esfuerzo `low`
(22/12/2026):

| Modelo | Bugs encontrados (promedio) | Falsos positivos en el código trampa | Tiempo | Costo API equivalente (sin caché / con caché) |
|---|---|---|---|---|
| **Sonnet 5.6** | 7,3 de 8 | 0 de 6 corridas | ~15 s | USD 0,057 / ~0,046 |
| Sonnet 5.5 | 7,5 de 8 | 6 de 6 corridas (`medium`/`low`) | ~13 s | USD 0,047 / ~0,019 |
| Opus 5.5 | 7,3 de 8 | 1 de 6 corridas (`low`) | ~14 s | USD 0,088 / ~0,036 |

Es un solo caso, así que las diferencias chicas no son concluyentes. Los tres encontraron siempre los otros 6 bugs;
lo que varía es la condición de carrera (Sonnet 5.6 la vio en 2 de 6) y el error de zona horaria (Sonnet 5.6 lo vio
siempre; Sonnet 5.5, en 3 de 6).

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
| `REVIEW_MODEL` | `claude-sonnet-5-6` | Modelo del reviewer (ej. `claude-opus-5-5`, `claude-haiku-5-5`). |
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
