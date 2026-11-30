# Hito 04 — Integración del ciclo completo y controles de ejecución

## Resultado

Se conectaron las piezas existentes (`BrowserSupervisor`, `CodexDeveloper`, `SessionRunner` y la configuración TOML) sin crear infraestructura permanente. La sesión admite supervisores `mock` y `browser`, un ID de conversación de Codex opcional, modelo/razonamiento, directorio y repositorios autorizados, timeout web y límite de intercambios.

`--demo` continúa siendo completamente simulado. `--demo-web` usa una página temporal servida únicamente en `127.0.0.1` y `MockDeveloper`. `--run` es la vía configurable de Codex real y exige confirmar de manera interactiva el modelo y el razonamiento antes de empezar. No se ejecutó en este hito. Para una URL web externa se requieren HTTPS, autorización expresa del proveedor configurada localmente y confirmación adicional del host. No se conectó ninguna URL externa.

La configuración personal se copia a `config.toml`, excluido por Git. No se añade ni registra credencial alguna.

## Ventana y sesión de navegador

El modo visible es el predeterminado (`headless = false`); `--demo-web --headless` permite probar sin ventana. Cada `BrowserSupervisor` crea una instancia independiente, una sola página y un solo contexto para toda la ejecución, y reutiliza esas mismas instancias entre intercambios. La prueba de integración confirma que no se abre una página por prompt. La pausa no cierra la ventana. El fin del ciclo (`PROJECT_FINISHED` o cierre seguro) tampoco cierra por sí solo la ventana visible: `--demo-web` y `--run` esperan Enter para que el usuario decida cuándo cerrarla.

ChatBridge no llama a Hyprland, no cambia workspace, no toma foco por comandos y no usa teclado, ratón o portapapeles global. La ventana visible de Brave se abrió en workspace 1 y Hyprland la enfocó al crearla conforme a la política normal del compositor. Durante la ejecución no se observó otro cambio; después del cierre se restauró la ventana anterior como activa. No se modificó configuración global de Hyprland. El comportamiento de foco inicial lo determina el compositor; la aplicación no ofrece una garantía de ventana visible sin foco inicial.

