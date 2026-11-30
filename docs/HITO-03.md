# Hito 03 — Validación de Codex y viabilidad del supervisor

Estado: completado con el bloqueo del supervisor documentado. No se hizo ninguna consulta real a modelos ni se inició el test opcional de continuidad.

## Correcciones del adaptador de Codex

`CodexDeveloper` comprueba el modo de acceso antes de ejecutar `codex exec`:

- Usa `codex login status` para clasificar una sesión iniciada con ChatGPT, una API key, la ausencia de sesión o un estado desconocido. Solo permite la ejecución si el CLI confirma ChatGPT.
- Revisa nombres de variables de entorno asociadas a API keys o endpoint alternativo y los campos de proveedor de los archivos `config.toml` de sistema, usuario y proyecto. Examina nombres y estructura, nunca imprime ni guarda valores secretos, y no abre archivos de credenciales ni de sesión.
- Bloquea un proveedor alternativo. Si la configuración no se puede leer o aparece un perfil activo que el adaptador no resuelve, la clasificación falla de forma cerrada y no se ejecuta Codex.

Para confirmar modelo y razonamiento, se combinan los valores explícitos de ChatBridge con los valores detectables por el CLI. No se usa la configuración de Codex Desktop como sustituto de la del CLI. Si no se confirman ambos, la ejecución y el test real se bloquean; no se cambia de modelo, proveedor ni razonamiento. La prueba opcional muestra ambos valores localmente para que el usuario los confirme; el informe y el repositorio no contienen valores privados de configuración.

Cuando llega un evento `thread.started` válido, el adaptador conserva inmediatamente el ID durante el análisis de eventos. Así, sigue disponible aunque un evento posterior sea inválido, el turno falle o el proceso termine con error. El adaptador no reenvía el prompt automáticamente. En una reanudación explícita exige que el CLI devuelva el mismo ID; de lo contrario produce `CodexSessionMismatchError`.

El bloqueo de concurrencia solo opera entre instancias dentro del mismo proceso Python. No coordina procesos independientes ni otras aplicaciones.

## Test de continuidad real, opcional

El comando preparado es:

```bash
python -m chatbridge --test-codex
```

Requiere terminal interactiva, sesión ChatGPT detectada por el CLI y modelo y razonamiento efectivos identificables. Muestra ambos ajustes en la terminal y exige escribir exactamente `PROBAR <modelo> <razonamiento>` antes de hacer nada que consuma cuota. Después ejecuta dos consultas breves en un directorio experimental:

1. Inicia un hilo con una referencia aleatoria y pide una respuesta fija.
2. Reanuda el mismo ID y comprueba que Codex devuelve esa referencia.

Ambas consultas usan `--sandbox read-only`. El directorio experimental se elimina al terminar; el hilo se conserva en el almacenamiento local normal de Codex para permitir la reanudación entre procesos CLI. No se utiliza `--ephemeral`, porque impediría esa continuidad. El texto de las respuestas no se imprime ni se añade al repositorio. Este comando no se ejecutó durante el hito.

## Investigación de interfaces oficiales

### Chat normal, Instant y uso

La documentación de límites de OpenAI, consultada el 30 de noviembre de 2026, dice que a partir de diciembre de 2026 la asignación de Plus, Pro y Business se comparte entre ChatGPT y Codex; también indica que el chat normal Instant no consume esa asignación. La página advierte que el cambio puede llegar antes a un grupo pequeño de usuarios. Por eso no se da por hecho que una modalidad externa quede exenta por llamarse Instant. [Límites de uso de ChatGPT y Codex](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-usage-limits).

### Sign in with ChatGPT y Codex app-server

