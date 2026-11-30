# Roadmap

Los hitos son secuenciales y pequeños. Cada uno se documenta, valida, confirma y publica en `main`; ChatGPT revisa el resultado antes de autorizar el siguiente.

## Hito 00 — Preparación y viabilidad técnica

Preparar el repositorio, detectar el entorno real, verificar las capacidades oficiales de Codex y registrar decisiones, pruebas y límites. **Completado.**

## Hito 01 — Diseño ejecutable y configuración local

Validar la configuración TOML local y completar un ciclo simulado de mensajes progresivos, límites y controles sin conectarse a ChatGPT ni ejecutar Codex. **Completado.**

## Hito 02 — Adaptador local de Codex

Implementar Codex CLI con subprocess asíncrono de Python, entrada multilínea por stdin, eventos JSONL, respuesta final completa y continuación por identificador. Preservar el modelo y razonamiento configurados; tratar errores, permisos y límites sin reintentos que cambien de modelo. Añadir pruebas con CLI falso y una consulta real opcional de solo lectura con confirmación explícita. **Completado.**

## Hito 03 — Validación de Codex y viabilidad del supervisor

**Completado con bloqueo documentado.** El adaptador local confirma el modo de autenticación, bloquea proveedores no verificados y conserva IDs de conversación en fallos. La vía oficial más cercana para un supervisor usa el uso del plan de ChatGPT mediante SIWC; para Plus comparte el límite de cinco horas y no accede a conversaciones normales. Por ello, el supervisor permanece simulado. Véase [docs/HITO-03.md](docs/HITO-03.md).

## Hito 03B — Adaptador de navegador aislado

**Completado con alcance local.** Añade `BrowserSupervisor` basado en Playwright, compatible con el contrato existente y validado contra una página local controlada en Brave headless sobre Hyprland. Se prueban respuestas progresivas y completas, varios turnos, errores, intervención humana, timeout y prevención de envíos duplicados. No se ha conectado a ningún proveedor externo ni se han validado selectores específicos de una interfaz. La continuidad real de Codex de dos turnos comunicada por el usuario queda registrada en [docs/HITO-03B.md](docs/HITO-03B.md).

## Hito 04 — Ciclo y controles

**Completado con validación local.** Integra los adaptadores existentes con configuración de supervisor, Codex y ciclo; añade demo web de loopback con desarrollador simulado, ejecución configurada con confirmación de cuota, límites opcionales, pausa, reanudación y cierre de una sola llamada. El navegador visible es el modo preferido y conserva una sola ventana/página/contexto por ciclo; el headless es opcional. Véase [docs/HITO-04.md](docs/HITO-04.md).

## Hito 05 — Ejecución en segundo plano y escritorio

**Completado con pruebas locales.** El adaptador de Codex transmite resúmenes filtrados de JSONL al terminal, drena stdout/stderr durante la ejecución y solo entrega respuestas finales después de cerrar y validar el proceso. La demo web local muestra progreso simulado. No se manipulan foco, workspace, teclado, ratón ni portapapeles. El usuario prepara el workspace y cambia de workspace manualmente. El informe de cierre fallido queda recuperable en estado privado local; la integración de prueba inicia una conversación experimental nueva. No hubo consultas reales a Codex ni conexión a un servicio externo. Véase [docs/HITO-05.md](docs/HITO-05.md).

## Hito 05B — Corrección del foco involuntario

**Completado y validado manualmente por el usuario.** La demo visible terminó diez intercambios en 54 segundos y recibió `PROJECT_FINISHED`. El usuario cambió manualmente entre los workspaces 2 y 5; ChatBridge siguió trabajando sin devolverlo involuntariamente al workspace 5, con navegador y terminal visibles. Se conserva el envío DOM y no se cambió la configuración global. Véase [docs/HITO-05B.md](docs/HITO-05B.md).

## Hito 06 — Proyectos y conversaciones autorizados

