# Instrucciones para agentes de desarrollo

- Trabaja únicamente en el hito que el usuario haya autorizado. Detente al completarlo y espera la revisión antes de empezar el siguiente.
- Revisa `ROADMAP.md`, `docs/HITO-00.md` y el estado de Git antes de cambiar archivos.
- Conserva la configuración de modelo, razonamiento, sandbox y aprobación de Codex salvo instrucción expresa del usuario. No añadas reintentos que cambien de modelo o proveedor.
- Para ChatGPT, usa solo interfaces que el proveedor documente y autorice. No uses endpoints privados, controles remotos del navegador, extracción de cookies, credenciales, perfiles o conversaciones, ni mecanismos para evadir límites o controles.
- Nunca guardes secretos, datos de sesión del navegador, prompts privados ni respuestas de conversaciones en Git. Mantén trazas y estado local fuera del repositorio y sin contenido innecesario.
- No modifiques configuración global de Brave, Hyprland, Codex ni del escritorio. No tomes el foco ni controles teclado, ratón o portapapeles.
- Mantén el proyecto pequeño: Python primero, dependencias justificadas, sin base de datos, Docker, servidor web ni interfaz gráfica mientras no se autorice y necesite un hito.
- Ejecuta las pruebas correspondientes al hito autorizado. Inspecciona el diff y los archivos que se van a publicar para descartar secretos y datos privados.
- Confirma y publica cada hito en la rama `main` del remoto `origin` autorizado. Comprueba que el SHA remoto coincide con el commit local. No avances después de publicar.
