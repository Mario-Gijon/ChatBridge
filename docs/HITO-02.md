# Hito 02 — Adaptador local de Codex

Estado: completado. Este hito no conectó un modelo real y no inició una prueba que consuma cuota.

## Implementación

`chatbridge/codex.py` implementa el contrato `Developer.respond(prompt)`. Usa `asyncio.create_subprocess_exec` sin shell, manda el prompt UTF-8 por stdin y espera hasta que el proceso termine mientras `communicate` drena stdout y stderr. El adaptador valida el JSONL, requiere `thread.started`, `turn.started` y `turn.completed`, verifica el código de salida y solo devuelve el texto completo de `--output-last-message`.

Cada llamada crea un directorio temporal privado distinto y lo elimina al terminar. Si falla una ejecución no hay respuesta parcial ni reintento. Una conversación nueva conserva el ID `thread.started`; las siguientes llamadas usan `codex exec resume <id>`. También se admite un ID inicial explícito. Nunca se usa `--last`. La instancia y las demás instancias del proceso rechazan una segunda ejecución concurrente con el mismo ID.

## CLI comprobado

En esta máquina se verificó `codex-cli 0.172.0`, con `codex exec --help` y `codex exec resume --help`. El CLI expone stdin mediante `-`, `--json`, `--output-last-message`, `--model`, `--config` y la reanudación por ID explícito. La forma `codex exec --cd <directorio> resume ...` fue aceptada por la ayuda instalada; se usa para dirigir también la continuación al directorio configurado. Las opciones de configuración y seguridad se heredan salvo modelo o razonamiento declarados en ChatBridge.

La documentación oficial describe el flujo JSONL y sus eventos de inicio/finalización, la salida final a archivo y `exec resume <SESSION_ID>`. También indica que una reanudación conserva sandbox y permisos del hilo, y que `--cd` permite cambiar su directorio de trabajo. [Modo no interactivo de Codex](https://developers.openai.com/codex/non-interactive-mode).

## Modelo y razonamiento

Si `[codex].model` tiene valor se pasa como `--model`; si `[codex].reasoning_effort` tiene valor se pasa como `--config model_reasoning_effort=...`. Si están vacíos se omiten y el CLI hereda sus ajustes. La prueba real opcional consulta únicamente el archivo de configuración de Codex y nunca la interfaz gráfica. Si no puede identificar el modelo efectivo, aborta antes de ejecutar. Presenta el modelo detectado y exige la confirmación literal `PROBAR <modelo>`.

No se fija un modelo en el repositorio, no se cambia la configuración global, no hay fallback de modelo o proveedor y no se activa facturación adicional. Una llamada real puede consumir cuota existente; por eso el comando opcional espera confirmación en una terminal interactiva.

## Restricciones, permisos y errores

Antes de iniciar Codex se comprueba que el directorio de trabajo y todos los repositorios configurados sigan existiendo, y que el directorio de trabajo esté bajo un repositorio autorizado. Esta lista solo valida rutas: **no constituye un sandbox**. El adaptador normal no pasa opciones que amplíen o reduzcan las restricciones, y hereda el sandbox y el sistema de aprobaciones del CLI.

La ejecución clasifica ausencia de CLI, autenticación, modelo, cuota, permisos/aprobaciones, red, interrupción, salida no cero, eventos JSONL inválidos o incompletos y respuesta final ausente/vacía. Los mensajes de excepción no incluyen el prompt, la respuesta, stderr ni eventos crudos. No hay espera máxima ni terminación automática de un proceso largo.

La prueba real explícita usa un subdirectorio experimental temporal bajo el directorio validado, solicita solo una respuesta breve, pasa `--sandbox read-only` y `--ephemeral`, y elimina el directorio al terminar. El prompt no solicita inspeccionar archivos; el sandbox impide modificarlos y la respuesta no se imprime. No se ejecuta con el demo ni con unittest.

## Conversaciones de Codex Desktop

El mecanismo oficial del CLI documenta reanudar por `SESSION_ID`; por ello se puede intentar continuar un hilo si el usuario ya dispone de un ID que el CLI acepte. No se documenta una garantía de interoperabilidad con conversaciones creadas en Codex Desktop ni una vía soportada en este hito para descubrir sus IDs. No se leen ni modifican archivos internos de sesiones.

Hay reportes públicos de conflictos `already has an active writer` al transferir hilos entre Desktop y CLI en versiones anteriores. Por tanto, no se promete compatibilidad con un hilo que Desktop tenga abierto; el error se devuelve sin intentar acceder a archivos internos ni recurrir a otro mecanismo. [Reporte en el repositorio oficial de Codex](https://github.com/openai/codex/issues/37403).

## Comandos y pruebas

Demo sin llamadas reales:

```bash
python -m chatbridge --demo
```

Consulta real opcional, interactiva, solo lectura y con confirmación:

```bash
python -m chatbridge --test-codex
```

Suite automatizada:

```bash
python -m unittest discover -v
```

Resultado: 46 pruebas superadas (28 preexistentes y 18 nuevas del adaptador). Las pruebas del adaptador utilizan exclusivamente un ejecutable falso; no se hizo ninguna consulta real. El demo del Hito 01 continúa funcionando.

## Límites pendientes

- La integración del supervisor con ChatGPT sigue fuera de alcance.
- La pausa, reanudación del ciclo completo y recuperación segura entre procesos corresponden a hitos posteriores.
- No se validó contra una conversación real ni se comprobó una conversación Desktop concreta.
- La lista de repositorios de ChatBridge no reemplaza el sandbox propio de Codex.
