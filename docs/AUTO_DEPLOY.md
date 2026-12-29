# Deploy automático

`binancebot-auto-deploy` despliega `origin/main` en el VPS sin intervención
manual, y solo cuando el bot no tiene posiciones abiertas.

## Qué hace

Un timer de systemd ejecuta `/usr/local/sbin/binancebot-auto-deploy` (copia
root de `ops/auto_deploy.sh`) cada 10 minutos. En cada corrida:

1. Hace `git fetch` de `origin/main` como usuario `binancebot`.
2. Si la release activa ya es `origin/main`, termina sin hacer nada.
3. Si la carpeta `/home/binancebot/BinanceBot` no está limpia en `main`, se
   bloquea y avisa una vez.
4. Avanza `main` por fast-forward.
5. Si `state.json` tiene alguna posición abierta (o no se puede leer),
   espera: avisa una vez por commit ("Deploy pendiente") y reintenta en la
   próxima corrida. Mientras espera, mantiene `/run/binancebot-deploy-drain`;
   el bot (desde v1.9, `trading/deploy_drain.py`) no abre posiciones nuevas,
   sigue gestionando las abiertas y así queda en cero exposición.
6. Con cero posiciones, ejecuta `ops/deploy_immutable_release.sh`, que
   mantiene sus propios controles: validación aislada, chequeo GET-only fresco
   antes del cutover, verificación de 3 ciclos y rollback automático.

| Resultado del deploy | Acción |
|---|---|
| `IMMUTABLE_RELEASE_DEPLOYED` | Avisa "Deploy completado". Si el envío falla, lo reintenta en las corridas siguientes, hasta 24 h. |
| `BLOCKED_PRE_CUTOVER` | No cambió nada; reintenta con espera creciente (10 min, 20, 40… hasta 6 h). Avisa la primera vez y otra vez al sexto intento. |
| `DEPLOY_FAILED_BEFORE_CUTOVER` | No cambió nada; reintenta con la misma espera, hasta 3 veces, y después lo trata como fallido. |
| Muerto por una señal sin resultado, antes de la pausa de cutover (por ejemplo, por falta de memoria) | Se registra como `DEPLOY_INTERRUPTED_BEFORE_CUTOVER` y se trata igual que la fila anterior. |
| Muerto después de empezar la pausa de cutover | Fallido, con aviso CRITICAL ("Deploy interrumpido"): los servicios pueden haber quedado detenidos. |
| Cualquier otro (rollback, bloqueo estructural, resultado desconocido) | Marca el commit como fallido, avisa CRITICAL y **no lo reintenta**. Un commit nuevo en `main` vuelve a intentarse. |

Antes de cada intento, el automatizador:

- Deja la marca `inflight-<commit>` y la salida del deploy en
  `/var/lib/binancebot-auto-deploy`. Si systemd mata toda la unidad, por
  ejemplo por falta de memoria, la corrida siguiente igual cuenta el intento.
  Mira esa salida para saber si la pausa de cutover ya había empezado.
- Borra lo que haya dejado un intento interrumpido en
  `/opt/binancebot/releases` y `/opt/binancebot/venvs`: los `*.building` y
  un venv ya renombrado cuya release quedó en `.building`. Si no los borrara,
  el deploy terminaría en `BLOCKED_INCOMPLETE_CANDIDATE_EXISTS`.

Solo borra si se cumple todo esto:

- es un directorio real;
- no es la release ni el venv activos;
- no corre ningún `bash deploy_immutable_release.sh`;
- ningún proceso usa esas rutas: no las tiene como directorio actual,
  ejecutable, archivo abierto, memoria mapeada ni argumento.

En cada corrida también borra releases viejas de `/opt/binancebot/releases`
junto con su venv (mismo nombre de commit en `/opt/binancebot/venvs`). Conserva
la release activa y las `AUTO_DEPLOY_KEEP_RELEASES` (2) más recientes, para
poder volver atrás; una release marcada como fallida o revertida no cuenta
entre esas y se borra primero. Nunca borra un `*.building`, el venv activo, un
venv sin release ni nada que use un proceso. Antes de este cambio no se borraba
nada, y el 2026-12-03 el disco se llenó (`Errno 28`, F-31).

También borra lo que `deploy_immutable_release.sh` deja en `/var/tmp` después
de cada intento: todos los `binancebot-candidate-validation-*` (~516 MB cada
uno) y los `binancebot-immutable-deploy-*`, salvo los
`AUTO_DEPLOY_KEEP_DEPLOY_TMP` (3) más recientes. No toca nada mientras corre un
deploy o algún proceso usa esas carpetas.

Si quedan menos de `AUTO_DEPLOY_MIN_FREE_MB` (1024 MB) libres en el disco de
las releases, avisa una vez por día como CRITICAL ("Poco disco en el VPS"),
haya o no una versión pendiente. Con poco disco no despliega y tampoco pausa
entradas mientras espera que se cierren las posiciones.

