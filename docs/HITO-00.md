# Hito 00 — Preparación y viabilidad técnica

Fecha de inspección: 30 de noviembre de 2026. Se consultaron versiones y estados locales; no se ejecutó ninguna petición a un modelo ni se modificó configuración global.

## Entorno detectado

| Componente | Resultado |
| --- | --- |
| Sistema | Omarchy 4.5.0, Arch Linux |
| Kernel | 7.2.15-1-omarchy, x86_64 |
| Sesión | Wayland (`wayland-1`) |
| Hyprland | 0.56.2 |
| Brave | 157.1.99.55 |
| Python | 3.14.8; `venv` y `pip` disponibles |
| Entornos virtuales | `uv` tiene un shim de mise; la versión no está verificada y no se usará como dependencia |
| Codex CLI | 0.172.0; estado de autenticación verificado localmente |
| Configuración Codex | Se detectaron modelo y razonamiento predeterminados; sus valores no se publican en Git |
| Git | 2.56.0 |
| GitHub CLI | 2.103.3; estado de autenticación consultado localmente |

El remoto Git `origin` ya es el repositorio autorizado y la rama actual es `main`. El estado de `gh auth` no demuestra si `git push` puede usar otra credencial del sistema; se comprobó la lectura de `main` mediante `git ls-remote` sin registrar credenciales.

Hyprland responde a `Hyprland --version`, pero la consulta `hyprctl` de workspaces falló por el socket (`Couldn't set socket timeout (2)`). No fue posible comprobar qué workspace tiene el foco ni probar una ventana en workspace 5. No se abrió ni movió ninguna ventana.

El comando `uv` disponible es un shim de mise que respondió con un aviso de instalación automática en lugar de una versión. El directorio de instalación `mise/installs/uv` no existe; el proyecto no depende de `uv` y el detector solo inspecciona la ruta del shim, sin ejecutarlo.

## Codex: capacidades observadas

La versión instalada expone:

- `codex exec` para trabajo no interactivo y entrada desde stdin (`-`), apto para prompts multilínea sin interpolarlos en un shell.
- `--model` y `--config model_reasoning_effort=...`; se recomienda omitir ambos para heredar los valores configurados por el usuario, que no se incluyen en el repositorio.
- `--json` para eventos JSONL, incluidos `thread.started`, `turn.started`, `turn.completed`, `turn.failed`, `item.*` y `error`.
- `--output-last-message` para guardar la respuesta final completa, separada del flujo de eventos.
- `codex exec resume <id> <prompt>` con JSONL y archivo de respuesta final para continuar sesiones existentes.
- `codex queue` para encolar un mensaje en una sesión existente. El comando indica que se puede intentar reanudarla después, pero un fallo al reanudar solo produce una advertencia.
- `codex login status` para inspeccionar autenticación sin leer ni mostrar el archivo de credenciales.

Un adaptador debe esperar al proceso y comprobar su código de salida; `turn.completed` identifica el cierre normal del turno, mientras `turn.failed`/`error` o un proceso fallido requieren detener el ciclo y conservar un estado recuperable. No reintentar con otro modelo ni automatizar aprobaciones más amplias. Un agotamiento de cuota o un error de permisos debe pausar el ciclo y pedir intervención.

La documentación oficial presenta el SDK oficial de Codex como la interfaz para aplicaciones que necesitan iniciar, continuar o reanudar tareas. Existe un SDK Python estable que devuelve `final_response`; el CLI ya instalado ofrece el camino más directo para el prototipo y permite auditar eventos JSONL. Hito 01 debería comparar el SDK Python con `codex exec` en una prueba local sin invocar un modelo y elegir uno; no se instala ninguna dependencia en este hito.

## Ejecución desde Python y escritorio

Para una llamada de una sola tarea, Python puede iniciar el ejecutable con una lista de argumentos (`shell=False`), pasar el prompt multilínea por stdin y esperar el cierre del proceso. `subprocess.Popen(..., start_new_session=True)` separa el proceso de la terminal; no abre una ventana ni requiere foco. `communicate(input=...)` entrega stdin, drena stdout/stderr y espera la salida, evitando bloqueos de pipes, aunque solo devuelve la salida al acabar. Para observar JSONL mientras corre, el proceso debe leer stdout de manera continua y drenar stderr a la vez, o usar el SDK/app-server oficial. Los errores y tiempos de espera se tratan como una interrupción que requiere recuperación explícita.

