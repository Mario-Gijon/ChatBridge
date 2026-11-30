# ChatBridge

ChatBridge busca automatizar únicamente el intercambio de mensajes entre una conversación de ChatGPT y Codex: enviar el siguiente prompt, recuperar la respuesta de Codex y devolverla al supervisor. No es una plataforma de proyectos ni un sistema multiagente.

## Límites del proyecto

- Mantener las sesiones existentes de ChatGPT y Codex; no leer ni exportar cookies, tokens o perfiles del navegador.
- Usar solo interfaces oficialmente autorizadas. No automatizar la interfaz web de ChatGPT ni llamar endpoints privados.
- No añadir facturación de IA, cambiar de modelo automáticamente ni alterar la configuración global de Codex, Brave o Hyprland.
- Trabajar solo en repositorios locales que el usuario haya autorizado.
- Guardar únicamente el estado mínimo de recuperación en archivos locales; excluir conversaciones, trazas y secretos de Git.
- Sin base de datos, Docker, servidor web o interfaz gráfica salvo que un hito futuro lo justifique expresamente.

## Estado

El Hito 00 preparó la estructura, detectó las herramientas disponibles y documentó una recomendación técnica. La conexión con ChatGPT y la ejecución automatizada de Codex aún no están implementadas.

Consulta [ROADMAP.md](ROADMAP.md), [docs/HITO-00.md](docs/HITO-00.md) y [AGENTS.md](AGENTS.md). El archivo [config.example.toml](config.example.toml) es una plantilla sin credenciales; cópiala a `config.toml` solo cuando un hito implemente y necesite esa configuración local.

## Requisitos y comprobaciones

Python 3.11 o posterior. No se necesitan dependencias externas para el detector o sus pruebas.

```bash
python -m unittest discover -v
python -m chatbridge.environment
```

El detector informa versiones y estados resumidos de autenticación. Nunca imprime tokens ni el contenido de archivos de credenciales.

## Desarrollo

Cada cambio debe pertenecer a un único hito. Ejecuta las pruebas apropiadas antes de cada commit y push a `main`. No avances al hito siguiente hasta que el usuario revise los cambios publicados.