Si todos los archivos que cambian entre la release activa y `origin/main` son
Markdown dentro de `docs/` o en la raíz, no despliega ni pausa entradas:
registra `SKIP_DOCS_ONLY` y no toca la carpeta de trabajo. Los archivos movidos
cuentan por su ruta vieja y por la nueva, y cualquier otro archivo (incluido un
`.md` dentro de `trading/`) despliega como siempre. El siguiente commit con
código despliega todo junto.

Los avisos finales ("Deploy completado" y "Deploy fallido") quedan pendientes en
`/var/lib/binancebot-auto-deploy/announce-*` hasta que se envían. Cada corrida
los reintenta, aunque no haya nada que desplegar, y los descarta pasadas
`AUTO_DEPLOY_ANNOUNCE_MAX_AGE_SECONDS` (24 h). Cada aviso se envía una sola vez
por intento: si se vuelve a desplegar el mismo commit, se avisa de nuevo.

Si un deploy está corriendo, espera a la próxima corrida. Si algo no cuadra,
no borra nada, no despliega y avisa. Un deploy manual iniciado en el mismo
instante no toma el lock del automatizador: no lances deploys manuales con el
timer activo.

La validación del candidato usa unos 150 MB en la suite de tests. La
auditoría de datos lee el histórico línea por línea y no lo carga entero en
memoria: antes de 2026-12-03 llegaba a ~725 MB y el OOM killer la cortaba.
El VPS tiene ~1 GB: evitá dejar procesos pesados corriendo mientras se
despliega. Si está instalado el agente de Claude Code como servicio, el
automatizador lo detiene antes de cada intento y lo abre al terminar, con
cualquier resultado (ver `docs/CLAUDE_AGENT.md`). Una sesión abierta a mano no
se detiene.

Los avisos usan el módulo de alertas del bot. Si las alertas de rutina están
desactivadas o filtradas por nivel, se envían igual, directo al chat
configurado. Un aviso que no se pudo enviar se reintenta en la corrida
siguiente.

El servicio corre con `HOME=/root`, sin límite de tiempo (el deploy tiene sus
propias esperas acotadas y su rollback; cortarlo a mitad sería peor) y
habilita `safe.directory` solo para la carpeta del repositorio, para que git
acepte trabajar como root sobre una carpeta de `binancebot`.

El aviso de vaciado se borra al desplegar, cuando el deploy falla o queda
bloqueado, y a partir del sexto intento bloqueado. Además, una misma versión
nunca mantiene las entradas pausadas más de 24 horas: si el bot no logra
quedar en cero en ese plazo, el automatizador reanuda las entradas y avisa
como CRITICAL ("Deploy bloqueado"). El bot ignora un aviso que
no se renovó en la última hora, así que un automatizador detenido nunca frena
el trading.

No envía órdenes, no modifica el estado del bot y no tiene modo forzado.

## Política: deploy solo con exposición cero

Desde 2026-12-03 esta es la única vía de deploy (audit F-12). El chequeo de
compatibilidad con posiciones abiertas de `ops/deploy_spot_safety.py`
(`check_spot_runtime_compatibility`) quedó atado a la transición v1.5→v1.7 y a
hashes fijos; no se mantiene para versiones nuevas. Por eso:

- El automatizador solo despliega con cero posiciones y vacía el bot antes
  (aviso de drenaje, ver arriba).
- No se despliega a mano con posiciones abiertas. Si una urgencia lo exige,
  el operador cierra o espera el cierre de las posiciones primero.
- Una nueva `bot_version` no necesita actualizar hashes ni listas de
  compatibilidad en `deploy_spot_safety.py`.

## Instalación (una vez, con sudo)

```bash
cd /home/binancebot/BinanceBot && sudo bash ops/install_auto_deploy.sh
```

Volver a ejecutar el instalador actualiza la copia root después de cambios en
`ops/auto_deploy.sh`; el timer nunca ejecuta como root el archivo editable del
repositorio. Para desinstalar: `sudo bash ops/install_auto_deploy.sh --uninstall`.

## Observación

```bash
systemctl list-timers binancebot-auto-deploy.timer
journalctl -u binancebot-auto-deploy.service -n 50
ls /var/lib/binancebot-auto-deploy/
```

Para reintentar un commit marcado como fallido, después de corregir la causa,
borrar `/var/lib/binancebot-auto-deploy/failed-<commit>` o mergear un commit
nuevo.

## Modelo de confianza

El script de deploy ya ejecutaba como root código de la release candidata
(chequeo de seguridad previo al cutover). Por eso, quien puede mergear a `main`
controla el VPS en el próximo deploy, sea manual o automático. `main` debe
estar protegida en GitHub y solo recibir cambios por PR con tests y revisión
(ver `AGENTS.md`, sección "Autonomía delegada").

## Verificación offline

```bash
bash ops/test_auto_deploy.sh
```
