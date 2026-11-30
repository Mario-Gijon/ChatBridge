# Hito 07 — Persistencia, recuperación y cierre seguro

## Resultado

ChatBridge conserva puntos de recuperación privados de las ejecuciones configuradas y puede continuar fases cuyo resultado está confirmado. La recuperación es deliberadamente conservadora ante operaciones externas que podrían haberse ejecutado antes de una interrupción.

El estado se guarda como JSON con versión en `$XDG_STATE_HOME/chatbridge/sessions/` o, si no está definido, `~/.local/state/chatbridge/sessions/`. ChatBridge crea los directorios con permisos `0700` y los metadatos, bloqueos y archivos temporales con `0600`; las actualizaciones usan reemplazo atómico y sincronización. No guarda estado dentro del proyecto autorizado. El registro contiene rutas y opciones necesarias para comprobar que se reanuda el mismo proyecto, configuración, modelo, razonamiento e identidad del supervisor. Para el navegador conserva hashes de los IDs ya procesados, no marca como antiguo un mensaje nuevo que llegó durante una interrupción. No contiene credenciales, cookies, tokens, perfil del navegador ni eventos JSONL.

Los prompts recibidos, las respuestas completas de Codex y los informes de cierre solo se escriben en archivos privados separados mientras una operación los necesita para recuperarse. Al recibir una respuesta nueva del supervisor, la respuesta anterior pendiente se elimina. El bloqueo `flock` impide que dos procesos ChatBridge usen la misma sesión o conversación Codex al mismo tiempo; no coordina otras aplicaciones ni procesos Codex independientes.

## Comandos

```bash
python -m chatbridge --sessions
python -m chatbridge --status ID
python -m chatbridge --resume ID
```

`--sessions` enumera metadatos breves. `--status` muestra el estado, la fase y el tipo de operación pendiente, sin revelar el texto guardado. `--resume` vuelve a cargar la configuración normal —o la indicada con `--config`—, compara su huella, comprueba los ajustes efectivos de Codex y requiere confirmación literal antes de reanudar. Nunca elige la conversación global más reciente ni crea silenciosamente un hilo sustituto.

Para recuperar el supervisor web hace falta un perfil Playwright dedicado y persistente, una URL que identifique la conversación y un historial con IDs estables que pueda reconciliarse. La recuperación rechaza mensajes desaparecidos, cambios de identidad, varios mensajes nuevos ambiguos y cualquier estado de envío incierto. El perfil normal de Brave no se reutiliza ni se inspecciona.

## Recuperación e intervención humana

Se pueden recuperar prompts completos que aún no se han enviado a Codex, respuestas completas que Codex ya terminó y cuyo envío aún no empezó, respuestas ordinarias cuyo envío fue confirmado y esperan el siguiente mensaje del supervisor, informes de cierre guardados antes de empezar su envío, y pausas con historial reconciliable. Una respuesta ordinaria ya enviada se conserva para no repetirla; la recuperación espera la siguiente respuesta del supervisor antes de iniciar otro intercambio.

Si el proceso se interrumpió durante un turno de Codex, durante la generación del informe de cierre o mientras enviaba un mensaje al supervisor, ChatBridge no repite la operación. Para una interrupción Codex intenta consultar `thread/list` mediante el app-server local oficial, limitado al ID explícito, a los metadatos indexados y sin solicitar turnos. El estado operativo por sí solo no prueba que el resultado completo se guardara: cualquier interrupción incierta requiere que la persona compruebe manualmente Codex y el supervisor. Tampoco se confía únicamente en que haya desaparecido el PID.

En la comprobación de este hito, el app-server local devolvió el estado como no disponible porque no pudo abrir su base SQLite de memoria en el entorno de ejecución de solo lectura. No se modificó la configuración de Codex ni se intentó cambiar permisos globales. En consecuencia, no se afirma que el estado de una ejecución interrumpida de Codex pueda verificarse en esta máquina.

Una configuración cambiada, estado JSON dañado o versión incompatible detiene la recuperación. Una operación externa incierta no tiene garantía de ejecución exactamente una vez: ChatBridge evita duplicarla y deja la decisión a una persona.

Si se pide finalizar antes de que Codex haya empezado, la sesión termina sin crear un hilo nuevo ni consumir cuota. Si Codex ya está trabajando, ChatBridge espera ese turno, conserva la respuesta y puede ejecutar una sola instrucción de cierre. La instrucción y el informe se marcan antes de cada operación externa; una interrupción ambigua no vuelve a ejecutar automáticamente el prompt de cierre ni vuelve a enviar el informe.

## Validación

La suite automatizada ejecutó **137 pruebas: 120 correctas y 17 omitidas**. Las omitidas necesitan Playwright y Brave/Chromium y prueban la interfaz web local controlada. Las pruebas ejecutadas cubren reinicios completos de Python, respuesta conservada y entregada sin repetir Codex, operación Codex incierta, pausa, cierre interrumpido, informe de cierre con resultado desconocido, límites de cuota simulados, envío incierto, configuración modificada, estado dañado o incompatible, tipo de archivo pendiente incompatible, negativa a crear estado dentro del proyecto autorizado, permisos, escritura atómica, preservación del límite de mensajes ya procesados y exclusión mutua entre procesos.

Las pruebas usaron ejecutables y adaptadores falsos, páginas loopback y temporales de prueba. No se hicieron consultas a modelos, no se conectaron servicios externos ni se cambiaron configuraciones del escritorio. La corrección de foco y workspace del Hito 05B no se modificó.

## Limitaciones

- Solo se recuperan automáticamente fases con operaciones confirmadas y supervisor reconciliable.
- Las conversaciones existentes del supervisor requieren perfil dedicado persistente y URL específica. Sin ellos, una sesión web interrumpida queda para intervención humana.
- El estado de `thread/list` no contiene prueba suficiente de que un turno ambiguo terminó correctamente; exige revisión humana incluso cuando figura inactivo.
- Los bloqueos cubren procesos ChatBridge en Linux, no otras herramientas que abran la misma conversación.
- El estado local puede contener temporalmente un prompt o una respuesta pendiente; está protegido por permisos del sistema de archivos. El usuario puede borrar esos archivos cuando ya no los necesite.

## Archivos relacionados

- [Guía de uso](guia-de-uso.md)
- [Roadmap](../ROADMAP.md)
- [Pruebas de persistencia](../tests/test_persistence.py)
