# Hito 06 — Selección de proyectos y conversaciones existentes

## Resultado

Se añadió `python -m chatbridge --setup`, un asistente de terminal que crea o reutiliza la configuración privada de ChatBridge. La configuración predeterminada queda en `$XDG_CONFIG_HOME/chatbridge/config.toml` o `~/.config/chatbridge/config.toml`, fuera de Git y con permisos de archivo `0600`. `--config RUTA` permite indicar otra ubicación privada. El asistente rechaza enlaces simbólicos y destinos dentro de un repositorio Git, y no escribe archivos en el proyecto seleccionado.

El asistente admite proyectos vacíos y proyectos existentes, varios repositorios autorizados, referencias documentales/visuales por ruta, adaptador del supervisor, preferencias de navegador, límite de intercambios, modelo/razonamiento de Codex, hilo nuevo o ID explícito, y los tres modos de inicio. Reutilizar una configuración evita introducir los campos otra vez. Las rutas de referencias no se copian ni se analizan; el prompt local inicial se valida como texto no vacío y se lee de nuevo para enviarlo a Codex tras confirmar la ejecución, pero su contenido no se almacena en la configuración.

Los valores de modelo y conversación del supervisor y el workspace preferido son declarativos: no se cambia automáticamente la interfaz ni se mueve una ventana. Antes de una ejecución real se muestran el directorio, repositorios, modelo, razonamiento, hilo nuevo/ID explícito, límite y modo de inicio. La lista de repositorios es una comprobación de rutas, no un sandbox.

## Modos de inicio

- **A — Esperar un mensaje nuevo:** BrowserSupervisor exige un selector `history_ready` fiable y visible, registra los IDs del historial ya cargado y luego espera un ID nuevo. Si no obtiene la señal, se detiene por timeout. No procesa prompts antiguos, incluso cuando aparecen después de cargar la página.
- **B — Prompt local autorizado:** procesa una vez el contenido del archivo elegido por el usuario. Al pausar y reanudar, el mismo prompt no vuelve a ejecutarse.
- **C — Instrucción inicial:** envía una instrucción fija al supervisor una vez y espera una respuesta nueva.

Los tres modos se validaron con adaptadores simulados o la página local de Playwright. No se conectó un servicio externo ni se consumió cuota. Para un supervisor web, el usuario debe abrir manualmente la conversación elegida; el ajuste `new`/`existing` se conserva como declaración y no cambia la página.

## Configuración y controles

Comandos de preparación y ejecución:

```bash
python -m chatbridge --setup
python -m chatbridge --run
python -m chatbridge --run --config /ruta/privada/config.toml
python -m chatbridge --demo
python -m chatbridge --demo-web --headless
python -m chatbridge --test-codex
python -m chatbridge --test-web-codex
```

Las dos últimas opciones son manuales y requieren confirmación de cuota; no se ejecutaron en este hito. La suite automatizada usó Codex simulado/falso. `--run` imprime el PID para los controles existentes (`SIGUSR1` pausa, `SIGUSR2` reanuda, `SIGTERM` pide cierre seguro). Una ejecución web mantiene una instancia de navegador, página y contexto; no cambia el foco ni el workspace. El cierre del ciclo sigue separado del cierre explícito de la ventana.

La terminal elimina secuencias ANSI/OSC y controles C0/C1 de los resúmenes de comandos, rutas, mensajes de estado y respuestas. El filtrado de credenciales existente es parcial y no garantiza que todo secreto se oculte.

## Validación

Las pruebas usan directorios temporales para un proyecto nuevo y uno existente, preservan archivos previos, guardan la configuración fuera del proyecto, comprueban permisos privados, varios repositorios, referencias por ruta, ID explícito, reutilización de la configuración, prompt local sin copia de contenido y selector de navegador local. La página controlada prueba A/B/C, historial antiguo inmediato y tardío, falta de señal de historial, varios intercambios, errores y controles del navegador.

La validación de escritorio de Hito 05B también queda registrada: el usuario confirmó que diez intercambios terminaron en 54 segundos con `PROJECT_FINISHED`, mientras cambiaba manualmente entre los workspaces 2 y 5 sin retorno involuntario al 5; el navegador y la terminal siguieron visibles.

**Suite automatizada:** `.venv/bin/python -m unittest discover -v` completó **114 pruebas correctas en 33,8 s**. Incluyó BrowserSupervisor con Chromium/Playwright contra el servidor loopback controlado, configuración y proyectos temporales, los controles de sesión y el CLI falso de Codex. Ninguna prueba realizó consultas reales ni accedió a proveedores externos.

## Límites

- No se automatizó ninguna interfaz externa ni se validó el soporte de modelos o selección de conversación de un proveedor.
- La interfaz debe exponer un selector visible que indique de forma fiable que el historial inicial ya terminó de cargar; un selector genérico no es suficiente.
- Los documentos e imágenes son referencias declaradas. ChatBridge no los copia, lee ni interpreta con modelos adicionales.
- La compatibilidad visual con Hyprland se apoya en la validación manual comunicada por el usuario para Hito 05B; este hito no cambia configuración global del escritorio.
- No se consumió cuota de IA.
