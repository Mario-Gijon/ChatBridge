# Hito 03B — Adaptador de comunicación mediante navegador aislado

## Resultado

Se añadió `chatbridge.browser.BrowserSupervisor`, una implementación del contrato asíncrono `Supervisor` que opera sobre una interfaz DOM configurable. No cambia `SessionRunner`, el parser ni la configuración principal. Una integración futura puede inyectar este adaptador en `SessionRunner` sin modificar el núcleo.

El adaptador exige que `page_url` y `authorized_origin` coincidan. Rechaza URLs con credenciales, parámetros de consulta, fragmentos o esquemas distintos de HTTP(S), exige HTTPS fuera de loopback y bloquea la navegación principal a otro origen. Usa un proceso headless, crea un contexto nuevo y no copia ni conecta perfiles existentes. El contexto se cierra al finalizar.

## Intercambio y controles

- Los selectores CSS definen el campo de entrada, el botón de envío, los mensajes del asistente y el indicador de generación; se pueden añadir selectores visibles de error e intervención humana.
- Al abrir la página espera el campo de entrada y una instantánea estable del historial. Guarda en memoria el cursor/IDs observados para excluir las respuestas anteriores.
- Escribe el mensaje completo, incluidas líneas nuevas, con el campo DOM configurado y activa una sola vez el botón configurado. No usa entrada global, foco de ventana ni portapapeles.
- Busca un mensaje nuevo, espera a que desaparezca el indicador de generación y a que su texto permanezca estable. Solo entonces devuelve fragmentos para que el consumidor reciba la respuesta completa.
- Mantiene el envío pendiente hasta recibir una respuesta completa. Un segundo envío, un timeout o un fallo ambiguo no provocan reintentos automáticos.
- Devuelve literalmente `REQUIRES_HUMAN` cuando el selector correspondiente aparece. Un indicador de error o la desconexión/cierre del navegador se notifica como error; la ausencia de respuesta termina en timeout.
- El contenido no se interpreta, salvo el parser de protocolo ya existente (`BEGIN_CODEX_PROMPT`, `PROJECT_FINISHED`, `REQUIRES_HUMAN`).

La API Playwright usada es `BrowserType.launch` más `Browser.new_context`; la documentación oficial describe el lanzamiento del navegador y el contexto independiente de almacenamiento de cada navegador: [BrowserType.launch](https://playwright.dev/python/docs/api/class-browsertype#browser-type-launch), [Browser.new_context](https://playwright.dev/python/docs/api/class-browser#browser-new-context).

## Aislamiento validado

La comprobación se realizó en Arch Linux bajo Hyprland/Wayland con Playwright 1.65.0 instalado en un entorno temporal fuera del repositorio. Playwright lanzó Brave 157.1.99.55 en modo headless. Chromium del sistema (155.0.8059.84) también está instalado, aunque las pruebas de integración de este hito se ejecutaron con Brave.

La suite de integración solo sirve una página de prueba en `127.0.0.1`; la página simula una respuesta incremental, una respuesta completa, dos turnos, error, intervención humana, espera agotada y redirección entre orígenes. No se abrió ningún sitio externo, no se enviaron consultas reales a modelos y no se usaron cuotas. Las pruebas registran los mensajes sintéticos solo en memoria y no imprimen su contenido.

Antes y después de ejecutar la suite, y también antes, durante y después de un intercambio local, se consultaron el identificador de la ventana activa y el conjunto de ventanas de Hyprland. Una primera medición agregada observó una diferencia del identificador entre muestras, cuya causa no se pudo determinar. En dos repeticiones con muestras por fase, el identificador activo y el conjunto de ventanas permanecieron iguales. El navegador fue headless, por lo que no mostró ni enfocó una ventana. No se hizo una prueba manual de escritura simultánea en otra aplicación; estas sondas técnicas no bastan para garantizar interacción concurrente bajo toda actividad del escritorio.

## Continuidad real de Codex comunicada por el usuario

El usuario informó que `python -m chatbridge --test-codex` terminó correctamente con modelo `gpt-6-luna` y razonamiento `xhigh`: el segundo turno recuperó el valor del primero. Esta prueba previa valida la continuidad real entre dos turnos de Codex. Se registra aquí como resultado comunicado por el usuario; no se repitió durante este hito ni se consumió cuota en las pruebas de navegador.

## Dependencia y uso

`requirements.txt` fija `playwright==1.65.0`. Se puede instalar el Chromium administrado por Playwright con `python -m playwright install chromium`, o proporcionar la ruta de un Brave/Chromium ya instalado mediante `executable_path`. No se modifica la configuración global ni se reutiliza el perfil del navegador del usuario.

El adaptador no se conecta a ningún servicio externo en este hito. Antes de elegir un proveedor y una página concretos, quien lo integre debe contar con autorización expresa del proveedor, determinar selectores compatibles y respetar sus condiciones, controles y límites. No se manejan inicios de sesión, CAPTCHA, cookies, tokens ni credenciales; no se consulta ninguna API adicional de IA ni se cambia de modelo. Una página que necesite intervención humana puede señalarla con el selector configurado.

## Validación ejecutada

Con Playwright y Brave disponibles:

```text
python -m unittest discover -v
Ran 64 tests — OK
hyprland_active_window_probe_available=True
active_window_unchanged=True
hyprland_window_set_unchanged=True
```

La suite se ejecutó en un entorno temporal con Playwright 1.65.0 y Brave disponibles, e incluye el adaptador local y todos los tests previos. `python -m chatbridge --demo` también terminó con tres intercambios y `PROJECT_FINISHED`. No se ejecutó `--test-codex` en esta validación; el resultado real anterior se documenta arriba.

## Pendiente

Quedan pendientes la autorización y prueba contra una interfaz externa específica, su configuración de selectores, el manejo manual de páginas con autenticación y pruebas manuales de interacción simultánea con otras ventanas. No se declara validado el uso con ChatGPT, Brave/Chromium visible ni un proveedor concreto.
