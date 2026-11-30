# ChatBridge

ChatBridge es un prototipo local en Python que coordina turnos entre un supervisor y Codex CLI. Recoge un encargo completo, lo pasa a Codex y devuelve la respuesta final al supervisor. Los turnos de Codex continúan en la misma conversación, con la configuración del CLI.

La versión disponible incluye un supervisor simulado y una demo progresiva con una página web local. ChatBridge lee eventos JSONL del Codex CLI en vivo y enseña resúmenes filtrados en el terminal; solo envía al supervisor la respuesta final completa. Estas pruebas locales no usan modelos ni consumen cuota. No incluye una integración automática con ChatGPT: el adaptador web requiere una interfaz y autorización del proveedor.

## Prueba rápida

Con Python 3.11 o posterior, ejecuta desde la raíz del repositorio:

```bash
python -m chatbridge --demo
```

La demo intercambia tres encargos simulados y se detiene cuando el supervisor indica que el trabajo ha terminado.

Para probar durante aproximadamente un minuto el cambio manual de workspace con actividad visible:

```bash
python -m chatbridge --demo-web-long
```

La prueba usa exclusivamente la página loopback y Codex simulado; imprime cada fase y observa cambios de workspace/foco de Hyprland sin enviar órdenes ni guardar títulos. Cambia de workspace manualmente varias veces durante los diez intercambios. Añade `--headless` para ejecutar la prueba local sin ventana.

Para probar el adaptador web con una página temporal en tu propio equipo, prepara un entorno virtual con Playwright:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m chatbridge --demo-web --headless
```

Quita `--headless` si quieres ver la demo en una ventana. En modo visible, la terminal espera a que pulses Enter para cerrarla.

## Configuración y estado

Inicia el asistente de configuración con:

```bash
python -m chatbridge --setup
```

Guarda la configuración privada en `$XDG_CONFIG_HOME/chatbridge/config.toml` o `~/.config/chatbridge/config.toml`. Puede reutilizarse o editarse sin crear archivos en el proyecto seleccionado. `--run` y las demos leen esa configuración; `--config RUTA` permite indicar otra ubicación privada. El asistente guarda rutas de referencias, nunca copia documentos ni imágenes.

La [guía de uso](docs/guia-de-uso.md) explica los tres modos de inicio, el archivo TOML, la ejecución con Codex real y los controles de pausa y cierre. La ejecución real pide confirmación y puede consumir cuota.

- [config.example.toml](config.example.toml) es la plantilla de configuración local.
- [Hito 04](docs/HITO-04.md) recoge lo que se validó con la demo local.
- [Hito 05](docs/HITO-05.md) describe el progreso en vivo, la ejecución mientras se cambia de workspace y los límites de validación de escritorio.
- [Hito 05B](docs/HITO-05B.md) documenta la causa del cambio involuntario de workspace, la mitigación y su validación manual por el usuario.
- [Hito 06](docs/HITO-06.md) documenta la preparación de proyectos, conversaciones e inicios explícitos.
- [Roadmap](ROADMAP.md) muestra qué partes del proyecto siguen pendientes.
