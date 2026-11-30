# Hito 01 — Diseño ejecutable y configuración local

## Implementación

- Cargador TOML sin dependencias externas. Valida directorio de trabajo, lista no vacía de repositorios locales autorizados, adaptador supervisor, valores declarativos del modelo y workspace, y límite de intercambios.
- Las rutas relativas se resuelven desde el archivo TOML. El modelo y el esfuerzo de Codex vacíos se representan como `None`, indicando herencia de la configuración local; no se leen ni modifican ajustes globales.
- Protocolo estricto: solo mensajes completos `PROJECT_FINISHED` y `REQUIRES_HUMAN` son controles. Los prompts necesitan un sobre completo. Fragmentos parciales se concatenan y el texto del prompt se transmite sin interpretación.
- Ciclo con cinco estados: esperando al supervisor, esperando al desarrollador, pausado, finalizado y error. El contador avanza solo tras devolver con éxito la respuesta completa al supervisor.
- `MockSupervisor` entrega mensajes por fragmentos; `MockDeveloper` devuelve una respuesta de ejemplo que conserva el prompt recibido. No hay conexión real ni tareas semánticas.
- Punto de entrada `python -m chatbridge --demo`; carga `config.toml` local si existe o usa la plantilla.

## Decisiones

- Codex real se deja para el Hito 02. Se usará subprocess de Python, según la decisión del usuario. Este hito no instala SDK ni otras dependencias.
- El adaptador `mock` es el único permitido. El modelo `Instant` y el workspace preferido 5 son declarativos; no hay aplicación de esos valores ni movimiento de ventanas.
- `max_exchanges = 0` significa sin límite. La demostración termina mediante `PROJECT_FINISHED`.
- Una respuesta del supervisor que no coincide exactamente con un control ni con un sobre completo produce estado `error`; no se recorta, interpreta ni adivina.
- Los errores del desarrollador o de envío al supervisor no cuentan como intercambios completados y no provocan reenvíos automáticos.

## Uso

```bash
python -m chatbridge --demo
python -m chatbridge --demo --config /ruta/a/config.toml
python -m unittest discover -v
```

La configuración completa de ejemplo está en `config.example.toml`. Para usar rutas o valores propios, copiarla a `config.toml`, que Git ignora. La configuración de ejemplo autoriza solo el directorio del checkout donde reside.

## Pruebas y demostración

- `python -m unittest discover -v`: 28 pruebas, todas correctas.
- `python -m chatbridge --demo`: tres prompts recibidos y transmitidos completos; tres respuestas enviadas; estado `finalizado`; motivo `PROJECT_FINISHED`.
- `git diff --check`: sin errores.
- No se hizo ninguna petición de red o de modelo.

## Limitaciones

- El adaptador supervisor y el desarrollador son simulados. No se conecta a ChatGPT ni a Codex.
- El modelo de supervisor y el workspace no se aplican.
- No hay persistencia ni reanudación de una sesión del demo.
- Un fallo durante el envío deja el intercambio sin contar y termina en error. No se reintenta para evitar duplicados.
- No se prueba interacción con ventanas, teclado, ratón, portapapeles o perfiles de Brave.

## Propuesta para el Hito 02

Implementar el adaptador de Codex con `subprocess.Popen` o `asyncio.create_subprocess_exec`, prompts por stdin y un directorio temporal/local ignorado para eventos JSONL y respuesta final. Usar un ejecutable simulado en las pruebas para verificar argumentos, respuesta, salida fallida, falta de respuesta, interrupción y continuación por ID sin invocar ningún modelo. Mantener el modelo y razonamiento heredados salvo que el usuario los configure explícitamente. No implementar aún integración con ChatGPT.
