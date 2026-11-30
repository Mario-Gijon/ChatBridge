# ChatBridge

ChatBridge reúne los contratos y prototipos locales del intercambio entre un supervisor y Codex. En este hito el supervisor sigue siendo simulado; el adaptador de Codex ya puede ejecutarse desde Python, pero el demo no lo invoca.

## Límites

- `--demo` solo usa el supervisor y el desarrollador simulados; no llama a modelos.
- El adaptador Codex hereda sandbox y aprobaciones del CLI. No interpreta prompts ni respuestas, no reintenta y no selecciona otra conversación de forma implícita.
- La lista de repositorios autorizados permite validar el directorio configurado, pero no es un sandbox. Codex aplica sus propios permisos.
- La prueba real opcional es de solo lectura, efímera, requiere terminal y confirmación del modelo mostrado, y puede consumir cuota existente.
- No se implementa conexión con ChatGPT, automatización del navegador ni interfaz gráfica.
- No se guardan credenciales, sesiones de navegador, prompts, respuestas ni registros de conversación en el repositorio.

## Requisitos

Python 3.11 o posterior. Codex CLI se necesita solo para usar `CodexDeveloper` o ejecutar la prueba real opcional. No hay dependencias Python externas.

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

`chatbridge.codex.CodexDeveloper` implementa el protocolo asíncrono `Developer.respond(prompt)`. Envía el prompt UTF-8 completo por stdin y espera el cierre del proceso, eventos JSONL válidos y el archivo final `--output-last-message`. Conserva el identificador recibido para continuar el hilo con `codex exec resume <id>`.

Los campos vacíos `codex.model` y `codex.reasoning_effort` se omiten para heredar la configuración del CLI. Los valores explícitos se pasan al CLI. El adaptador no fija sandbox ni aprobaciones. El CLI instalado puede consultarse con `codex exec --help` y `codex exec resume --help`.

Para una comprobación manual que sí usa Codex:

```bash
python -m chatbridge --test-codex
```

El comando comprueba autenticación y el modelo efectivo, muestra los ajustes, y exige escribir exactamente `PROBAR <modelo>` antes de iniciar una consulta breve. Si no puede determinar el modelo heredado, se detiene sin consultar; configura `[codex].model` para hacer la comprobación. La llamada usa `--sandbox read-only`, `--ephemeral` y un directorio experimental temporal dentro del repositorio autorizado que se elimina al terminar. No se ejecuta durante unittest ni durante el demo.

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

## Pruebas

```bash
python -m unittest discover -v
```

Las pruebas del adaptador usan un ejecutable falso y no invocan un modelo real. Consulta [ROADMAP.md](ROADMAP.md) y los informes de [Hito 00](docs/HITO-00.md), [Hito 01](docs/HITO-01.md) y [Hito 02](docs/HITO-02.md).
