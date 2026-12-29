# Agente de Claude Code siempre activo en el VPS

`binancebot-agent.service` mantiene abierto `claude remote-control` para
diagnosticar el bot desde la app de Claude, sin copiar salidas a mano. Es
opcional: el bot, el Guardian y el auto-deploy funcionan igual sin él.

## Qué puede y qué no

Corre con un usuario propio, `binancebot-agent`:

- **Lee** los logs (`journalctl`), el código desplegado
  (`/opt/binancebot/current`) y `data/history`.
- **No accede** a `runtime.env`, `.env`, `state.json`, `sudo` ni a los
  servicios. No puede escribir fuera de su propia carpeta ni subir cambios.

El instalador se detiene si ese usuario puede leer las claves o usar `sudo`.
Igual, quien entre a la cuenta de Claude puede ver los logs y los históricos:
conviene tener la verificación en dos pasos activada.

## Memoria

El VPS tiene ~1 GB de RAM y Anthropic recomienda 4 GB para Claude Code. Por eso
el servicio:

- no puede pasar de 500 MB de RAM y 512 MB de swap;
- es lo primero que el kernel mata si falta memoria (`OOMScoreAdjust=900`);
- se reinicia solo al minuto de cerrarse. Si sigue fallando (sin red, o con el
  login vencido), reintenta cada vez más espaciado, hasta cada 30 minutos.

Con ese límite puede andar lento o cortarse. Los valores son un punto de
partida, sin medir en el VPS. Para ajustarlos: `sudo systemctl edit binancebot-agent`.

## Durante un deploy

`binancebot-auto-deploy` detiene el agente justo antes de cada intento y lo
vuelve a abrir al terminar, **salga bien o mal**. Si el deploy muere a mitad de
camino, lo abre la corrida siguiente (10 minutos). Si el agente estaba detenido
a mano, o lo deshabilitás durante el deploy, queda detenido. Un problema con el agente nunca frena un deploy.

Lo que el agente esté haciendo en ese momento se corta. Al volver, Remote
Control recupera las conversaciones si pasaron menos de unas 4 horas.

Un deploy lanzado a mano no lo detiene.

## Instalación (una vez)

1. Actualizar el auto-deploy, para que sepa detener el agente, y crear el usuario:

```bash
cd /home/binancebot/BinanceBot && sudo bash ops/install_auto_deploy.sh && sudo bash ops/install_claude_agent.sh
```

2. Entrar como el usuario del agente:

```bash
sudo -iu binancebot-agent
```

3. Instalar Claude Code e iniciar sesión:

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

```bash
~/.local/bin/claude auth login
```

4. Abrirlo una vez para aceptar los permisos de la carpeta. Cuando diga que
   está esperando conexiones, cerrarlo con Ctrl+C y salir con `exit`:

```bash
cd ~/workspace && ~/.local/bin/claude remote-control
```

5. Dejarlo activo:

```bash
cd /home/binancebot/BinanceBot && sudo bash ops/install_claude_agent.sh --enable
```

## Observación

```bash
systemctl status binancebot-agent --no-pager; systemctl show binancebot-agent -p MemoryCurrent -p MemoryPeak -p NRestarts; free -m
```

```bash
journalctl -u binancebot-auto-deploy.service --no-pager | grep AGENT_ | tail
```

Detener hasta nuevo aviso: `sudo systemctl disable --now binancebot-agent`.
Quitar el servicio: `sudo bash ops/install_claude_agent.sh --uninstall`.
