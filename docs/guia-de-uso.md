# Guía de uso de ChatBridge

Para probar el ciclo simulado desde cero, sigue el [inicio rápido](../README.md). Esta guía cubre la configuración, los modos de ejecución y el contrato del supervisor.

## Requisitos para el supervisor web

Instala Playwright en un entorno con Python 3.11 o posterior. Si `supervisor.browser.executable_path` está vacío, ChatBridge busca Brave o Chromium del sistema y luego usa el Chromium de Playwright si lo tienes instalado. Puedes seleccionar un ejecutable del sistema indicando su ruta en la configuración.

Un supervisor externo requiere HTTPS y autorización expresa del proveedor, además de la confirmación local. El flujo no incluye un conector para ChatGPT. El directorio de trabajo configurado pasa las comprobaciones de ChatBridge, y Codex aplica su propio sandbox y sus aprobaciones. Conserva los archivos de configuración privada y perfiles fuera de Git.

## Configuración

Copia `config.example.toml` a `config.toml`. `config.toml` está excluido de Git; las rutas relativas se resuelven desde el archivo de configuración. También puedes pasar una ruta con `--config`.

La plantilla muestra estas opciones:

- `[project]`: directorio de trabajo y lista de repositorios autorizados.
- `[codex]`: modelo, razonamiento e ID opcional de una conversación que se desea reanudar. Los valores vacíos heredan los valores efectivos del CLI.
- `[supervisor]`: adaptador `mock` o `browser`.
- `[supervisor.browser]`: URL y origen autorizados, timeout, modo visible/headless, ejecutable, perfil dedicado opcional y autorización expresa del proveedor.
- `[supervisor.browser.selectors]`: campo, botón, mensajes, atributo de ID estable y atributo/valor que señalan que la respuesta está completa. Los selectores de error e intervención humana son opcionales.
- `[session]`: máximo de intercambios. `0` significa que no hay límite.

El modo visible (`headless = false`) es el predeterminado. Una ejecución mantiene una única ventana, página y contexto de Playwright para todos los intercambios. No abre una ventana por mensaje ni solicita cambios de workspace. El adaptador actualiza el campo de texto y activa el botón mediante eventos DOM, sin enfocar controles ni usar teclado, ratón o portapapeles globales. Una ventana recién creada todavía puede recibir el foco inicial que asigne el compositor; durante los intercambios el usuario puede cambiarlo por su cuenta.

Para mantener el terminal y el supervisor web en el workspace 5 de Hyprland, cambia allí manualmente antes de lanzar ChatBridge. La ventana del navegador se crea en el workspace activo según la política normal del compositor; organiza las ventanas con tus atajos de mosaico habituales. ChatBridge no cambia el workspace ni bloquea los cambios manuales. La prueba `--demo-web-long` se suscribe en modo de solo lectura al socket de eventos de Hyprland: imprime workspace y clase de la ventana activa, omite títulos y no guarda datos. No modifica la configuración del compositor.

Sin `profile_directory`, cada ejecución comienza con un contexto nuevo que no conserva autenticación entre ejecuciones. El perfil persistente es opcional: usa una ruta dedicada, fuera de los repositorios autorizados, y nunca reutilices ni copies el perfil habitual de Brave/Chromium. Chromium puede guardar automáticamente datos del sitio, incluida una sesión autenticada; ChatBridge no lee ni exporta cookies, tokens o credenciales. Mantén esa carpeta privada y fuera de Git. No se automatiza el inicio de sesión.

## Comandos

### Demo completamente simulada

```bash
python -m chatbridge --demo
```

Recorre tres prompts simulados y termina al recibir `PROJECT_FINISHED`.

### Integración web local con desarrollador simulado

```bash
python -m chatbridge --demo-web
```

Abre la página local de prueba y muestra tres etapas **simuladas** por intercambio. La salida lleva la marca `[SIMULADO]`; no ejecuta Codex ni consume cuota. Mantiene la ventana abierta después de terminar. Pulsa Enter en la terminal cuando quieras cerrarla. Para validar sin ventana:

```bash
python -m chatbridge --demo-web --headless
```

Para mantener actividad durante unos 60 segundos mientras cambias manualmente de workspace:

```bash
python -m chatbridge --demo-web-long
```

La prueba visible ejecuta diez intercambios loopback con cinco fases simuladas por respuesta y muestra los límites de cada operación. El observador correlaciona temporalmente los eventos que Hyprland expone, sin registrar títulos ni enviar órdenes. `python -m chatbridge --demo-web-long --headless` ejecuta la misma secuencia sin ventana; para comprobar que puedes quedarte en otro workspace usa el modo visible.

### Ejecución configurada con Codex real

```bash
python -m chatbridge --run
```

Requiere terminal interactiva y confirmación exacta del modelo y razonamiento efectivos. Puede consumir cuota. Con un supervisor web externo, también exige que `provider_automation_authorized = true` y una confirmación adicional del host; usa esta opción únicamente si el proveedor autorizó expresamente la automatización. No se prueba un servicio externo en este hito.

