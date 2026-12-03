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
| `IMMUTABLE_RELEASE_DEPLOYED` | Avisa "Deploy completado". |
| `BLOCKED_PRE_CUTOVER` | No cambió nada; reintenta con espera creciente (10 min, 20, 40… hasta 6 h). Avisa la primera vez y otra vez al sexto intento. |
| `DEPLOY_FAILED_BEFORE_CUTOVER` | No cambió nada; reintenta con la misma espera, hasta 3 veces, y después lo trata como fallido. |
| Cualquier otro (rollback, bloqueo estructural, resultado desconocido) | Marca el commit como fallido, avisa CRITICAL y **no lo reintenta**. Un commit nuevo en `main` vuelve a intentarse. |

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
