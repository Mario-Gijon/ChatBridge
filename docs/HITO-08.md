# Hito 08 — Experiencia de uso, validación integral y primera versión

## Alcance

La candidata local **0.1.0** consolida el menú, los comandos existentes, los controles de terminal y la instalación dentro de un entorno virtual. No se publica una release definitiva ni un tag. La integración con proveedores externos sigue pendiente de autorización expresa.

## Cambios

- `python -m chatbridge` abre el menú con las siete opciones solicitadas. Se conservan las opciones CLI existentes y se añade `--diagnose` y `--version`.
- Las opciones de proyectos reutilizan el asistente de configuración. La configuración inicial simulada no inicia Codex; el adaptador `mock` queda reservado a demos. Un proyecto nuevo no sobrescribe la configuración privada existente sin escribir `REEMPLAZAR`.
- Durante `--run`, las teclas `P`, `R` y `F` llegan únicamente desde el TTY de ChatBridge. Se restaura el modo original del terminal, también antes de esperar Enter para cerrar una ventana visible. `Ctrl+C` y `SIGTERM` continúan solicitando el cierre seguro existente. No hay atajos globales ni control de foco, teclado, ratón o portapapeles.
- `chatbridge --diagnose` resume disponibilidad de Python, Playwright, Brave/Chromium, Codex CLI y autenticación, preferencias de modelo/razonamiento, Hyprland, permisos de configuración privada y disponibilidad de metadatos de recuperación. No lee credenciales ni conversaciones y no consulta modelos. Los valores de modelo del supervisor y las preferencias de Codex se marcan como declarativos.
- `pyproject.toml` define el paquete y el comando `chatbridge`, instalado dentro del entorno virtual del checkout. No modifica PATH ni configuración global.
- Se añadió una prueba de integración local que termina por completo un proceso Python tras conservar una respuesta pendiente, inicia un proceso nuevo con el mismo perfil dedicado y recupera `PROJECT_FINISHED` sin volver a llamar al desarrollador simulado.
- El sondeo de estado de Codex realiza el handshake oficial antes de `thread/list`, filtra por un ID explícito y solicita solo metadatos con `useStateDbOnly`. Se probó mediante app-server local con un ID sintético y respondió `not_found`. No se consultó directamente ninguna base interna ni se interpretó ese resultado como estado de un hilo real. La [documentación oficial de app-server](https://github.com/openai/codex/blob/main/codex-rs/app-server/README.md) explica el filtro por ID y los fallos posibles de una lectura DB-only.

## Validación

- Repetición de las pruebas de navegador local con Playwright y Brave; ninguna conecta proveedores ni consume cuota.
- Recuperación de proceso completo reiniciado con página loopback, perfil temporal y supervisor/desarrollador simulados.
- Pruebas de ciclo simulado, sesión web local, errores, respuestas incompletas, reordenamiento DOM, cambios de página, recuperación, pausa, reanudación, cierre seguro y prevención de duplicados.
- Pruebas de teclas en un pseudoterminal: solo se despachan P/R/F y se restaura el modo de terminal original.
- Instalación editable en `.venv`; se verificó el comando `chatbridge --version`, el menú y `chatbridge --demo`.
- Diagnóstico ejecutado localmente. El resultado mostró Python 3.14.8, Playwright 1.65.0, Brave 157 y Codex CLI 0.172.0. El modelo y el razonamiento se detectaron como preferencias declarativas, pero sus valores locales no se publican.
- El sondeo oficial con el ID ficticio `00000000-0000-4000-8000-000000000001` terminó correctamente con `not_found`, sin modelo ni acceso directo a la base de Codex.
- Suite completa: **152 pruebas correctas, 0 fallidas, 0 omitidas**.

Las pruebas F de dos turnos con Codex real no se ejecutaron; requieren confirmación del usuario y pueden consumir cuota. Tampoco se conectó ChatGPT Instant ni otro supervisor externo. Una página loopback no verifica selección de modelo, autenticación, continuidad de conversaciones externas ni límites de uso del proveedor.

## Límites operativos

El cambio de foco y workspace validado por el usuario en Hito 05B no se altera en este hito. La suite automatizada no reemplaza una nueva prueba manual de escritorio.

En una ejecución normal, `Ctrl+C` solicita el cierre seguro y deja terminar la operación activa. Una interrupción abrupta, como matar ChatBridge con `SIGKILL`, puede dejar vivo un proceso Codex: el CLI se lanza en una sesión de proceso separada para que Ctrl+C no interrumpa accidentalmente el turno. ChatBridge no termina a la fuerza una operación ambigua. `--resume` conserva la barrera de revisión humana; incluso el estado `idle` no prueba que exista una respuesta completa.

## Uso local

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
chatbridge
chatbridge --diagnose
chatbridge --demo
```

Actualización desde un checkout actualizado: `python -m pip install -e . --upgrade`. Desinstalación del comando: `python -m pip uninstall chatbridge`. No se instala globalmente. La guía completa está en [guía de uso](guia-de-uso.md).

## Cierre

La candidata 0.1.0 incluye solo el núcleo local validado. No se creó release ni tag. Hito 08 termina aquí; la continuación requiere revisión de los cambios y las pruebas manuales del usuario.
