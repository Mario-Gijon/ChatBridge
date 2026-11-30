# Guía de uso de ChatBridge

Para probar el ciclo simulado desde cero, sigue el [inicio rápido](../README.md). Esta guía cubre la configuración, los modos de ejecución y el contrato del supervisor.

## Instalar y abrir

Desde la raíz del checkout, crea un entorno dedicado e instala el comando solo dentro de él:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
chatbridge --version
```

No se cambia PATH ni la configuración de shell. Para actualizar desde un checkout actualizado, ejecuta `python -m pip install -e . --upgrade` con `.venv` activo. Para desinstalar el comando ejecuta `python -m pip uninstall chatbridge`; después puedes desactivar y eliminar `.venv` manualmente.

Ejecuta `chatbridge` o `python -m chatbridge` para abrir el menú:

| Opción | Acción |
| --- | --- |
| 1 | Preparar un proyecto nuevo; si se configura un supervisor web, pedir confirmación antes de iniciar Codex. |
| 2 | Preparar o reutilizar la configuración de un proyecto existente y, con un supervisor web, pedir confirmación antes de iniciar Codex. |
| 3 | Elegir un ID local para recuperar una sesión interrumpida. |
| 4 | Consultar sesiones anteriores. |
| 5 | Configurar sin iniciar una sesión. |
| 6 | Ejecutar el demo totalmente simulado, sin necesitar configuración ni cuota. |
| 7 | Diagnosticar herramientas y estado local sin iniciar modelos. |
| 0 | Salir. |

Las opciones 1 y 2 no inician Codex hasta que se presenta y confirma el modelo y razonamiento efectivos. La configuración inicial usa el supervisor `mock`, que sirve para demos y no se combina con Codex real; configura un supervisor web con autorización expresa para una sesión real. Una configuración existente solo se reemplaza al crear un proyecto nuevo si se escribe expresamente `REEMPLAZAR`; se puede elegir otra ruta privada con `--config`.

## Requisitos para el supervisor web

Instala Playwright en un entorno con Python 3.11 o posterior. Si `supervisor.browser.executable_path` está vacío, ChatBridge busca Brave o Chromium del sistema y luego usa el Chromium de Playwright si lo tienes instalado. Puedes seleccionar un ejecutable del sistema indicando su ruta en la configuración.

Un supervisor externo requiere HTTPS y autorización expresa del proveedor, además de la confirmación local. El flujo no incluye un conector para ChatGPT. El directorio de trabajo configurado pasa las comprobaciones de ChatBridge, y Codex aplica su propio sandbox y sus aprobaciones. Conserva los archivos de configuración privada y perfiles fuera de Git.

## Configuración

Ejecuta el asistente de preparación:

```bash
python -m chatbridge --setup
```

La primera vez pregunta por el directorio de trabajo, uno o varios repositorios autorizados, adaptadores, modelos, conversación Codex, límite, modo de navegador y forma de inicio. Si ya hay configuración, ofrece reutilizarla sin volver a introducir los datos; al editarla, sus valores sirven de respuesta predeterminada. En los campos opcionales, escribe `-` para vaciar el valor anterior. Se guarda fuera de Git en `$XDG_CONFIG_HOME/chatbridge/config.toml` o `~/.config/chatbridge/config.toml`, con permisos privados. `--config RUTA` elige otra ruta; el asistente rechaza destinos dentro de cualquier repositorio o del proyecto.

No se crean archivos en el proyecto seleccionado y no se cambia su historial Git, ramas, remotos ni cambios existentes. Las rutas de trabajo y repositorios son comprobaciones operativas, no un sandbox: Codex mantiene su propia configuración de sandbox y aprobaciones. No se guarda ninguna credencial. La plantilla manual `config.example.toml` sigue disponible; las rutas relativas de archivos TOML se resuelven desde ese archivo. `--run` usa la configuración privada existente; `--config RUTA` también se aplica a los demás comandos.

La plantilla muestra estas opciones:

- `[project]`: directorio de trabajo, repositorios autorizados y, opcionalmente, referencias documentales/visuales por ruta. No se copian ni se analizan.
- `[codex]`: modelo, razonamiento e ID opcional explícito de conversación que se desea reanudar. Los valores vacíos heredan los valores efectivos del CLI; sin ID explícito se inicia un hilo nuevo, nunca se selecciona la última conversación global.
- `[supervisor]`: adaptador `mock` (solo demo) o `browser` (sesión real), modelo previsto (Instant por defecto) y selección declarativa de conversación (`new`/`existing`). La interfaz web no cambia automáticamente ni el modelo ni la conversación.
- `[supervisor.browser]`: URL y origen autorizados, timeout, modo visible/headless, ejecutable, perfil dedicado opcional y autorización expresa del proveedor.
- `[supervisor.browser.selectors]`: campo, botón, mensajes, atributo de ID estable, señal de finalización y selector visible que confirma que terminó de cargar el historial inicial. Los selectores de error e intervención humana son opcionales. Si falta la señal de historial, el adaptador se detiene por timeout en vez de arriesgarse a ejecutar un mensaje antiguo.
- `[session]`: máximo de intercambios (`0` ilimitado), política de inicio y, para el modo de prompt local, la ruta del archivo autorizado.

### Elegir cómo inicia el ciclo

El asistente muestra tres opciones explícitas:

- **A — Esperar un mensaje nuevo.** El adaptador web espera la señal fiable de historial cargado, registra los IDs iniciales y espera un ID nuevo. No procesa mensajes del historial, aunque sean prompts completos.
- **B — Usar un prompt local elegido.** ChatBridge lee el archivo seleccionado una vez y envía su contenido directamente a Codex como primer prompt. Solo guarda la ruta en la configuración; el contenido no se copia al repositorio ni se muestra en el resumen de ejecución.
- **C — Pedir al supervisor que empiece.** ChatBridge envía una instrucción fija una sola vez y espera una respuesta nueva. El historial inicial se omite igual que en A.

Los tres modos mantienen el mismo navegador y la misma página durante la ejecución. El modo `new`/`existing` del supervisor y su modelo son declarativos: abre o crea manualmente la conversación elegida y comprueba su modelo antes de ejecutar. ChatBridge no toma la última conversación global ni finge haber cambiado el modelo.

El modo visible (`headless = false`) es el predeterminado. Una ejecución mantiene una única ventana, página y contexto de Playwright para todos los intercambios. No abre una ventana por mensaje ni solicita cambios de workspace. El adaptador actualiza el campo de texto y activa el botón mediante eventos DOM, sin enfocar controles ni usar teclado, ratón o portapapeles globales. Una ventana recién creada todavía puede recibir el foco inicial que asigne el compositor; durante los intercambios el usuario puede cambiarlo por su cuenta. En Hito 05B, el usuario confirmó que diez intercambios terminaron en 54 segundos mientras alternaba entre los workspaces 2 y 5, sin retorno involuntario al workspace 5.

Para mantener el terminal y el supervisor web en el workspace 5 de Hyprland, cambia allí manualmente antes de lanzar ChatBridge. La ventana del navegador se crea en el workspace activo según la política normal del compositor; organiza las ventanas con tus atajos de mosaico habituales. ChatBridge no cambia el workspace ni bloquea los cambios manuales. La prueba `--demo-web-long` se suscribe en modo de solo lectura al socket de eventos de Hyprland: imprime workspace y clase de la ventana activa, omite títulos y no guarda datos. No modifica la configuración del compositor.

Sin `profile_directory`, cada ejecución comienza con un contexto nuevo que no conserva autenticación entre ejecuciones. El perfil persistente es opcional: usa una ruta dedicada, fuera de los repositorios autorizados, y nunca reutilices ni copies el perfil habitual de Brave/Chromium. Chromium puede guardar automáticamente datos del sitio, incluida una sesión autenticada; ChatBridge no lee ni exporta cookies, tokens o credenciales. Mantén esa carpeta privada y fuera de Git. No se automatiza el inicio de sesión.

## Comandos

El menú utiliza las mismas funciones que los comandos directos. Para consultar las opciones avanzadas:

```bash
chatbridge --help
chatbridge --diagnose
```

El diagnóstico consulta versiones, disponibilidad de Playwright y navegador, estado resumido de autenticación de Codex, preferencias declaradas, disponibilidad de Hyprland, permisos del archivo privado y presencia de metadatos de recuperación. No lee tokens ni conversaciones, no realiza consultas de modelo y no modifica la configuración. Las preferencias de modelo y razonamiento no equivalen a una ejecución verificada.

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

`--run` no acepta `adapter = "mock"`: los mensajes preparados para la demostración no se envían a Codex real.

### Pruebas reales opcionales de Codex

```bash
python -m chatbridge --test-codex
python -m chatbridge --test-web-codex
```

Ambos comandos requieren confirmación expresa de posible consumo de cuota. El segundo usa un directorio experimental temporal y local, tareas breves de solo lectura y la página de supervisor loopback. Comprueba dos turnos y la continuidad del mismo ID. Estas opciones no se ejecutan en la suite automática.

## Controles de ejecución

Durante `--run`, la terminal muestra el PID de ChatBridge, el tiempo transcurrido, el número de intercambio, el estado del ciclo y eventos observables del Codex CLI: comandos iniciados, códigos de salida, rutas modificadas y errores. Los comandos se filtran para ocultar cadenas que parecen credenciales, y las rutas externas se reducen. No muestra prompts, contenido parcial de mensajes, razonamiento, salidas de comandos ni eventos JSONL sin filtrar. Las secuencias ANSI/OSC y controles C0/C1 se eliminan de comandos, rutas, respuestas y otros textos dinámicos. Los filtros de credenciales son parciales, no una garantía de que no aparezcan secretos. La respuesta se recoge de `--output-last-message` tras finalizar el proceso y validar `turn.completed`; solo entonces se entrega al supervisor. No se guardan registros del progreso. La respuesta final queda visible en el scrollback de la terminal.

Mientras ChatBridge se ejecuta en una terminal interactiva, sus teclas locales son `P` para pedir una pausa al terminar el intercambio actual, `R` para reanudar y `F` para solicitar el cierre seguro. Solo se leen desde el TTY de ese proceso; no hay atajos globales ni capturas de otras aplicaciones. El modo del terminal se restaura al terminar. `Ctrl+C` y `SIGTERM` también solicitan el cierre seguro. La terminal muestra el estado al recibir una tecla.

En `--run`, `Ctrl+C` o `SIGTERM` pide una finalización segura: espera al Codex que ya trabaja, invoca una vez `prompts/safe_shutdown.md` y recoge el informe. Si ya se envió una respuesta al supervisor, consume su siguiente respuesta completa sin iniciar el prompt que contenga y luego intenta entregar el informe de cierre. No inicia otro prompt de implementación. El estado separa la generación del informe en Codex de su entrega al supervisor. Si Codex no puede generar el informe o falla la entrega, el cierre queda incompleto. Si solo falla la entrega, ChatBridge guarda una copia privada recuperable en `$XDG_STATE_HOME/chatbridge/pending-shutdown/` (o `~/.local/state/chatbridge/pending-shutdown/`) con permisos `0700` para el directorio y `0600` para el archivo. No reintenta automáticamente. Al alcanzar `max_exchanges` se usa el mismo cierre; con `0`, el ciclo sigue hasta `PROJECT_FINISHED` o una solicitud de cierre.

Si prefieres controlar el proceso desde otra terminal, envía señales al PID que ChatBridge muestra al arrancar:

```bash
kill -USR1 <pid>  # pausa después del intercambio actual
kill -USR2 <pid>  # reanuda el mismo runner y los mismos adaptadores
kill -TERM <pid>  # finalización segura
```

Una pausa conserva la ventana del navegador abierta. Puedes cambiar de workspace manualmente mientras el proceso sigue esperando o recibe eventos; el ciclo no usa el workspace activo como señal de progreso. `PROJECT_FINISHED` es terminal y no dispara otro prompt. El fin del ciclo tampoco cierra por sí solo la ventana visible: pulsa Enter cuando quieras cerrarla. El API `BrowserSupervisor.close()` realiza el cierre explícito.

## Consultar y recuperar sesiones

Las ejecuciones de `--run` crean un ID de sesión local y lo muestran en terminal. El estado se guarda en `$XDG_STATE_HOME/chatbridge/sessions/` o, si no está definido, en `~/.local/state/chatbridge/sessions/`. ChatBridge crea directorios con permisos `0700` y archivos con `0600`; el estado nunca se escribe en el proyecto. El formato es JSON, con escrituras atómicas y un número de versión.

```bash
python -m chatbridge --sessions
python -m chatbridge --status ID
python -m chatbridge --resume ID
```

`--status` enseña la fase, el hilo de Codex, el progreso, el tipo de operación pendiente y la ruta privada de su archivo, pero no muestra el prompt ni la respuesta. Los contenidos completos solo se conservan cuando hacen falta para continuar una operación segura: un prompt recibido antes de Codex, una respuesta completa antes de entregarla o un informe de cierre antes de enviarlo. Después de que `send()` retorna, ChatBridge conserva la respuesta ordinaria hasta recibir el siguiente mensaje del supervisor; ese mensaje confirma que el ciclo externo avanzó. Si el proceso se interrumpe antes, `--resume` espera la respuesta y no reenvía el contenido. Si no llega ninguna, el archivo queda para inspección humana. La identidad web y los IDs de mensajes se comparan mediante huellas; no se guardan cookies, tokens, perfiles ni eventos JSONL.

`--resume ID` vuelve a cargar la configuración normal (o la indicada con `--config`), compara su huella con la sesión guardada y solicita una confirmación literal de modelo y razonamiento. No toma el último hilo global de Codex. No vuelve a aplicar el modo de inicio si ya quedó marcado como ejecutado. Para el navegador exige un perfil dedicado persistente, una URL que identifique la conversación y que la instantánea de IDs del historial anterior siga presente. Si espera una respuesta, puede aceptar una sola respuesta nueva; si hay mensajes múltiples, mensajes anteriores desaparecidos o cambia la identidad, se detiene sin enviar ni ejecutar.

Fases y decisión de recuperación:

| Fase guardada | Acción de `--resume` |
| --- | --- |
| Inicio todavía no aplicado | Puede continuar la política configurada una vez, tras validar la configuración. |
| Prompt completo recibido o seleccionado y aún no ejecutado | Reutiliza el archivo privado del prompt y el hilo explícito si ya existe. |
| Codex con ejecución o resultado desconocidos | Se detiene para que la persona compruebe el hilo existente; nunca repite el prompt. |
| Respuesta completa pendiente de entrega | Reconciliará la conversación y entregará la respuesta guardada sin volver a llamar a Codex. |
| Respuesta enviada, esperando confirmación del supervisor | Conserva la respuesta, espera una nueva respuesta y nunca vuelve a enviarla automáticamente. |
| Envío al supervisor incierto | Se detiene para inspección manual y no reenvía. |
| Esperando al supervisor o en pausa | Comprueba la conversación y el historial antes de continuar. |
| Informe de cierre listo, sin envío iniciado | Puede entregar el informe guardado una vez; no vuelve a pedirlo a Codex. |
| Instrucción de cierre en curso o envío del informe incierto | Se detiene para revisión humana y no repite la instrucción ni el envío. |
| Sesión finalizada | No se puede reanudar. |

Cuando detecta una interrupción durante Codex y tiene el ID explícito del hilo, `--resume` consulta el estado de ese hilo mediante el `thread/list` local de `codex app-server`, limitado a ese ID y a metadatos indexados (`useStateDbOnly`); no solicita turnos ni interpreta el preview. Si Codex lo marca activo, inactivo, no encontrado o no se puede consultar, la recuperación sigue detenida: el estado operativo no prueba si el último encargo acabó y se guardó completo. La persona debe revisar manualmente el hilo guardado; que el PID haya desaparecido tampoco demuestra el resultado. En la validación de este hito, el app-server local no pudo abrir su base SQLite de memoria porque el entorno de ejecución solo permite lectura; el sondeo se registró como no disponible y no se cambió la configuración de Codex. En una interfaz web, el retorno de `send()` confirma la operación DOM, no una confirmación protocolaria del proveedor; el siguiente mensaje sirve como señal de progreso. Si la interrupción ocurre dentro de la llamada de envío, la confirmación queda ambigua y ChatBridge no repite. No promete ejecución exactamente una vez para operaciones externas.

`flock` evita que dos procesos ChatBridge usen la misma sesión o el mismo ID de conversación Codex. No controla Codex u otras aplicaciones iniciadas por separado. Los bloqueos se liberan al terminar el proceso. Las configuraciones, tareas y respuestas privadas que deban conservarse son responsabilidad del usuario; elimina manualmente los archivos locales cuando ya no los necesites.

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

El selector `history_ready` debe representar que la interfaz terminó de hidratar el historial, no un elemento genérico como `body`. ChatBridge espera a que se haga visible antes de tomar la instantánea inicial. Si la interfaz no ofrece esa señal, no es adecuada para iniciar el adaptador de forma segura.

El envío DOM no genera eventos de teclado/ratón confiables del sistema. Algunas interfaces podrían requerir entrada confiable y no aceptar un `click()` DOM; en tal caso el adaptador debe detenerse. La compatibilidad visual se verifica solo con la página local controlada. La confirmación de que Hyprland mantiene otro workspace activo durante toda la prueba visible corresponde a una comprobación manual.

## Pruebas

```bash
python -m unittest discover -v
```

Las pruebas automatizadas no consumen cuota de IA. Las de Codex usan un ejecutable falso con eventos progresivos; las de navegador requieren Playwright y Brave/Chromium, y prueban solo una página local. Las pruebas de persistencia simulan reinicios del proceso Python y adaptadores; no conectan proveedores externos. Consulta [ROADMAP.md](../ROADMAP.md), [Hito 04](HITO-04.md), [Hito 05](HITO-05.md), [Hito 05B](HITO-05B.md), [Hito 06](HITO-06.md) y [Hito 07](HITO-07.md), además de los informes de [Hito 00](HITO-00.md), [Hito 01](HITO-01.md), [Hito 02](HITO-02.md) y [Hito 03B](HITO-03B.md).
