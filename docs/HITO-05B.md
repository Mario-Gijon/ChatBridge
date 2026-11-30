# Hito 05B — Corrección del foco involuntario

## Resultado

El adaptador web ya no pide a Playwright que enfoque el campo o ejecute un click de entrada. Escribe el contenido y activa el botón dentro del DOM de la página. La demo extendida permite observar durante aproximadamente un minuto si los cambios manuales de workspace coinciden con operaciones del adaptador.

La comunicación local y la prueba headless funcionan sin Codex ni servicios externos. El usuario confirmó después la prueba visible prolongada en su escritorio; los detalles están en «Validación manual del usuario».

## Validación manual del usuario

Después de publicar este hito, el usuario confirmó que la demo visible completó diez intercambios en 54 segundos y recibió `PROJECT_FINISHED`. Cambió manualmente entre los workspaces 2 y 5; ChatBridge siguió funcionando en segundo plano sin devolverlo involuntariamente al workspace 5. El navegador permaneció visible y el terminal mostró el progreso durante la ejecución.

## Investigación y causa

Se revisaron `BrowserSupervisor`, el contrato de Playwright, el proceso Brave/Chromium, la configuración activa de Omarchy y el estado de Hyprland. La lectura del socket de Hyprland mostró:

- Hyprland 0.56.2, compilación `efb50993780079460b0cbed1363e2166a2de1d9f`.
- `misc:focus_on_activate=true`. El valor proviene de la configuración predeterminada de Omarchy (`~/.local/share/omarchy/default/hypr/looknfeel.lua`, `focus_on_activate = true`). Esta opción permite que una solicitud `activate` de una aplicación enfoque su ventana y cambie al workspace en que reside.
- La ventana de la página local de ChatBridge usa la clase e `initialClass` `brave-browser` y `xwayland=false`: corre como ventana Wayland nativa. En la instantánea, la ventana estaba en el workspace 5 mientras el workspace activo era 1; la consulta no cambió ninguno de los dos.
- La regla común de Omarchy suprime `maximize`, no `activate`. Hyprland 0.56 dispone de efectos por ventana `focus_on_activate` y `suppress_event = "activate"`.
- Antes de esta corrección, el envío llamaba a `locator.fill()` y `locator.click()`. Esas acciones de Playwright enfocan y accionan controles del navegador. La combinación de esas acciones con la aceptación global de `activate` es el origen técnico más probable del retorno al workspace 5.

No se capturó una secuencia de evento `urgent`/`activewindow` durante la reproducción manual del usuario. La demo nueva escucha los eventos de workspace, ventana activa y `urgent` en el socket local de Hyprland y les pone el mismo reloj transcurrido que a los mensajes de la demo. Así, la siguiente ejecución visible permitirá confirmar o descartar la correlación. El observador no envía comandos, no imprime títulos ni guarda eventos.

Se consideró una regla persistente y específica para una ventana. No se instaló: la ventana usa la identidad Wayland compartida `brave-browser`, por lo que una regla solo por clase afectaría también otras ventanas de Brave. No se ha encontrado una identidad exclusiva fiable para el navegador dedicado. No se modificó ningún archivo de Hyprland/Omarchy ni ninguna opción del compositor.

## Corrección

`BrowserSupervisor.send()` ahora:

1. Actualiza el valor nativo de `textarea`/`input` (o el texto de un editor `contenteditable`) y emite eventos DOM `input`/`change`, sin enfocar el control.
2. Marca el envío como pendiente antes de activar el botón con `HTMLElement.click()` dentro de la página.
3. Mantiene el bloqueo contra reenvío si la activación del botón no puede confirmarse.

No hay llamadas a `bring_to_front`, `focus`, teclas o ratón del sistema, comandos de foco/workspace ni cambios globales. La ventana, el contexto y la página existentes siguen siendo únicos durante el ciclo; el usuario puede enfocar manualmente la ventana.

Algunas interfaces pueden exigir eventos de entrada confiables generados por teclado/ratón y rechazar un click DOM. El adaptador debe detenerse en esos casos. No se añadieron mecanismos para eludir controles de acceso o de automatización.

## Demo prolongada

Comando visible que debe ejecutarse desde el workspace 5:

```bash
python -m chatbridge --demo-web-long
```

La prueba usa una página loopback temporal, diez mensajes y un desarrollador simulado con cinco fases de progreso por intercambio. Dura aproximadamente un minuto. Cada marca muestra espera/recepción del supervisor, trabajo simulado de Codex y entrega de respuesta. En modo visible, también muestra eventos de Hyprland. Cambia manualmente al workspace 2 y permanece allí mientras continúan varios envíos y recepciones; si lo deseas, cambia de workspace de nuevo por tu cuenta para comprobar más de un cambio.

La ventana queda abierta después del ciclo hasta que se pulsa Enter en el terminal. `python -m chatbridge --demo-web-long --headless` ejecuta la misma secuencia sin ventana y sin el observador del compositor. Ningún comando cambia el workspace o el foco.

## Validación

La prueba automatizada nueva comprueba que la página conserva el elemento DOM activo tras enviar texto multilínea, que el supervisor local recibe exactamente el mensaje una vez y que devuelve la respuesta completa. También comprueba los diez encargos, las cinco fases y que el observador omite títulos y nombres privados de workspace.

El navegador se prueba únicamente con el supervisor local controlado. Las pruebas no inician Codex real ni consumen cuota. No se automatizó un proveedor externo. La suite completa terminó con **93 pruebas correctas en 25,5 s**. La demo extendida headless completó los diez intercambios en **53 s**, con estado `finalizado` y motivo `PROJECT_FINISHED`. El observador se conectó al socket local de Hyprland en modo de solo lectura.

No se enviaron órdenes al compositor ni se editaron archivos de configuración. Entre dos consultas de solo lectura, las ventanas Brave observadas inicialmente dejaron de aparecer en `hyprctl clients`; no se pudo determinar la causa de ese cambio, por lo que no se afirma que la disposición de ventanas permaneciera intacta. Las comprobaciones automatizadas fueron headless y no usaron foco, teclado ni ratón globales.

La observación automatizada headless no valida por sí sola el comportamiento del escritorio; la prueba visible confirmada arriba aporta esa comprobación manual para este equipo y esta versión de Hyprland.

## Referencias

- [Hyprland 0.56 window rules](https://wiki.hypr.land/0.56.0/configuring/basics/window-rules/) describe las reglas `focus_on_activate` y `suppress_event`.
- [Hyprland v0.56.2](https://github.com/hyprwm/Hyprland/releases/tag/v0.56.2) identifica la versión inspeccionada.
