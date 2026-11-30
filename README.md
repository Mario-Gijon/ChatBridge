# ChatBridge

ChatBridge automatiza únicamente el intercambio de mensajes entre una conversación de ChatGPT y Codex: envía un prompt, devuelve la respuesta completa y espera el siguiente mensaje. No interpreta su contenido ni gestiona proyectos.

## Límites

- Este hito ejecuta únicamente simulaciones locales. No llama a Codex ni a ChatGPT.
- No usa red, APIs de IA, cookies, sesiones del navegador ni credenciales.
- No cambia ajustes globales de Codex, Brave o Hyprland.
- El workspace preferido y el modelo declarado del supervisor son valores informativos; no se aplican.
- No hay base de datos, servidor, interfaz gráfica ni dependencias externas.

## Requisitos

Python 3.11 o posterior.

## Ejecutar la demostración

```bash
python -m chatbridge --demo
```

El comando carga `config.toml` si existe en el directorio actual; en caso contrario usa `config.example.toml`. Para indicar otra configuración:

```bash
python -m chatbridge --demo --config /ruta/a/config.toml
```

Copia `config.example.toml` a `config.toml` para personalizarla. El archivo local está excluido de Git. Las rutas relativas de la configuración se resuelven desde el propio TOML. Una lista de repositorios debe contener al menos un directorio existente que el usuario haya autorizado.

El demo recibe tres prompts progresivamente, espera cada respuesta simulada completa, la envía una vez al supervisor y finaliza con `PROJECT_FINISHED`. No ejecuta el desarrollador real.

## Protocolo

Un prompt completo usa un sobre:

```text
BEGIN_CODEX_PROMPT
Contenido completo del prompt
END_CODEX_PROMPT
```

Los mensajes independientes `PROJECT_FINISHED` y `REQUIRES_HUMAN` finalizan o pausan el ciclo. Se reconocen solo si constituyen el mensaje completo del supervisor. El texto dentro del sobre se transmite intacto.

## Pruebas

```bash
python -m unittest discover -v
```

Consulta [ROADMAP.md](ROADMAP.md), [docs/HITO-00.md](docs/HITO-00.md) y [docs/HITO-01.md](docs/HITO-01.md). El siguiente hito propuesto es el adaptador local de Codex mediante subprocess, sin una consulta real durante sus pruebas.