**Completado con validación local.** `python -m chatbridge --setup` crea o reutiliza configuración privada fuera de Git para proyectos vacíos/existentes, varios repositorios, preferencias de navegador, un ID explícito de Codex, referencias por ruta y límites. Añade modos de inicio de espera, prompt local seleccionado e instrucción única al supervisor. El navegador requiere una señal de historial cargado antes de omitir mensajes antiguos. Se validó que la configuración no escribe en el proyecto ni altera sus archivos previos; la lista de repositorios no sustituye al sandbox. La suite completa terminó con 114 pruebas correctas y no consumió cuota. Véase [docs/HITO-06.md](docs/HITO-06.md).

## Hito 07 — Recuperación y cierre seguro

**Completado con validación simulada local.** `--run` mantiene metadatos de sesión en JSON privado, con escritura atómica y permisos `0700`/`0600`; prompts y respuestas pendientes van en archivos privados separados. `--sessions`, `--status ID` y `--resume ID` permiten consultar y recuperar fases confirmadas. La recuperación verifica la huella de configuración/modelo, el hilo explícito de Codex y, para el navegador, una identidad de conversación por URL y un historial de IDs hasheados ya procesados. No registra como antiguo un mensaje nuevo que llegó antes de un reinicio. Persiste una respuesta completa antes de entregarla y la conserva hasta que llega el siguiente mensaje del supervisor; nunca la reenvía al reanudar. Captura el ID de Codex al iniciar el hilo y bloquea reintentos ante resultados inciertos. Para una operación Codex ambigua intenta consultar el estado de solo lectura del `thread/list` local de app-server, filtrado al ID explícito y a metadatos indexados; incluso un estado inactivo requiere revisión humana porque no prueba que el turno terminara con una respuesta completa. El sondeo local de esta validación no pudo abrir su base SQLite de memoria en el entorno de solo lectura y quedó como no disponible, sin cambiar la configuración de Codex. En Hito 08 se repitió la consulta mediante el handshake oficial de app-server con permisos normales y un ID sintético; devolvió `not_found` y no se consultó directamente la base ni un hilo real. `flock` evita dos procesos ChatBridge sobre una misma sesión o conversación. Las instrucciones de cierre se marcan antes de ejecutarse y no se repiten después de una interrupción ambigua; una finalización solicitada antes del primer trabajo de Codex se cierra sin cuota. Las pruebas simularon reinicios mediante subprocesos, fallos de entrega, pausa, configuración cambiada, cierre interrumpido, permisos y bloqueos; no hubo llamadas a modelos ni servicios externos. La suite ejecutó 137 pruebas: 120 correctas y 17 comprobaciones de navegador omitidas porque Playwright/Brave/Chromium no estaban disponibles. La recuperación de conversaciones existentes del supervisor requiere perfil dedicado persistente, URL específica e historial reconciliable; una fase incierta necesita intervención humana. Véase [docs/HITO-07.md](docs/HITO-07.md).

## Hito 08 — Experiencia de uso y primera versión

**Completado como candidata local 0.1.0, sin release definitiva.** `python -m chatbridge` abre un menú para preparar proyectos, recuperar o consultar sesiones, configurar, ejecutar la demo y diagnosticar herramientas. Se instala localmente en un entorno virtual con `pip install -e .`, que añade el comando `chatbridge` solo a ese entorno. Durante `--run`, P/R/F controlan el proceso desde su propio TTY y restauran el modo del terminal; Ctrl+C conserva el cierre seguro. El diagnóstico comprueba Playwright, navegador, Codex CLI/autenticación, preferencias declaradas, Hyprland, permisos locales y metadatos de recuperación sin mostrar credenciales ni hacer consultas de modelo.

Se repitieron las pruebas locales de navegador y se añadió una interrupción total del proceso Python seguida de recuperación contra la misma página loopback y perfil temporal, sin Codex real. El sondeo oficial de estado ahora completa el handshake de app-server; con un ID sintético devolvió `not_found`, sin leer la base interna ni inferir el resultado de un hilo real. La integración con ChatGPT u otro supervisor externo sigue bloqueada hasta autorización expresa del proveedor. La prueba opcional con Codex real no se ejecutó. Véase [docs/HITO-08.md](docs/HITO-08.md).
