# ChatBridge

ChatBridge reúne los contratos y prototipos locales del intercambio entre un supervisor y Codex. El supervisor simulado sigue siendo la opción predeterminada. El Hito 03B añade un adaptador genérico para páginas web de chat autorizadas, validado solo con una página local controlada. No hay integración configurada con un proveedor externo.

## Límites

- `--demo` solo usa el supervisor y el desarrollador simulados; no llama a modelos.
- El adaptador Codex hereda sandbox y aprobaciones del CLI. No interpreta prompts ni respuestas, no reintenta y no selecciona otra conversación de forma implícita.
- `BrowserSupervisor` automatiza únicamente selectores DOM configurados en una página cuyo origen se autoriza explícitamente. Usa un proceso headless y un contexto de navegador temporal; no carga perfiles existentes, accede a cookies o credenciales, usa el portapapeles ni controla entradas globales.
- El adaptador de navegador no elude CAPTCHA, controles de acceso o límites. Requiere autorización del proveedor antes de conectarlo a una interfaz externa. En este hito solo se probó con una página local.
- La lista de repositorios autorizados permite validar el directorio configurado, pero no es un sandbox. Codex aplica sus propios permisos.
- La prueba real opcional de Codex es de solo lectura, requiere terminal y confirmación explícita del modelo y razonamiento del CLI, y puede consumir cuota existente. No se ejecuta en el demo ni durante las pruebas automatizadas.
- No se guardan credenciales, sesiones de navegador, prompts, respuestas ni registros de conversación en el repositorio.

## Requisitos

Python 3.11 o posterior. Playwright se usa para `BrowserSupervisor`; instalar las dependencias con `python -m pip install -r requirements.txt`. Codex CLI se necesita solo para usar `CodexDeveloper` o ejecutar la prueba real opcional.

## Demostración simulada

```bash
python -m chatbridge --demo
```

Se carga `config.toml` si existe en el directorio actual; en caso contrario se usa `config.example.toml`. Para indicar otra configuración:

```bash
python -m chatbridge --demo --config /ruta/a/config.toml
```

Copia `config.example.toml` a `config.toml` para personalizarla. El archivo local está excluido de Git. Las rutas relativas se resuelven desde el propio TOML. `authorized_repositories` debe contener directorios existentes y el directorio de trabajo debe estar dentro de uno de ellos.

El demo recibe tres prompts progresivamente, espera una respuesta simulada completa por cada uno, la envía una vez al supervisor y finaliza con `PROJECT_FINISHED`.

## Adaptador Codex

`chatbridge.codex.CodexDeveloper` implementa el protocolo asíncrono `Developer.respond(prompt)`. Envía el prompt UTF-8 completo por stdin y espera el cierre del proceso, eventos JSONL válidos y el archivo final `--output-last-message`. Conserva el identificador recibido en `thread.started`, también si un evento posterior falla, para continuar el hilo con `codex exec resume <id>`. Una reanudación que devuelva otro ID se rechaza. No hay reintentos automáticos.

El adaptador comprueba `codex login status` y bloquea la ejecución si no confirma la sesión ChatGPT del CLI o detecta una API key, un proveedor alternativo o un perfil que no pueda resolver de forma segura. No abre archivos de credenciales ni muestra valores secretos. Lee únicamente los archivos `config.toml` de sistema, usuario y proyecto necesarios para clasificar proveedor y obtener ajustes. Los campos vacíos `codex.model` y `codex.reasoning_effort` se omiten para heredar los ajustes detectables del CLI; si no se resuelven ambos, bloquea la llamada. El CLI instalado puede consultarse con `codex exec --help` y `codex exec resume --help`.

Los ajustes del CLI no se infieren de Codex Desktop. La comprobación usa los valores efectivos detectables por el CLI y los muestra localmente antes de la prueba opcional; nunca publica la configuración privada.

Para una comprobación manual que sí usa Codex:

```bash
python -m chatbridge --test-codex
```

El comando comprueba autenticación y los dos ajustes efectivos, muestra modelo y razonamiento en la terminal, y exige escribir exactamente `PROBAR <modelo> <razonamiento>` antes de enviar dos consultas breves. Una consulta inicia un hilo con una referencia aleatoria; la segunda reanuda ese mismo hilo y comprueba que conserva la referencia. Si no puede resolver los ajustes, no inicia Codex. Usa `--sandbox read-only` y un subdirectorio experimental temporal dentro del repositorio autorizado que se elimina al terminar. El hilo se conserva en el almacenamiento local habitual del CLI para poder reanudarlo entre las dos consultas; los archivos de sesión no forman parte del repositorio.

