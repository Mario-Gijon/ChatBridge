# ChatBridge

ChatBridge conecta un supervisor con Codex mediante adaptadores pequeños. El Hito 04 reúne la configuración, `BrowserSupervisor`, `CodexDeveloper` y `SessionRunner`; no añade una interfaz gráfica, base de datos ni servicio permanente.

## Límites y autorización

- `--demo` es totalmente simulado. `--demo-web` usa una página temporal en `127.0.0.1` y `MockDeveloper`; no llama a modelos.
- El supervisor web genérico solo acepta el origen y los selectores configurados. Para un origen externo exige HTTPS, una indicación local de autorización del proveedor y confirmación interactiva antes de `--run`. La confirmación local no sustituye la autorización del proveedor.
- No se eluden CAPTCHA, acceso, condiciones del servicio ni límites. No se usan endpoints privados ni APIs adicionales de IA, y no se cambia automáticamente de modelo.
- `CodexDeveloper` conserva el mismo ID de conversación durante la ejecución. Hereda sandbox y aprobaciones del CLI; ChatBridge no reduce sus controles.
- El directorio autorizado sirve para validar el workspace, no es un sandbox. Codex aplica sus propios permisos.
- Las pruebas automatizadas usan respuestas simuladas y una página local; no consumen cuota de IA ni se conectan a supervisores externos.
- No guardes credenciales, prompts privados, respuestas, registros de conversación ni datos de navegador en Git.

## Requisitos e instalación

Python 3.11 o posterior. Instala Playwright y, si no usarás Brave/Chromium del sistema, el Chromium administrado por Playwright:

```bash
python -m pip install -r requirements.txt
python -m playwright install chromium
```

En Arch Linux también se puede indicar un ejecutable instalado del sistema en `supervisor.browser.executable_path`, por ejemplo `/usr/bin/brave` o `/usr/bin/chromium`. Si está vacío, ChatBridge busca Brave o Chromium y después deja que Playwright use su Chromium. No se copia ni se abre el perfil habitual del navegador.

## Configuración

Copia `config.example.toml` a `config.toml`. `config.toml` está excluido de Git; las rutas relativas se resuelven desde el archivo de configuración. También puedes pasar una ruta con `--config`.

La plantilla muestra estas opciones:

- `[project]`: directorio de trabajo y lista de repositorios autorizados.
- `[codex]`: modelo, razonamiento e ID opcional de una conversación que se desea reanudar. Los valores vacíos heredan los valores efectivos del CLI.
- `[supervisor]`: adaptador `mock` o `browser`.
- `[supervisor.browser]`: URL y origen autorizados, timeout, modo visible/headless, ejecutable, perfil dedicado opcional y autorización expresa del proveedor.
- `[supervisor.browser.selectors]`: campo, botón, mensajes, atributo de ID estable y atributo/valor que señalan que la respuesta está completa. Los selectores de error e intervención humana son opcionales.
- `[session]`: máximo de intercambios. `0` significa que no hay límite.

El modo visible (`headless = false`) es el predeterminado. Una ejecución mantiene una única ventana, página y contexto de Playwright para todos los intercambios. No abre una ventana por mensaje ni solicita cambios de workspace. ChatBridge no usa APIs de foco, teclado, ratón o portapapeles globales. El compositor puede enfocar normalmente una ventana recién creada; el usuario puede cambiar el foco por su cuenta.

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

Abre la página local de prueba, intercambia dos mensajes con `MockDeveloper` y mantiene la ventana abierta después de terminar. Pulsa Enter en la terminal cuando quieras cerrarla. Para validar en segundo plano sin ventana:

```bash
python -m chatbridge --demo-web --headless
```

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

En `--run`, `Ctrl+C` o `SIGTERM` pide una finalización segura: espera al Codex que ya trabaja, invoca una vez `prompts/safe_shutdown.md` y recoge el informe. Si ya se envió una respuesta al supervisor, consume su siguiente respuesta completa sin iniciar el prompt que contenga y luego intenta entregar el informe de cierre. No inicia otro prompt de implementación. Si falla Codex, falta cuota o no puede enviarse el informe, se informa que el cierre quedó incompleto. Al alcanzar `max_exchanges` se usa el mismo cierre; con `0`, el ciclo sigue hasta `PROJECT_FINISHED` o una solicitud de cierre.

Desde otra terminal, envía las señales al PID del proceso:

```bash
kill -USR1 <pid>  # pausa después del intercambio actual
kill -USR2 <pid>  # reanuda el mismo runner y los mismos adaptadores
kill -TERM <pid>  # finalización segura
```

Una pausa conserva la ventana del navegador abierta. `PROJECT_FINISHED` es terminal y no dispara otro prompt. El fin del ciclo tampoco cierra por sí solo la ventana visible: pulsa Enter cuando quieras cerrarla. El API `BrowserSupervisor.close()` realiza el cierre explícito.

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

## Pruebas

```bash
python -m unittest discover -v
```

Las pruebas de Codex usan un ejecutable falso. Las pruebas del navegador requieren Playwright y Brave/Chromium, y prueban solo una página local. Consulta [ROADMAP.md](ROADMAP.md) y [docs/HITO-04.md](docs/HITO-04.md), además de los informes de [Hito 00](docs/HITO-00.md), [Hito 01](docs/HITO-01.md), [Hito 02](docs/HITO-02.md), [Hito 03](docs/HITO-03.md) y [Hito 03B](docs/HITO-03B.md).
