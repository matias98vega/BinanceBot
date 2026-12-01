# Instrucciones de BinanceBot

## Principios

- Realizá cambios incrementales, conservadores, reversibles y observables.
- Preservá los cambios ajenos presentes en el working tree y no incluyas archivos fuera del alcance.
- No amplíes el alcance sin una solicitud explícita.
- Ante bugs o estados inconsistentes, investigá y reuní evidencia antes de modificar.
- No declares una tarea terminada sin evidencia reciente de las verificaciones aplicables.

## Seguridad de producción

Sin autorización explícita, no:

- ejecutes órdenes, transferencias, rebalances, depósitos ni retiros reales;
- modifiques credenciales o secretos;
- imprimas secretos, firmas ni payloads autenticados;
- modifiques systemd o sudoers;
- reinicies servicios, timers, Guardian ni Dashboard;
- uses `sudo`.

## Autonomía delegada

Desde 2026-12-01 el operador delegó en el agente el ciclo completo de corrección y despliegue de código. Esta sección es la autorización explícita que exigen las reglas anteriores, y solo para lo que enumera.

El agente puede, sin consulta previa:

- decidir y corregir los ítems de `docs/AUDIT_FINDINGS.md`, incluidos Guardian, SL/TP y ejecución de órdenes, cuando la corrección hace el comportamiento más conservador o seguro;
- abrir una nueva `bot_version` cuando `docs/VERSIONING_POLICY.md` lo exija;
- commitear, pushear ramas, abrir PRs y mergearlos a `main` después de:
  - tests offline completos sin fallos nuevos;
  - una revisión independiente (otro agente o `/code-review`) con sus hallazgos corregidos o registrados;
  - registrar el cambio en `docs/AUDIT_FINDINGS.md` o `docs/CHANGELOG.md`;
- dejar que `binancebot-auto-deploy` (ver `docs/AUTO_DEPLOY.md`) despliegue `main`.

Siguen requiriendo la aprobación del operador:

- órdenes, transferencias, retiros o rebalances manuales;
- crear, leer, imprimir o modificar credenciales y `.env`;
- borrar, reescribir o backfillear datos históricos;
- cambiar estrategia, scoring, sizing, exposición, leverage o parámetros de riesgo (ítems `S-*`): el agente presenta evidencia y el operador responde sí o no;
- cualquier uso de `sudo` o cambio de systemd/sudoers.

## Telegram

La única excepción técnica autorizada para `sudo` es:

```text
sudo -n /usr/local/sbin/binancebot-restart-telegram
```

Ejecutala solamente ante una solicitud explícita de reinicio o despliegue de Telegram. Después, comprobá `ActiveState`, `SubState` y `Result`; revisá `journalctl -u binancebot-telegram.service`; y confirmá que el servicio quede `active/running`.

## Git

- Hacé commit únicamente cuando la tarea lo solicite o el workflow acordado lo requiera (incluida la autonomía delegada).
- Hacé push únicamente ante una solicitud explícita o dentro de la autonomía delegada.
- Antes de commit o push, completá las verificaciones aplicables.
- Antes de push, comprobá rama, destino y working tree.
- No incluyas archivos ajenos al alcance.

## Datos

- No borres, reescribas ni backfillees históricos sin una tarea específica y un procedimiento de seguridad.
- No uses archivos productivos como fixtures mutables.
- Evitá que pruebas o scripts alteren estado, históricos o datos runtime reales.

## Documentación de referencia

Consultá sin duplicar su contenido:

- `README.md`
- `ARCHITECTURE.md`
- `docs/MODULES.md`
- `docs/DESIGN_NOTES.md`
- `docs/ROADMAP.md`
- `docs/BACKLOG.md`
- `docs/VERSIONING_POLICY.md`
- `docs/CHANGELOG.md`
- `docs/OPERATIONS_RUNBOOK.md`
- `docs/OPERATIONS_STATUS.md`

No copies en este archivo arquitectura, roadmap, historial de incidentes ni conteos fijos de tests.