## Estado de la integración con ChatGPT

El adaptador real del supervisor no está habilitado. Sign in with ChatGPT permite a una app local llamar a Responses con autorización de uso del plan, pero para Plus OpenAI documenta que esa actividad comparte el límite de cinco horas con las demás apps y Codex. Codex app-server ofrece turnos y reanudación de su propio hilo, pero no convierte ese hilo en el chat normal de ChatGPT ni da acceso al historial existente. Las extensiones de Apps documentan el envío de mensajes desde una app alojada en ChatGPT; no se encontró en la especificación inspeccionada una interfaz completa para que ChatBridge reciba automáticamente la respuesta del chat y ejecute sin la superficie anfitriona. La evidencia y los límites están en [docs/HITO-03.md](docs/HITO-03.md).

Para integrar el adaptador en código:

```python
from chatbridge.codex import CodexDeveloper

developer = CodexDeveloper(config, session_id="identificador-opcional")
respuesta_completa = await developer.respond(prompt_completo)
identificador = developer.session_id
```

No compartas ese identificador si pertenece a una conversación privada. Para una conversación nueva, `session_id` empieza vacío y el adaptador guarda el ID devuelto por Codex.

## Protocolo del supervisor

Un prompt completo usa un sobre:

```text
BEGIN_CODEX_PROMPT
Contenido completo del prompt
END_CODEX_PROMPT
```

Los mensajes independientes `PROJECT_FINISHED` y `REQUIRES_HUMAN` finalizan o pausan el ciclo. Se reconocen solo si constituyen el mensaje completo del supervisor. El texto dentro del sobre se transmite intacto.

## Adaptador web aislado

`chatbridge.browser.BrowserSupervisor` implementa el contrato `Supervisor`. Abre una página en un navegador headless nuevo y un contexto temporal vacío. La URL debe coincidir con `authorized_origin`; la navegación principal a otro origen se bloquea. La conversación se localiza con selectores CSS configurados por quien integra el adaptador.

Para usar Chromium incluido por Playwright, instala su navegador con `python -m playwright install chromium`. En Arch Linux también puedes reutilizar el ejecutable del sistema, por ejemplo `/usr/bin/chromium` o `/usr/bin/brave`, pasándolo como `executable_path`; no se modifica su perfil ni la configuración global.

```python
from chatbridge.browser import BrowserPageSelectors, BrowserSupervisor

selectors = BrowserPageSelectors(
    composer="textarea#prompt",
    send_button="button#send",
    assistant_messages="article[data-role='assistant']",
    streaming_indicator="[aria-busy='true']",
    human_intervention="[data-state='requires-human']",
    error_indicator="[role='alert']",
)

supervisor = BrowserSupervisor(
    "http://127.0.0.1:8765/chat",
    authorized_origin="http://127.0.0.1:8765",
    selectors=selectors,
    executable_path="/usr/bin/chromium",
)
```

El adaptador llena el campo mediante DOM y hace clic en el botón configurado. Espera una respuesta nueva después del historial inicial, comprueba que el indicador de generación haya desaparecido y que el texto se mantenga estable, y solo entonces devuelve sus fragmentos. Un envío pendiente no se repite; ante error, desconexión o timeout se detiene. El marcador `REQUIRES_HUMAN` se transmite para que `SessionRunner` pause. Los selectores y el origen dependen de cada interfaz y no se proporcionan configuraciones de proveedores.

No se importan cookies, estado de almacenamiento, tokens, perfiles o datos de sesión; se rechazan credenciales y parámetros de consulta en la URL; no se abren endpoints privados ni se usan teclado, ratón, portapapeles o foco global. El contexto se cierra al terminar y no persiste. CAPTCHA y controles de acceso requieren intervención humana; no se intenta resolverlos. Ver [docs/HITO-03B.md](docs/HITO-03B.md) para pruebas y límites.

## Pruebas

```bash
python -m unittest discover -v
```

Las pruebas del adaptador Codex usan un ejecutable falso y no invocan un modelo real. Las pruebas Playwright usan un servidor loopback y se omiten si Playwright y Brave/Chromium no están instalados. Consulta [ROADMAP.md](ROADMAP.md) y los informes de [Hito 00](docs/HITO-00.md), [Hito 01](docs/HITO-01.md), [Hito 02](docs/HITO-02.md), [Hito 03](docs/HITO-03.md) y [Hito 03B](docs/HITO-03B.md).
