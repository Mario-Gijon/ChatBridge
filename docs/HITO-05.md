# Hito 05 — Progreso en vivo y uso del escritorio

## Resultado

`CodexDeveloper` consume ahora `codex exec --json` como un flujo JSONL. Envía el prompt completo por stdin, procesa stdout progresivamente y drena stderr en paralelo para evitar que un pipe lleno detenga el proceso. Captura el ID de conversación cuando llega `thread.started` y mantiene las validaciones de secuencia de turno.

El terminal muestra tiempo transcurrido, intercambio actual, estado del ciclo y resúmenes filtrados de actividad: inicio de comandos, resultado y código de salida, cambios de archivos, errores y estados de pausa/cierre/intervención humana. Las rutas del repositorio se muestran como rutas relativas; rutas externas se ocultan. Los comandos se recortan y filtran para ocultar cadenas que parecen credenciales. No se imprimen prompts, texto parcial de respuestas, razonamiento, salida de comandos ni objetos JSON sin filtrar. La respuesta final se lee de `--output-last-message` solamente después de que el proceso haya terminado con éxito y `turn.completed` valide la secuencia. Solo esa respuesta completa vuelve al supervisor. Los callbacks de visualización no pueden reintentar ni cambiar una ejecución.

La respuesta final queda visible en el scrollback de la terminal; ChatBridge no guarda un registro de progreso. Las cadenas que parecen claves o credenciales se ocultan en esa vista.

## Demo local

`python -m chatbridge --demo-web` sigue usando una página temporal en `127.0.0.1` y no llama a Codex. El desarrollador progresivo imprime tres etapas y una respuesta simulada por intercambio, marcadas siempre con `[SIMULADO]`. Sirve para revisar visualmente la terminal junto con la ventana de supervisor. `--demo-web --headless` sirve para ejecutar esa integración sin ventana.

La demo usa el mismo `BrowserSupervisor`, página y contexto para ambos intercambios. Las pruebas existentes del navegador siguen ejercitando únicamente la página local controlada. No se conectó un proveedor externo ni se ejecutó una consulta real a Codex en este hito.

## Hyprland y ejecución en segundo plano

Se comprobó en el equipo que hay Hyprland 0.56.2, Ghostty, Brave y Chromium disponibles. Las consultas de estado disponibles mediante `hyprctl` son de solo lectura y mostraron el workspace activo y el monitor; el workspace activo era el 1 durante la inspección. No se ejecutó ningún dispatcher ni se editó configuración del escritorio. La documentación oficial de Hyprland describe los dispatchers como acciones que se invocan desde bindings o `hl.dispatch`; ChatBridge no necesita despachar acciones del compositor para que su proceso asíncrono continúe trabajando ([Hyprland: dispatchers](https://wiki.hypr.land/configuring/core/dispatchers/)).

Para colocar las dos ventanas en el workspace 5, cámbiate manualmente a ese workspace antes de iniciar el proceso y lanza ChatBridge desde el terminal que tengas allí. Organiza las ventanas con los atajos de mosaico ya configurados. El proceso no consulta el workspace activo, no cambia de workspace ni toma el foco mediante comandos. Puedes cambiar de workspace manualmente mientras espera a Codex o mientras recibe eventos; el terminal continúa escribiendo en su propia ventana. La ventana visible recién creada puede recibir el foco inicial normal asignado por Hyprland.

No se automatizó una prueba que cambie el workspace activo: hacerlo desde ChatBridge o desde esta validación interferiría con el escritorio del usuario. Por eso se valida que el código no invoca herramientas de foco/workspace y que el ciclo espera mediante tareas asíncronas, pero la comprobación física de cambiar a otro workspace durante una demo queda como paso manual. No se afirma que la ventana inicial nunca reciba foco.

## Cierre seguro y continuidad experimental

El cierre distingue `shutdown_codex_complete` de `shutdown_report_delivered`. `shutdown_complete` solo resulta verdadero si ambas etapas terminaron; crear un informe ya no se interpreta como una finalización estable. Si Codex lo generó pero el envío al supervisor falla o queda sin confirmar, se conserva una copia bajo `$XDG_STATE_HOME/chatbridge/pending-shutdown/` o `~/.local/state/chatbridge/pending-shutdown/`. El directorio y el archivo se protegen con permisos `0700` y `0600`. No se guarda dentro de un repositorio autorizado y no se reintenta el envío automáticamente. Las pruebas inyectan una carpeta temporal y comprueban que no se filtra al repositorio.

La opción `--test-web-codex` empieza siempre una conversación experimental nueva aunque `config.toml` incluya otro ID. Reanuda el mismo hilo nuevo solo para su segundo turno. El flujo normal `--run` sí mantiene la opción de reanudar el ID local configurado.

## Pruebas

La suite automatizada nunca hace consultas reales a Codex ni consume cuota. El ejecutable falso emite eventos separados por intervalos, escribe más de 64 KiB en stderr, incluye un ID temprano, un comando, cambio de archivo, un texto parcial señuelo y una salida de comando señuelo. La prueba confirma que los eventos aparecen antes de que salga el proceso, que la respuesta completa no aparece hasta después de su cierre, que el prompt multilínea llega intacto y que el renderizador no enseña texto parcial, salida de comandos o credenciales. También comprueba que solo se inicia un proceso.

El demo headless con página local valida el resumen de ciclo progresivo. Las pruebas de navegador cubren continuidad en la misma página/contexto, reordenamiento DOM, señales de finalización, error, intervención humana, timeout, redirección y prevención de envíos duplicados. Una prueba simulada configura un ID profesional y confirma que la integración experimental usa `session_id=None`.

Resultado final de la suite completa con el entorno local `.venv` y permisos para loopback:

```text
Ran 88 tests in 26.901s
OK
```

No hubo conexiones a servicios externos, consultas reales de IA ni consumo de cuota. La verificación de ventanas visibles en Hyprland se limita a la inspección de estado y a la experiencia visible del Hito 04; el cambio manual de workspace durante este demo no se realizó.

## Referencias

- La guía de OpenAI confirma que `codex exec --json` convierte stdout en un flujo JSONL de eventos estructurados: [OpenAI Developers — Testing Agent Skills Systematically with Evals](https://developers.openai.com/blog/eval-skills?site_locale=en).
- [Guía de uso de ChatBridge](guia-de-uso.md) documenta los comandos de demo, controles de ejecución y límites de privacidad.
