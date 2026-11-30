# ChatBridge

ChatBridge es un prototipo local en Python que coordina turnos entre un supervisor y Codex CLI. Recoge un encargo completo, lo pasa a Codex y devuelve la respuesta final al supervisor. Los turnos de Codex continúan en la misma conversación, con la configuración del CLI.

La versión disponible incluye un supervisor simulado y una demo con una página web local. Son dos formas de probar el ciclo sin usar modelos ni consumir cuota. La conexión con el ChatGPT habitual sigue pendiente de una interfaz autorizada por el proveedor.

## Prueba rápida

Con Python 3.11 o posterior, ejecuta desde la raíz del repositorio:

```bash
python -m chatbridge --demo
```

La demo intercambia tres encargos simulados y se detiene cuando el supervisor indica que el trabajo ha terminado.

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

La [guía de uso](docs/guia-de-uso.md) explica el archivo TOML, la ejecución con Codex real, los controles de pausa y cierre y el formato de mensajes. La ejecución con Codex real pide confirmación y puede consumir cuota.

- [config.example.toml](config.example.toml) es la plantilla de configuración local.
- [Hito 04](docs/HITO-04.md) recoge lo que se validó con la demo local.
- [Roadmap](ROADMAP.md) muestra qué partes del proyecto siguen pendientes.
