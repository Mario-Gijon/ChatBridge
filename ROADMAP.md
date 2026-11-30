# Roadmap

Los hitos son secuenciales y pequeños. Cada uno se documenta, valida, confirma y publica en `main`; ChatGPT revisa el resultado antes de autorizar el siguiente.

## Hito 00 — Preparación y viabilidad técnica

Preparar el repositorio, detectar el entorno real, verificar las capacidades oficiales de Codex y registrar decisiones, pruebas y límites. **Completado.**

## Hito 01 — Diseño ejecutable y configuración local

Definir el ciclo de intercambio y sus estados, validar la configuración local, y crear un supervisor simulado de consola para probar mensajes progresivos y recuperación sin conectarse a ChatGPT ni ejecutar Codex.

## Hito 02 — Adaptador local de Codex

Implementar una primera ejecución acotada mediante la interfaz oficial elegida, conservar el modelo y el razonamiento configurados, recuperar la respuesta completa y tratar errores, permisos y límites sin reintentos que cambien de modelo.

## Hito 03 — Supervisor autorizado

Evaluar e implementar un adaptador intercambiable solo si existe una interfaz documentada y autorizada por el proveedor que no exponga sesiones del navegador ni requiera facturación adicional.

## Hito 04 — Ciclo y controles

Unir los adaptadores con límites opcionales de intercambios, pausa, reanudación y finalización segura. No iniciar un nuevo hito al alcanzar el límite o solicitar el cierre.

## Hito 05 — Ejecución en segundo plano y escritorio

Ejecutar procesos sin bloquear la terminal ni cambiar foco, teclado, ratón o portapapeles. Probar de forma explícita el aislamiento por workspace cuando el acceso a Hyprland esté disponible.

## Hito 06 — Proyectos y conversaciones autorizados

Permitir seleccionar proyectos nuevos o existentes, conversaciones nuevas o existentes y uno o más repositorios locales previamente autorizados.

## Hito 07 — Recuperación y cierre seguro

Guardar el estado mínimo local para recuperar sesiones y completar el flujo de cierre, con manejo de interrupciones por cuota, permisos o fallos técnicos.

## Hito 08 — Validación integral y entrega

Verificar el flujo completo, documentar límites conocidos, requisitos operativos y pasos de instalación. No declarar estabilidad sin pruebas de extremo a extremo.