### Pruebas reales opcionales de Codex

```bash
python -m chatbridge --test-codex
python -m chatbridge --test-web-codex
```

Ambos comandos requieren confirmación expresa de posible consumo de cuota. El segundo usa un directorio experimental temporal y local, tareas breves de solo lectura y la página de supervisor loopback. Comprueba dos turnos y la continuidad del mismo ID. Estas opciones no se ejecutan en la suite automática.

## Controles de ejecución

Durante `--run`, la terminal muestra el tiempo transcurrido, el número de intercambio, el estado del ciclo y eventos observables del Codex CLI: comandos iniciados, códigos de salida, rutas modificadas y errores. Los comandos se filtran para ocultar cadenas que parecen credenciales, y las rutas externas se reducen. No muestra prompts, contenido parcial de mensajes, razonamiento, salidas de comandos ni eventos JSONL sin filtrar. La respuesta se recoge de `--output-last-message` tras finalizar el proceso y validar `turn.completed`; solo entonces se entrega al supervisor. No se guardan registros del progreso. La respuesta final queda visible en el scrollback de la terminal.

En `--run`, `Ctrl+C` o `SIGTERM` pide una finalización segura: espera al Codex que ya trabaja, invoca una vez `prompts/safe_shutdown.md` y recoge el informe. Si ya se envió una respuesta al supervisor, consume su siguiente respuesta completa sin iniciar el prompt que contenga y luego intenta entregar el informe de cierre. No inicia otro prompt de implementación. El estado separa la generación del informe en Codex de su entrega al supervisor. Si Codex no puede generar el informe o falla la entrega, el cierre queda incompleto. Si solo falla la entrega, ChatBridge guarda una copia privada recuperable en `$XDG_STATE_HOME/chatbridge/pending-shutdown/` (o `~/.local/state/chatbridge/pending-shutdown/`) con permisos `0700` para el directorio y `0600` para el archivo. No reintenta automáticamente. Al alcanzar `max_exchanges` se usa el mismo cierre; con `0`, el ciclo sigue hasta `PROJECT_FINISHED` o una solicitud de cierre.

Desde otra terminal, envía las señales al PID del proceso:

```bash
kill -USR1 <pid>  # pausa después del intercambio actual
kill -USR2 <pid>  # reanuda el mismo runner y los mismos adaptadores
kill -TERM <pid>  # finalización segura
```

Una pausa conserva la ventana del navegador abierta. Puedes cambiar de workspace manualmente mientras el proceso sigue esperando o recibe eventos; el ciclo no usa el workspace activo como señal de progreso. `PROJECT_FINISHED` es terminal y no dispara otro prompt. El fin del ciclo tampoco cierra por sí solo la ventana visible: pulsa Enter cuando quieras cerrarla. El API `BrowserSupervisor.close()` realiza el cierre explícito.

## Protocolo del supervisor

Los mensajes son completos antes de interpretarse:

```text
BEGIN_CODEX_PROMPT
Contenido completo, que puede ocupar varias líneas
END_CODEX_PROMPT
```

Los únicos controles son los mensajes completos `PROJECT_FINISHED` y `REQUIRES_HUMAN`. ChatBridge no interpreta semánticamente el resto del contenido.

## Reglas del adaptador web

La interfaz autorizada debe proporcionar IDs de mensaje únicos y estables, y una señal fiable de finalización por respuesta. El adaptador no usa la estabilidad del texto como prueba de término: espera el atributo/valor configurado, o falla por timeout. Relee el mensaje nuevo por su ID aunque se reordene el DOM; si no puede distinguirlo, hay varios mensajes nuevos o el envío quedó incierto, se detiene sin reenviar. Bloquea cambios inesperados de página, redirecciones principales y páginas emergentes. Error, desconexión y solicitud de intervención humana se notifican al ciclo.

Estas señales dependen del contrato real de la interfaz. Un selector configurado incorrectamente no constituye una señal fiable; no se incluyen configuraciones para proveedores concretos.

El envío DOM no genera eventos de teclado/ratón confiables del sistema. Algunas interfaces podrían requerir entrada confiable y no aceptar un `click()` DOM; en tal caso el adaptador debe detenerse. La compatibilidad visual se verifica solo con la página local controlada. La confirmación de que Hyprland mantiene otro workspace activo durante toda la prueba visible corresponde a una comprobación manual.

## Pruebas

```bash
python -m unittest discover -v
```

Las pruebas automatizadas no consumen cuota de IA. Las de Codex usan un ejecutable falso con eventos progresivos; las de navegador requieren Playwright y Brave/Chromium, y prueban solo una página local. Consulta [ROADMAP.md](../ROADMAP.md), [Hito 04](HITO-04.md), [Hito 05](HITO-05.md) y [Hito 05B](HITO-05B.md), además de los informes de [Hito 00](HITO-00.md), [Hito 01](HITO-01.md), [Hito 02](HITO-02.md) y [Hito 03B](HITO-03B.md).