Sign in with ChatGPT ofrece una vía oficial para que una app externa autorizada envíe inferencias a Responses API usando el plan ChatGPT. Una implementación requeriría registrar ChatBridge como cliente y pedir permisos separados de Responses y consentimiento del usuario. La autorización de identidad no concede acceso a las conversaciones existentes de ChatGPT. [Quickstart de SIWC](https://developers.openai.com/siwc/quickstart), [registro de clientes](https://developers.openai.com/siwc/request-client-id).

OpenAI documenta además el uso de ese token con Codex app-server: se pueden iniciar turnos, recibir eventos de respuesta y reanudar un hilo propio usando su ID. Eso permite una conversación automática independiente que podría ejecutarse sin controlar el escritorio. No equivale al chat normal de ChatGPT ni permite seleccionar o reanudar su historial de conversaciones. [Codex app-server con SIWC](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server).

La incompatibilidad decisiva es el uso: OpenAI indica que, para cuentas Plus, el límite de cinco horas se comparte entre todas las apps privadas y de código abierto que usan el plan; cada app consume el mismo total y ninguna tiene una asignación separada. SIWC también admite uso de créditos disponibles, por lo que no se puede afirmar que toda llamada quede aislada de la cuota de Codex. En consecuencia, el supervisor consumiría precisamente el fondo que el objetivo reserva a Codex. No se encontró garantía de que una solicitud externa de Responses use el chat normal Instant ni su excepción de cuota. [Cuentas, sesiones y uso de SIWC](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions), [errores y límites de SIWC](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery).

### Apps SDK, plugins y extensiones

La especificación oficial de extensiones de MCP Apps documenta `ui/message`, que permite a una app alojada en ChatGPT enviar texto a la conversación activa o iniciar una conversación nueva. La acción ocurre en el anfitrión ChatGPT; por defecto apunta a la conversación activa y envía el contenido. En la especificación inspeccionada no encontramos una API general para que un proceso externo lea automáticamente la respuesta completa del asistente, gestione el ciclo de turnos y mantenga una tarea silenciosa fuera del anfitrión. Esta última conclusión describe el alcance de la documentación revisada, no una afirmación de que ninguna capacidad pueda añadirse en el futuro. [Especificación de extensiones de MCP Apps](https://github.com/openai/mcp-extensions/blob/main/docs/spec.md), [extensiones para plugins](https://developers.openai.com/plugins/build/extensions).

La API estándar de pago permitiría implementar turnos y estado, pero facturaría uso de API y se descartó por el requisito. ChatGPT Work también está excluido. La automatización de interfaz, el acceso a cookies o sesiones y los endpoints privados quedan fuera del proyecto.

## Matriz de compatibilidad

| Requisito | Resultado de la investigación |
| --- | --- |
| Chat normal de ChatGPT e Instant | No se encontró una interfaz externa documentada para iniciar y leer turnos del chat normal. SIWC llama a Responses API. |
| Supervisor sin uso de cuota compartida | No cumple: SIWC con Plus comparte el límite de cinco horas entre apps. |
| Continuidad conversacional | Codex app-server mantiene su propio hilo; SIWC no expone el historial de los chats normales de ChatGPT. |
| Envío y recepción automáticos | Codex app-server sí documenta el ciclo de turnos y eventos para su propia conversación; `ui/message` documenta el envío desde ChatGPT, no una sesión externa bidireccional completa. |
| Sin API de pago, sin Work | SIWC evita exigir una API key de pago, pero usa el plan o créditos del usuario; Work no es necesario. |
| Sin interferir con el escritorio | Un app-server independiente puede operar por stdin/stdout; la opción `ui/message` depende del anfitrión ChatGPT. No elimina el conflicto de cuota. |

Ninguna vía investigada satisface todos los requisitos de forma simultánea. Por ese motivo el contrato del supervisor sigue implementado únicamente por el adaptador simulado. No se sustituye Instant por otro modelo o producto.

## Validación y límites pendientes

- `python -m unittest discover -v`: 55 pruebas, con ejecutable Codex falso; sin llamadas a modelos.
- `python -m chatbridge --demo`: ciclo simulado completado con `PROJECT_FINISHED`; sin red ni modelos.
- No se guardaron en Git configuraciones privadas, credenciales, estados de sesión locales, prompts ni respuestas.
- El test de continuidad quedó preparado pero no se ejecutó, para evitar consumir cuota sin confirmación explícita.
- La integración real del supervisor permanece bloqueada hasta que OpenAI documente una interfaz compatible con ChatGPT normal/Instant y que no consuma el fondo compartido usado por Codex.