El SDK Python documentado (`openai-codex`, Python 3.10+) administra Codex app-server local, puede iniciar/reanudar hilos y devuelve la respuesta final. Si el modelo se omite, Codex usa el predeterminado de la cuenta; así se conserva el ajuste actual sin fijar un identificador interno en el proyecto. App-server es la opción oficial cuando se necesiten eventos progresivos y decisiones de aprobación. Ninguna de estas opciones se ejecutó contra un modelo en este hito.

Hyprland documenta reglas de ventana para enviar una ventana al workspace `5 silent` y evitar su foco inicial. Es una opción para probar en una ejecución puntual cuando `hyprctl` vuelva a responder, pero no prueba por sí misma que Brave reutilizando su proceso mantenga foco y sesión. No se hizo una prueba visual porque no se construyó una interfaz local y el socket de Hyprland no estuvo disponible.

## ChatGPT y supervisor

El proyecto define `chatbridge.supervisor.Supervisor` como contrato pequeño: envío asíncrono de texto y recepción progresiva de fragmentos. El Hito 01 puede implementar un simulador local de consola contra ese contrato.

No se encontró ni se probó una interfaz de proveedor autorizada para enviar y leer mensajes del ChatGPT normal que cumpla el requisito de no añadir facturación. Por esa restricción, no se habilitó una API de pago. No se automatizará la página web, no se inspeccionarán sesiones/cookies y no se llamará a endpoints privados. El adaptador real queda condicionado a una vía oficial compatible con las restricciones.

Para el escritorio, Hyprland permite asignar ventanas a un workspace de forma silenciosa mediante reglas/dispatchers. Es una posibilidad para evaluar sin cambiar configuración persistente, pero aún no se ha verificado que una nueva ventana de Brave respete foco y sesión en esta máquina. No duplicar perfiles ni controlar teclado, ratón o portapapeles.

## Archivos preparados

- `README.md`: objetivo, límites y comandos de comprobación.
- `ROADMAP.md`: hitos 00 a 08; el siguiente es el 01.
- `AGENTS.md`: reglas para mantener el alcance y no publicar datos privados.
- `.gitignore`: entorno virtual, secretos, registros, sesiones, trazas JSONL y perfiles de navegador.
- `config.example.toml`: ejemplo sin secretos; Codex hereda el modelo/esfuerzo si se dejan vacíos.
- `chatbridge/environment.py`: detector local que resume versiones y autenticación sin imprimir secretos.
- `chatbridge/supervisor.py`: contrato intercambiable para enviar y recibir mensajes progresivos.
- `tests/test_environment.py`: pruebas unitarias de detección y redacción de estados.

## Validación y límites

Se ejecutaron `python -m unittest discover -v` (5 pruebas; todas correctas), `python -m chatbridge.environment` (versiones y capacidades detectadas; auth de Codex válida; socket de Hyprland no disponible) y `git diff --check` (sin errores). Estas comprobaciones son locales: no hacen peticiones de IA, no leen cookies ni cambian configuración.

Quedan pendientes una prueba de workspace/foco por la falta de acceso al socket de Hyprland, una simulación visual local y la validación de una conexión de supervisor autorizada. No se ha implementado la aplicación, una interfaz gráfica ni el flujo automatizado.

## Fuentes oficiales consultadas

- [Codex como plataforma: CLI, SDK y app-server](https://developers.openai.com/blog/codex-as-a-platform)
- [Codex SDK](https://developers.openai.com/codex/codex-sdk)
- [Modo no interactivo de Codex](https://developers.openai.com/codex/non-interactive-mode)
- [Codex app-server](https://developers.openai.com/codex/app-server)
- [Gestión de subprocesos de Python 3.14](https://docs.python.org/3.14/library/subprocess.html)
- [Reglas de ventanas de Hyprland](https://wiki.hypr.land/Configuring/Window-Rules/)
