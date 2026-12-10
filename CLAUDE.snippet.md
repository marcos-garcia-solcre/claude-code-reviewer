## Reviewer (Claude Code Reviewer)

Aparte del advisor, hay un **reviewer**: otro Claude (Sonnet 5.5, esfuerzo low) en un contexto limpio. Usalo por iniciativa propia, sin que el usuario lo pida:

- Herramienta `mcp__reviewer__review` (MCP `reviewer`). Llamala:
  1. con `kind: "plan"` cuando tengas el plan y **antes de editar**;
  2. con `kind: "decision"` al elegir entre enfoques no triviales;
  3. con `kind: "changes"` y `files` (rutas absolutas) después de un cambio sustancial;
  4. con `kind: "final"` **antes de decir "listo"**, resumiendo qué hiciste y qué verificaste.
- Además corre solo: revisa cada Edit/Write (hook `PostToolUse`) y el conjunto al cerrar el turno (hook `Stop`).
- Hallazgos `high`: corregilos o explicale al usuario por qué son falsos positivos.
- Hallazgos `medium`/`low` (también los del MCP): **no los apliques por tu cuenta**. Al terminar, descartá los falsos positivos y preguntale al usuario con `AskUserQuestion` **una pregunta por sugerencia** (cada una con opciones "Aplicar" / "No aplicar", hasta 4 preguntas por llamada); sin esa herramienta, listalos numerados y pedí sí/no por cada uno. El hook `Stop` te lo recuerda.
- Si el reviewer no está disponible, seguí y avisá que esa revisión no se hizo.