La persistencia entre ejecuciones es optativa mediante `profile_directory`. El directorio debe estar dedicado a ChatBridge y permanecer fuera de los repositorios autorizados; se rechazan perfiles estándar de Brave/Chromium. La prueba abre y cierra dos contextos persistentes sucesivos en el mismo directorio dedicado, sin copiar o leer perfiles existentes. No se validó una autenticación real. Un contexto sin perfil dedicado empieza vacío en cada ejecución y no conserva autenticación. Playwright documenta que un contexto persistente guarda datos de navegación en el directorio indicado y que un contexto no persistente está aislado de otros contextos: [BrowserType.launch_persistent_context](https://playwright.dev/python/docs/api/class-browsertype#browser-type-launch-persistent-context), [Browser.new_context](https://playwright.dev/python/docs/api/class-browser#browser-new-context). ChatBridge no lee ni exporta cookies, tokens o credenciales; Chromium puede retener datos del sitio dentro del perfil persistente, que debe mantenerse privado y fuera de Git.

## Señales y protección del adaptador

- Cada mensaje del asistente requiere un ID DOM único y estable y un atributo/valor de finalización configurado. El adaptador no infiere que terminó porque el texto se estabilice.
- La página se busca por ID al leer la respuesta, por lo que el reordenamiento de mensajes antiguos no cambia la selección. Si aparecen varias respuestas nuevas, falta o cambia el ID, falta la señal de finalización o se supera el timeout, se detiene ante la incertidumbre.
- Una solicitud de envío queda pendiente hasta que se recibe una respuesta completa. Si el click o la respuesta son inciertos, un segundo envío se rechaza y no hay reintento automático.
- La navegación principal debe permanecer en la URL configurada. Se bloquean redirecciones o cambios inesperados de página y las páginas emergentes. Las desconexiones, indicadores de error e intervenciones humanas se notifican; `REQUIRES_HUMAN` pausa el ciclo.
- La autorización externa se limita a una comprobación de configuración y confirmación local; quien ejecute ChatBridge sigue siendo responsable de obtener la autorización específica del proveedor. No hay mecanismos para evadir controles ni límites.

La señal de finalización y el ID de mensaje deben representar garantías reales de la interfaz elegida. ChatBridge no valida semánticamente esos atributos ni suministra selectores para proveedores concretos.

## Controles del ciclo

- **Pausa:** `SIGUSR1` pide parar en el próximo límite seguro. Si Codex está trabajando, se espera a que concluya y se entrega su respuesta; no comienza otro prompt.
- **Reanudación:** `SIGUSR2` continúa el mismo `SessionRunner`, navegador, página y contexto.
- **Cierre seguro:** `Ctrl+C` o `SIGTERM` bloquean nuevos prompts. El runner espera la llamada Codex actual y envía una sola vez `prompts/safe_shutdown.md`. Tras recoger el informe, si ya había enviado una respuesta al supervisor, consume la siguiente respuesta completa y la descarta sin ejecutarla como hito; así sincroniza la página antes de entregar el informe. No genera un nuevo prompt de implementación. Una cuota agotada, una respuesta incompleta o un fallo de entrega dejan `shutdown_complete = false` y se informan explícitamente.
- **Límite:** `max_exchanges = 0` es ilimitado; un valor positivo ejecuta ese número de intercambios ordinarios y luego pide el cierre seguro. El intercambio de cierre no se cuenta como uno ordinario.
- **Fin normal:** `PROJECT_FINISHED` finaliza sin enviar el prompt de cierre.

No se hicieron llamadas reales a Codex en estas pruebas. El cierre se probó únicamente con desarrolladores y supervisores simulados.

## Comandos

```bash
python -m chatbridge --demo
python -m chatbridge --demo-web
python -m chatbridge --demo-web --headless
python -m chatbridge --run
python -m chatbridge --test-codex
python -m chatbridge --test-web-codex
python -m unittest discover -v
```

`--run`, `--test-codex` y `--test-web-codex` pueden consumir cuota; requieren terminal interactiva y confirmación exacta. `--test-web-codex` usa el supervisor local y una carpeta experimental temporal, con dos tareas cortas de solo lectura. No se inició porque no hubo una confirmación del usuario para consumir cuota.

## Validación

Se ejecutó la suite completa con Playwright 1.65.0 y Brave disponible. Las pruebas del navegador sirvieron únicamente la fixture local. No hicieron consultas de IA ni solicitudes a proveedores externos.

| Cobertura | Resultado |
| --- | --- |
| Tres intercambios, modo ilimitado, `PROJECT_FINISHED` | OK |
| Límite de intercambios y un solo prompt de cierre | OK |
| Pausa durante Codex, espera del turno, reanudación con los mismos adaptadores | OK |
| Cierre solicitado durante un intercambio y preservación del ID de conversación | OK |
| Cuota agotada, respuesta de cierre vacía y fallo al entregar el informe | OK; cierre marcado incompleto sin reintentos |
| Respuesta incompleta, timeout, error, desconexión e intervención humana | OK |
| ID/orden DOM, respuestas ambiguas, redirección y prevención de envíos duplicados | OK |
| Misma página y contexto durante dos turnos; contexto persistente dedicado en ejecuciones sucesivas | OK |
| `--demo` y `--demo-web --headless` | OK |
| Preflight no interactivo y rechazo de confirmación de cuota | OK; Codex no se inicia |
| Ventana visible local bajo Hyprland, mismo workspace, cierre explícito | OK; se observó el enfoque inicial normal de Hyprland |

Resultado de la suite:

```text
Ran 83 tests in 21.993s
OK
```

La prueba visible completó dos intercambios y terminó por `PROJECT_FINISHED`. La sonda observó solo el identificador/clase de la ventana activa y el workspace: la ventana previa estaba en workspace 1, Brave apareció también en workspace 1 y quedó activa durante la prueba; al pulsar Enter para cerrar la demo, volvió a quedar activa la ventana previa. El usuario no cambió manualmente de ventana durante esa prueba, así que no se afirma que se haya validado concurrencia interactiva real. No se cambió el workspace ni se modificó configuración de escritorio.

## Limitaciones

- No se implementa interfaz gráfica ni un mecanismo de recuperación persistente del estado del ciclo.
- La ventana visible nueva puede recibir foco inicial según las reglas del compositor. Evitar ese comportamiento requeriría una regla de ventana de escritorio; este hito no modifica Hyprland.
- No se probó enfocar voluntariamente otra ventana mientras el adaptador trabajaba, autenticación persistente real, una interfaz de un proveedor ni `--run` con Codex real.
- Las pruebas automatizadas de Codex usan un ejecutable simulado. `--test-web-codex` y `--test-codex` no se ejecutaron.
- El perfil dedicado persistente puede conservar datos del sitio dentro de Chromium. Debe mantenerse local, privado y excluido de Git; no se copia el perfil habitual.

## Archivos principales

- `chatbridge/runtime.py`: composición de adaptadores y señales del proceso.
- `chatbridge/session.py`: ciclo, pausa, límite y finalización segura.
- `chatbridge/browser.py`: supervisión DOM en una página aislada.
- `chatbridge/local_web.py`: fixture loopback temporal.
- `chatbridge/integration.py`: prueba real opcional, confirmada y de solo lectura.
- `prompts/safe_shutdown.md`: instrucción única de estabilización.
- `tests/`: validaciones simuladas y locales.
