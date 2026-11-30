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

**Implementado y validado localmente; confirmación manual pendiente.** El entorno informa `misc:focus_on_activate=true` y la ventana dedicada de Brave usa Wayland nativo. `BrowserSupervisor` ya no enfoca el compositor ni el botón mediante acciones Playwright de entrada; actualiza el campo y activa el botón desde el DOM. `--demo-web-long` ofrece diez intercambios simulados y registra, en memoria y solo lectura, eventos de workspace/foco de Hyprland. No se modifica la configuración global ni se instala una regla que afecte a otras ventanas de Brave. El usuario debe confirmar que puede permanecer en otro workspace durante la prueba visible. Véase [docs/HITO-05B.md](docs/HITO-05B.md).

## Hito 06 — Proyectos y conversaciones autorizados

Permitir seleccionar proyectos nuevos o existentes, conversaciones nuevas o existentes y uno o más repositorios locales previamente autorizados.

## Hito 07 — Recuperación y cierre seguro

Guardar el estado mínimo local para recuperar sesiones y completar el flujo de cierre, con manejo de interrupciones por cuota, permisos o fallos técnicos.

## Hito 08 — Validación integral y entrega

Verificar el flujo completo, documentar límites conocidos, requisitos operativos y pasos de instalación. No declarar estabilidad sin pruebas de extremo a extremo.
