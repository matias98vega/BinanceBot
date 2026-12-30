# Registro de hallazgos de auditoría

Este documento registra los problemas encontrados en la auditoría de código del
2026-12-01 (base: `main` @ `143bb1c`) y su corrección paso a paso. Cada corrección
deja constancia de **qué** se arregló, **por qué**, **cómo** y **qué evita que
vuelva a suceder**.

No autoriza cambios por sí mismo: cada ítem que toque estrategia, SL/TP, Guardian,
`BinanceClient`, payloads, órdenes, rebalance, scheduling o versionado requiere
autorización explícita según `AGENTS.md` y `trading/AGENTS.md`.

## Cómo usar este registro

1. Elegir un ítem `ABIERTO` (por severidad).
2. Abrir una rama/PR por ítem (o grupo inseparable de ítems).
3. Incluir un test de regresión offline que falle sin la corrección.
4. Al mergear, pasar el ítem a `RESUELTO` y completar su sección **Resolución**.
5. No borrar ítems resueltos: el historial es la constancia.

Estados: `ABIERTO` · `EN CURSO` · `RESUELTO` · `DESCARTADO` (con motivo).

Severidad:

- **Crítica**: puede dejar exposición real sin protección o duplicada.
- **Alta**: puede perder el seguimiento de una posición o contabilizar mal.
- **Media**: degrada una protección o la confiabilidad de las pruebas.
- **Baja**: deuda, documentación o mantenibilidad.
- **Estrategia**: comportamiento de señales. Solo se informa; cambiarlo es una
  decisión conductual con nueva `bot_version`.

## Resumen

| ID | Severidad | Estado | Tema |
|---|---|---|---|
| F-01 | Crítica | RESUELTO (desplegado 2026-12-03, `2077d25`) | Guardian SHORT crashea al imprimir la alerta de SL |
| F-02 | Crítica | RESUELTO (desplegado 2026-12-03, `2077d25`) | Guardian SHORT da por cerrada una posición cuyo cierre falló |
| F-03 | Crítica | RESUELTO (desplegado 2026-12-03, `2077d25`) | Órdenes MARKET de entrada pueden duplicarse ante timeout |
| F-04 | Alta | RESUELTO (desplegado 2026-12-03, `2077d25`) | En pausa, el ciclo no gestiona posiciones abiertas |
| F-05 | Alta | RESUELTO (desplegado 2026-12-03, `2077d25`) | Una posición recién abierta puede no guardarse en `state.json` |
| F-06 | Alta | RESUELTO (desplegado 2026-12-03, `2077d25`) | `save_state` no es atómico |
| F-07 | Alta | RESUELTO (desplegado 2026-12-03, `2077d25`) | Guardian LONG borra la posición si falla la lectura de balance/filtros |
| F-08 | Alta | RESUELTO (desplegado 2026-12-03, `2077d25`) | Fallo de contexto BTC opera como `neutral` (fail-open) |
| F-09 | Media | RESUELTO (desplegado 2026-12-03, `2077d25`) | Carrera en el lock: un lock vacío se considera stale y se borra |
| F-10 | Media | RESUELTO (aprobado por el operador; desplegado 2026-12-03, `e89374c`) | Auto-blacklist "3 SL en 5 días" no persiste |
| F-11 | Media | RESUELTO (desplegado 2026-12-03, `2077d25`) | Tests que llaman a Binance real |
| F-12 | Media | RESUELTO (por procedimiento: deploy solo con exposición cero) | Gate de deploy acoplado a la transición v1.5→v1.7 y a hashes fijos |
| F-13 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | Tests dependientes del orden de importación y con `sleep` reales |
| F-14 | Baja | RESUELTO (aprobado por el operador; desplegado 2026-12-03, `e89374c`) | Guardian: contadores de riesgo inconsistentes con el ciclo |
| F-15 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | Guardian: PnL de cleanup por SL nativo estimado con precio actual |
| F-16 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | Deriva documental de versiones |
| F-17 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | Comentarios con encoding deteriorado (mojibake) |
| F-18 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | `blacklist_dynamic.json` versionado y con escritura no atómica |
| F-19 | Crítica | RESUELTO (desplegado 2026-12-03, `2077d25`) | `manage_short` da por cerrado un SHORT cuyo cierre MARKET falló |
| F-20 | Media | RESUELTO (desplegado 2026-12-03, `2077d25`) | Un error transitorio borra `sl_order_id` del estado |
| F-21 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | Guardian repite alertas mientras un cierre sigue fallando |
| F-22 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | Reintento de cierre SHORT no confirmado sin releer el tamaño real |
| F-23 | Media | RESUELTO (desplegado 2026-12-03, `e89374c`) | Creación de OCO de protección sin id idempotente |
| F-24 | Crítica | RESUELTO (desplegado 2026-12-03, `2077d25`) | Parcial LONG con comisión en el activo base queda trabado y sin protección |
| F-25 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | El vaciado previo al deploy no se ve en Telegram ni en BotState |
| F-26 | Alta | RESUELTO (desplegado en `61a9880`) | Trailing LONG: si falla la nueva OCO, la posición queda sin SL de exchange ni de software |
| F-27 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | Tests que llegan a `residuals` escriben `data/history/residuals_status.json` |
| F-28 | Baja | RESUELTO (desplegado 2026-12-03, `e89374c`) | Cierre SHORT con tamaño releído no contabiliza la parte cerrada antes |
| F-29 | Media | RESUELTO (desplegado 2026-12-03, `e89374c`) | OCO de protección con resultado desconocido fuera de la entrada LONG |
| F-30 | Media | RESUELTO (desplegado 2026-12-03, `e89374c`) | Los llamadores de la OCO protectora ignoran un resultado desconocido |
| F-31 | Alta | RESUELTO (instalado y desplegado 2026-12-03, `e89374c`) | El deploy nunca borra releases viejas y llena el disco |
| F-32 | Alta | RESUELTO (desplegado 2026-12-03, `e89374c`) | Un ENOSPC deja líneas JSONL cortadas y el audit bloquea los deploys |
| F-33 | Alta | RESUELTO para cierres nuevos; ajuste histórico aprobado (script en v1.17, lo aplica el operador) | El registro de capital nunca recibe el PnL realizado, las comisiones ni el funding |
| F-34 | Alta | RESUELTO para cierres nuevos (desplegado 2026-12-03 con v1.17, `9ac0b04`); comisión real del exchange pendiente | El PnL registrado por trade es bruto y, en LONG Spot, no coincide con las ejecuciones reales |
| F-35 | Media | RESUELTO (limpieza de polvo en v1.17; monedas visibles en Telegram, mergeado) | El capital de Telegram ignora las monedas que quedan en Spot |
| F-36 | Baja | RESUELTO (mergeado) | El aviso de cierre preventivo por BTC se repite y llega aunque no haya posiciones que cerrar |
| F-37 | Media | RESUELTO (mergeado) | Contabilidad: la observación queda incompleta con cualquier SHORT abierto y la conciliación de comisiones marca como dudosos trades válidos |
| F-38 | Alta | RESUELTO (v1.18-native-algo-stops, mergeado) | Ningún SHORT tenía stop loss nativo: Binance rechaza STOP_MARKET en `/fapi/v1/order` desde 2025-12-09 |
| F-39 | Baja | RESUELTO | Los stops ejecutados por Binance se registraban como `GUARDIAN_SL` y las estadísticas los contaban en "Otros" |
| F-40 | Media | RESUELTO para cierres nuevos (`v1.19-short-only-capital`) | El resto de un SHORT cerrado junto con su parcial no se registraba como cierre |
| S-01 | Estrategia | RESUELTO (aprobado; desplegado 2026-12-03, `e89374c`) | Filtro de volumen usa la vela de 1h en curso |
| S-02 | Estrategia | DESCARTADO (recomendación del agente; el operador aprobó solo S-01) | Filtro "ATR expansión vs 7 días" casi nunca se activa |
| S-03 | Estrategia | DESCARTADO (recomendación del agente; el operador aprobó solo S-01) | Bonus horario inalcanzable |
| S-04 | Estrategia | RESUELTO (aprobado por el operador; desplegado 2026-12-03, `e89374c`) | `MAX_OPEN_POSITIONS = 3` no se aplica |
| S-05 | Estrategia | RESUELTO (aprobado por el operador; desplegado) | Los LONG Spot pierden en neto: pausa de entradas LONG |
| S-06 | Estrategia | RESUELTO (aprobado por el operador; `v1.19-short-only-capital`) | Con LONG pausados el rebalance seguía llevando capital a Spot y los SHORT en neutral abrían con medio capital |

---

## F-01 — Guardian SHORT crashea al imprimir la alerta de SL

- **Severidad:** Crítica · **Estado:** RESUELTO (mergeado en [PR #1](https://github.com/matias98vega/BinanceBot/pull/1); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/sl_guardian.py:134` (en `143bb1c`)

**Problema.** El mensaje de alerta tenía el emoji 🛡️ escrito como par surrogate
UTF-16 (`'🛡'`) dentro de un f-string. Python no los combina y quedan
dos code points inválidos. Con `PYTHONIOENCODING=utf-8` (como en systemd),
`print(msg)` lanza `UnicodeEncodeError`, el `except` general lo registra como
`guardian_error` y **nunca se intenta el cierre**. Verificado en Python 3.11,
3.12 y 3.13.

**Impacto.** El fallback por software del SL de SHORT estaba inoperante. Solo
protegía el STOP_MARKET nativo, y `manage_short` solo cierra por software cuando
no hay `sl_order_id`.

### Resolución

- **Qué:** se reemplazó el par surrogate por `\U0001f6e1` (escape de un solo
  code point).
- **Por qué:** el texto debe ser codificable en UTF-8 para que `print` y
  `send_alert` no aborten el flujo de cierre.
- **Cómo:** cambio de una línea en `sl_guardian.py`.
- **Prevención:** `trading/test_guardian_short_close.py` incluye un test que
  recorre todos los literales de `trading/*.py` y `trading/orchestration/*.py`
  y falla si alguno contiene surrogates sueltos (luego ampliado a todo el
  repositorio). Otro test ejecuta el Guardian
  con un stdout UTF-8 estricto.
- **Lección:** algunas herramientas de edición asistida escriben emojis como
  escapes `\uXXXX\uXXXX`, y esto se repitió durante la corrección misma (el test
  lo detectó). Usar el carácter literal o un escape `\UXXXXXXXX`, nunca pares
  `\ud8xx\udcxx`.

## F-02 — Guardian SHORT da por cerrada una posición cuyo cierre falló

- **Severidad:** Crítica · **Estado:** RESUELTO (mergeado en [PR #1](https://github.com/matias98vega/BinanceBot/pull/1); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/sl_guardian.py`, `_close_fut_market` y su llamador.

**Problema.** Si el POST del MARKET BUY `reduceOnly` fallaba (timeout, error
Binance), `_close_fut_market` alertaba pero devolvía un PnL estimado como si
hubiera cerrado. El llamador registraba `guardian_close`, **cancelaba el TP y el
SL nativo**, borraba la posición de `state.json` y contabilizaba el PnL.

**Impacto.** Quedaba un SHORT abierto en el exchange, sin protección y fuera del
estado local. Este bug estaba oculto detrás de F-01: arreglar solo F-01 lo
habría activado.

**Reproducción.** Con un cliente falso donde el POST falla: se eliminó la
posición, se cancelaron las órdenes 111 y 222 y se contabilizaron -9.99 USDT.

### Resolución

- **Qué:** `_close_fut_market` devuelve `(status, pnl)`. El status es `'closed'`
  solo si la consulta de la orden confirma `FILLED` por la cantidad completa, y
  en ese caso el PnL usa el precio y la cantidad ejecutados. Devuelve `'failed'`
  si el POST falla o la orden termina sin ejecutarse (`EXPIRED`, `CANCELED`,
  `REJECTED`), y `'unconfirmed'` si no se pudo confirmar (consulta fallida,
  `NEW` o ejecución parcial).
- **Revisión independiente:** la primera versión aceptaba como cerrada
  cualquier orden aceptada por Binance. La revisión lo detectó, porque una
  orden aceptada puede expirar o ejecutarse a medias, y se endureció la
  confirmación antes del merge.
- **Por qué:** un cierre no confirmado nunca debe borrar estado ni protecciones.
  Este es el mismo contrato que ya usa la rama LONG (`_close_spot_market`).
- **Cómo:** ante `failed`, el Guardian conserva la posición y sus órdenes TP/SL,
  registra `guardian_close_failed` (CRITICAL), alerta y reintenta en la próxima
  ejecución. Un POST ambiguo que sí se ejecutó se detecta en la siguiente
  corrida vía `positionRisk` (rama "SL nativo ya cerró"), y `reduceOnly` impide
  abrir un LONG por un reintento.
- **Prevención:** tests offline de cierre confirmado, POST fallido, orden
  expirada, ejecución parcial, consulta fallida y contrato del helper.
- **Versionado:** "Guardian close policy" es un cambio conductual según
  `VERSIONING_POLICY.md`, así que se abrió `v1.8-guardian-short-close-fix`
  (capability `guardian-short-close-confirmation-v1`). Los trades abiertos
  antes conservan su versión de apertura; no hay backfill. La v1.7 registra
  F-01/F-02 como `known_bugs`.
- **Despliegue:** `sl_guardian.py` está en `SPOT_CRITICAL_FILES` de
  `ops/deploy_spot_safety.py`. Con LONGs abiertos el preflight lo detecta como
  cambio crítico y bloquea el cutover (falla cerrado). Desplegar sin LONGs
  abiertos; ver F-12.

---

## F-03 — Órdenes MARKET de entrada pueden duplicarse ante timeout

- **Severidad:** Crítica · **Estado:** RESUELTO (mergeado en [PR #6](https://github.com/matias98vega/BinanceBot/pull/6); desplegado 2026-12-03 en `2077d25`)
- **Archivos:** `trading/utils.py:200` (`_urlopen`), `trading/longs.py:190`,
  `trading/shorts.py:216`.

**Problema.** `_urlopen` reintenta cualquier request, incluidos los POST de
órdenes, ante timeout, `URLError` y 5xx (hasta 3 veces). Encima, `open_long` y
`open_short` reintentan hasta 4 veces más (SHORT ante casi cualquier excepción).
No se usa `newClientOrderId` ni se consulta si la orden anterior se ejecutó.

**Impacto.** Si Binance ejecutó la orden pero la respuesta se perdió, se abre una
segunda posición y el estado solo registra la última.

### Resolución

- **Capa HTTP:** `_urlopen` ya no reenvía, ante un timeout, un reset o un 5xx,
  los POST que pueden abrir exposición o mover fondos: compras Spot, órdenes
  Futures que no son `reduceOnly`, transferencias entre wallets (rebalance) y
  conversión de dust. Los rate limits (429/418) se siguen reintentando, porque
  Binance los rechaza antes de procesarlos. Las ventas Spot de salida, la
  creación de OCO, las órdenes de protección `reduceOnly` y los GET mantienen
  el reintento: un duplicado no puede abrir exposición y perder una salida o un
  SL sería peor.
- **Entradas (`open_long` y `open_short`):** cada intento lleva su propio
  `newClientOrderId` (`trading/order_idempotency.py`). Ante un error ambiguo,
  la orden se consulta por ese id antes de reenviar:
  - si se ejecutó, se usa ese resultado y no se envía otra orden;
  - si Binance confirma dos veces que no existe, se reintenta con un id nuevo;
  - si no se puede determinar, no se reintenta: alerta `URGENTE` y evento
    `order_outcome_unknown`. La auditoría de huérfanos (Spot) o la
    reconciliación Futures toman la posición si llegó a abrirse.
- **Otros cambios:** los SHORT dejan de reintentar errores 4xx determinísticos
  (igual que los LONG desde v1.4). Si el leverage no se puede confirmar, no se
  abre el SHORT (antes se ignoraba el error y se abría con el leverage que
  tuviera la cuenta).
- **Revisión independiente:** encontró que la primera versión quitaba el
  reintento también a las ventas de salida y de SL de los LONG (regresión), que
  un id podía reportarse inexistente por demora de Binance y reenviarse igual,
  que respuestas truncadas no se trataban como ambiguas y que una orden a medio
  llenar contaba como ejecutada. Ahora: solo las compras Spot pierden el
  reintento HTTP; antes de cada reenvío se vuelven a consultar los ids
  anteriores; todo error que no sea un rechazo 4xx es ambiguo; y solo un estado
  final cuenta como ejecutado.
- **Prevención:** `trading/test_order_idempotency.py` cubre orden ejecutada con
  respuesta perdida (Spot y Futures), resultado indeterminado, orden nunca
  colocada, clasificación de errores y reenvío en la capa HTTP. 9 casos
  fallaban con el código anterior, incluida la duplicación de la posición. El
  `FakeBinanceClient` ahora responde -2013 ante un id desconocido, como
  Binance.
- **Versionado:** `v1.9-idempotent-entry-orders` (capability
  `idempotent-entry-orders-v1`). La v1.8 registra F-03 como `known_bug`.

## F-04 — En pausa, el ciclo no gestiona posiciones abiertas

- **Severidad:** Alta · **Estado:** RESUELTO (mergeado en [PR #9](https://github.com/matias98vega/BinanceBot/pull/9); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/orchestration/cycle_runner.py:221` y siguientes.

**Problema.** Con `status == 'paused'` (límite diario) o con `pause_until`
vigente (circuit breaker de 24h), `run()` retorna antes de gestionar posiciones.
No hay trailing, ni salida por estancamiento, ni cierre preventivo BTC, ni
registro de cierres TP/SL, ni reconciliación Futures.

### Resolución

- **Qué:** con posiciones abiertas, una pausa (límite diario o circuit breaker)
  ya no corta el ciclo antes de gestionarlas. Corren salidas, trailing,
  parciales y cierres preventivos; no se abren entradas ni se hace rebalance.
  Sin posiciones, la pausa retorna temprano como antes (no altera el preflight
  de deploy en pausa).
- **Cuidado aplicado:** el disparo del circuit breaker y la expiración por
  tiempo de la pausa siguen evaluándose solo cuando no hay una pausa activa,
  como antes. Si no, la pausa se re-dispararía cada ciclo o una pausa por
  pérdida diaria podría levantarse sola.
- **Ajuste por revisión:** los cierres que ahora ocurren durante la pausa
  pasaban por `position_lifecycle.handle_close`, que hacía rebalance al final.
  `rebalance_skip_reason` lo omite si el bot está pausado, si hay circuit
  breaker vigente o si falta el contexto BTC (también cubre F-08).
- **Prevención:** `trading/test_cycle_risk_paths.py` (4 casos fallaban con el
  código anterior; 4 verifican los casos borde; 5 cubren el rebalance
  post-cierre).

## F-05 — Una posición recién abierta puede no guardarse

- **Severidad:** Alta · **Estado:** RESUELTO (mergeado en [PR #9](https://github.com/matias98vega/BinanceBot/pull/9); desplegado 2026-12-03 en `2077d25`)
- **Archivos:** `trading/orchestration/cycle_runner.py` (apertura → `save_state`
  final en la línea 800), `trading/orchestration/audit_pipeline.py:178`.

**Problema.** Tras abrir una posición, `save_state` solo corre al final del
ciclo. Llamadas posteriores fuera de `try` (por ejemplo `get_futures_summary`
en la línea 605, `get_usdt_spot`) pueden lanzar una excepción y la posición
nunca se persiste. Para LONG con OCO, la auditoría de huérfanos saltea activos
con `locked > 0`, así que no se recupera.

### Resolución

- **Qué:** `CycleRunner` guarda el estado inmediatamente después de cada
  apertura (LONG y SHORT), antes de cualquier otra llamada que pueda fallar.
- **Prevención:** `trading/test_state_persistence.py` simula un fallo posterior
  a la apertura y verifica que la posición quede guardada (fallaba con el
  código anterior).
- **Pendiente menor:** la auditoría de huérfanos sigue salteando activos con
  saldo bloqueado (OCO); con el guardado inmediato ese caso deja de ocurrir
  por esta vía.

## F-06 — `save_state` no es atómico

- **Severidad:** Alta · **Estado:** RESUELTO (mergeado en [PR #9](https://github.com/matias98vega/BinanceBot/pull/9); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/utils.py:451`.

**Problema.** Abre `state.json` con `'w'` (lo trunca) y escribe encima. Un kill
(`TimeoutStartSec=120` de systemd) a mitad de la escritura deja el archivo
corrupto o vacío. `bot_state.json` ya usa `atomic_persistence.atomic_write_text`.

### Resolución

- **Qué:** `utils.save_state` usa `atomic_persistence.atomic_write_text`
  (temporal, fsync y `os.replace`, resolviendo el symlink compartido entre
  releases).
- **Prevención:** `trading/test_state_persistence.py` verifica que un fallo de
  escritura deja intacto el estado anterior (fallaba con el código anterior) y
  que se reemplaza el destino real de un symlink.
- **Ajuste por revisión:** se conservan los permisos existentes de
  `state.json`; solo un archivo nuevo nace con `0600`.

## F-07 — Guardian LONG borra la posición si falla la lectura de balance o filtros

- **Severidad:** Alta · **Estado:** RESUELTO (mergeado en [PR #9](https://github.com/matias98vega/BinanceBot/pull/9); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/sl_guardian.py`, `_sellable_spot_qty`.

**Problema.** Ante cualquier excepción devuelve `(0.0, 0.0)`.
`_close_spot_market` interpreta `free_balance <= 0` como `already_closed`, y el
Guardian elimina la posición y la contabiliza. Un error de red transitorio hace
"desaparecer" un LONG abierto.

### Resolución

- **Qué:** un error al leer balance o filtros devuelve "desconocido"
  (`balance_unknown`, CRITICAL) y la posición se conserva; solo un saldo cero
  real cuenta como `already_closed`. Además, una venta aceptada que no ejecutó
  nada ya no cuenta como cierre, y el cierre registra la cantidad realmente
  ejecutada.
- **Ajuste por revisión:** si el cierre falla o el saldo es desconocido, el
  Guardian envía una alerta CRITICAL por Telegram ("no se pudo cerrar LONG …,
  la posición sigue abierta"). Se repite cada minuto mientras persista; ver
  F-21.
- **Prevención:** `trading/test_guardian_long_close.py` (5 de 6 casos fallaban
  con el código anterior).

## F-08 — Fallo de contexto BTC opera como `neutral`

- **Severidad:** Alta · **Estado:** RESUELTO (mergeado en [PR #9](https://github.com/matias98vega/BinanceBot/pull/9); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/market.py:307` (`get_btc_context`).

**Problema.** Ante error devuelve `trend='neutral'`, `change_4h=0` y un campo
`error` que nadie consulta. Eso habilita ambos lados, desactiva los cierres
preventivos por momentum y empuja el rebalance hacia 50/50 con datos falsos.

### Resolución

- **Qué:** si `get_btc_context` falla, el ciclo registra
  `btc_context_unavailable` y no abre entradas ni hace rebalance. Las
  posiciones abiertas se siguen gestionando.
- **Prevención:** `trading/test_cycle_risk_paths.py`.

## F-09 — Carrera en el lock

- **Severidad:** Media · **Estado:** RESUELTO (mergeado en [PR #10](https://github.com/matias98vega/BinanceBot/pull/10); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/utils.py:1114` (`_lock_is_stale`, `_remove_stale_lock`).

**Problema.** Si el archivo de lock está vacío (entre su creación y la escritura
del pid), se considera stale y se borra. El proceso que tenía el `flock` queda
con un inode desvinculado y otro proceso adquiere un lock nuevo: bot y Guardian
pueden correr a la vez.

**Corrección propuesta.** No borrar el archivo de lock nunca. `flock` se libera
solo al morir el proceso.

### Resolución

- **Evidencia:** en el VPS, `binancebot.service` y `binancebot-guardian.service`
  corren como `binancebot` con `PrivateTmp=no` y comparten
  `/tmp/trading_bot.lock`. El lock es lo único que impide que corran a la vez.
- **Qué:** el archivo de lock ya no se borra nunca, ni al adquirir ni al
  liberar (borrarlo al liberar tenía la misma carrera: otro proceso podía haber
  abierto el inode viejo). Al liberar se vacía el contenido mientras se sostiene
  el `flock`. `healthcheck` interpreta un lock vacío como `ABSENT`.
- **Por qué alcanza:** el kernel libera `flock` cuando el proceso muere, así
  que un lock "stale" no puede bloquear; el pid adentro es solo informativo.
- **Ajuste por revisión:** como el archivo ahora es permanente, puede haberlo
  creado otro usuario (por ejemplo un script de mantenimiento con `sudo`). Un
  archivo existente se abre sin `O_CREAT` (que `protected_regular` rechaza en
  `/tmp` para archivos ajenos) y, si no hay permiso de escritura, en solo
  lectura: `flock` funciona igual, solo se omite el pid informativo.
- **Transición:** el código anterior a v1.9 todavía borra el lock. La carrera
  queda cerrada cuando bot y Guardian corren v1.9 (el deploy cambia ambos a la
  vez).
- **Prevención:** `trading/test_process_lock.py` (2 de 7 casos fallaban con el
  código anterior: el robo de un lock vacío y el borrado al liberar).

## F-10 — Auto-blacklist "3 SL en 5 días" no persiste

- **Severidad:** Media · **Estado:** RESUELTO (aprobado por el operador; desplegado 2026-12-03, `e89374c`)
- **Archivo:** `trading/orchestration/position_lifecycle.py:307`.

**Problema.** Agrega el símbolo solo a `config.BLACKLIST_SYMBOLS` en memoria.
Cada ciclo es un proceso nuevo, así que se pierde, aunque Telegram avisa
"agregado a BLACKLIST".

**Corrección propuesta.** Usar `market._persist_blacklist` (con escritura
atómica, ver F-18).

**Resolución.** el operador aprobó el cambio el 2026-12-03. El tercer SL en 5 días agrega el
símbolo a la blacklist dinámica persistida (`market._persist_blacklist`, con
escritura atómica). La revisión cada 6 h solo lo rehabilita cuando el símbolo
tiene menos de 2 SLs en 5 días (si no hay historial, sigue bloqueado), además
de los criterios de volatilidad. Versión `v1.12-approved-risk-guards` (capability `approved-risk-guards-v1`).


## F-11 — Tests que llaman a Binance real

- **Severidad:** Media · **Estado:** RESUELTO (mergeado en [PR #10](https://github.com/matias98vega/BinanceBot/pull/10); desplegado 2026-12-03 en `2077d25`)
- **Archivos:** `trading/test_rebalance.py` (5 tests `test_telegram_*`), rutas
  `telegram_commands._render_page('capital')` →
  `analytics_engine.get_live_capital_accounting_stats` →
  `reconcile_capital_ledger.observe_capital` (`GET /api/v3/account` firmado).
  También `telegram_commands._public_price:386` usa `urllib` directo.

**Evidencia.** Con sockets bloqueados: 90 intentos de conexión a
`api.binance.com` desde 5 tests. En el VPS, con `.env`, son consultas firmadas
reales (de lectura), y vuelven la suite muy lenta por los backoffs.

**Corrección propuesta.** Mockear la observación de capital en esos tests y
agregar un guard global de red en la suite (por ejemplo en `sitecustomize.py`
bajo `BINANCEBOT_TEST_MODE`) que haga fallar cualquier conexión saliente.

### Resolución

- **Qué:** los tests de la página `capital` mockean
  `reconcile_capital_ledger.observe_capital` (observación incompleta, como
  cuando Binance no responde). Además, `trading/offline_guard.py` bloquea toda
  conexión saliente no local en procesos de test; lo instala
  `config_loader.py` al importarse (lo usan `config.py`, Telegram y el
  dashboard), así que cubre cualquier test que toque un cliente. Una conexión
  bloqueada falla al instante, sin los reintentos con espera de `_urlopen`.
- **Por qué no `sitecustomize.py`:** Python solo lo carga si la raíz del repo
  está en `sys.path` al arrancar; con `python -m unittest discover -s trading`
  no ocurre (se verificó: carga el `sitecustomize` del sistema).
- **Producción:** el guard usa la misma detección que ya impide a los tests
  escribir analytics y estado operativo (`BINANCEBOT_TEST_MODE` o argv de
  `unittest`/`discover`/`pytest`). Ignora a propósito
  `BINANCEBOT_DISABLE_EXTERNAL_NOTIFICATIONS`, que solo silencia alertas.
  Loopback y sockets Unix siguen permitidos.
- **Ajuste posterior ([PR #11](https://github.com/matias98vega/BinanceBot/pull/11)):**
  un proxy HTTP(S) en loopback (`HTTPS_PROXY=http://127.0.0.1:…`) tunelizaba
  hacia el exchange esquivando la excepción de loopback. Ahora el guard borra
  las variables de proxy y fija `NO_PROXY=*` en procesos de test. En el VPS no
  hay proxy; se detectó en el contenedor de desarrollo.
- **Prevención:** `trading/test_offline_guard.py`. La suite completa con
  sockets bloqueados ya no registra intentos de red, y la validación del
  candidato en el deploy deja de esperar backoffs contra Binance.

## F-12 — Gate de deploy acoplado a v1.5→v1.7 y a hashes fijos

- **Severidad:** Media · **Estado:** RESUELTO (por procedimiento)
- **Archivo:** `ops/deploy_spot_safety.py:1036` (`_final_v17_compatibility`).

**Problema.** Con LONGs abiertos, la compatibilidad exige que la release actual
sea exactamente `v1.5-preventive-futures-close-fix` y compara hashes de AST y
bytes fijos de archivos fuente. Cualquier cambio futuro en esos archivos, aunque
sea un comentario, bloquea el deploy mientras haya LONGs abiertos.

**Corrección propuesta.** Definir un mecanismo de compatibilidad por release que
no requiera editar hashes a mano, o documentar el procedimiento "deploy solo con
exposición cero".

**Mitigación (2026-12-01).** `binancebot-auto-deploy` (`docs/AUTO_DEPLOY.md`)
espera solo a que no haya posiciones abiertas y despliega sin intervención
manual, así que ya no hace falta vigilar el momento. El acoplamiento de fondo
sigue pendiente: hoy no se puede desplegar con posiciones abiertas.

**Mitigación adicional (2026-12-03).** En producción el bot casi nunca quedaba
en cero, porque abría otra posición apenas se liberaba un lugar. Desde v1.9,
mientras hay un deploy pendiente, el ciclo no abre entradas nuevas
(`trading/deploy_drain.py`, aviso `/run/binancebot-deploy-drain`) y el bot se
vacía solo. El aviso vence a la hora y el automatizador lo retira si el deploy
falla o queda bloqueado.

**Resolución (2026-12-03).** Se adopta la segunda opción propuesta: el deploy
se hace solo con exposición cero, y queda documentado como política en
`docs/AUTO_DEPLOY.md`. El automatizador ya lo garantiza (espera cero
posiciones y vacía el bot con el aviso de drenaje). El chequeo de
compatibilidad v1.5→v1.7 queda como código heredado que no se actualiza por
versión; no bloquea deploys con cero posiciones.


## F-13 — Tests dependientes del orden y con `sleep` reales

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)

**Problema.** `test_atomic_persistence`, `test_binance_client` y
`test_cycle_recovery_lock` fallan al importar si `BINANCE_API_KEY` no está
definido: dependen de que otro módulo lo haya seteado antes. Varios tests
ejecutan backoffs reales (`time.sleep`). `test_feature_semantics`,
`test_statistical_baseline` y `test_xgboost_experiment` requieren
`scipy`/`sklearn`, que `requirements.txt` no incluye completos.

**Corrección propuesta.** `os.environ.setdefault` de claves ficticias en esos
módulos, mockear `time.sleep` en los caminos de reintento y completar
`requirements.txt`, o saltear con `skipUnless` si faltan.

**Resolución.** el guard offline (`offline_guard.install`) define claves Binance ficticias
en los procesos de test, así que cualquier módulo importa solo y un `.env` real
nunca completa esas variables en un test. Los tests que pasan por el sondeo de
OCO de protección mockean su `sleep` (ahorraban 3 s reales cada uno) y r16 ya
no llega a la red. Las dependencias ML (`scipy`/`sklearn`) siguen fuera de
`requirements.txt`: esos tests ya corren con el entorno del deploy.


## F-14 — Guardian: contadores de riesgo inconsistentes

- **Severidad:** Baja · **Estado:** RESUELTO (aprobado por el operador; desplegado 2026-12-03, `e89374c`)

**Problema.** El Guardian incrementa `consec_sl` aunque la posición tuviera un
parcial tomado (el ciclo no lo hace), no setea `skip_next_cycles` ni
`last_sl_time` y no evalúa el límite de pérdida diaria.

**Resolución.** el operador aprobó el cambio el 2026-12-03. El ciclo y el Guardian usan
`risk_bookkeeping`: la mitad en breakeven tras un parcial no suma
`consec_sl`; un SL completo setea `last_sl_time`, `skip_next_cycles=2` e
historial por símbolo (que alimenta F-10); y el Guardian aplica el límite de
pérdida diaria cuando conoce el capital inicial del día. Versión `v1.12-approved-risk-guards` (capability `approved-risk-guards-v1`).


## F-15 — Guardian: PnL de cleanup estimado

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)

**Problema.** Cuando el SL nativo ya cerró la posición, el Guardian contabiliza
el PnL con el precio actual en vez del fill real de la orden STOP_MARKET.

**Resolución.** El cleanup consulta la orden STOP_MARKET y, si está `FILLED`,
usa su `avgPrice` y `executedQty`; si no se puede leer, conserva el precio
actual y lo indica en `fill_source` del evento. Versión `v1.11-protective-order-idempotency` (capability `protective-order-idempotency-v1`).

## F-16 — Deriva documental de versiones

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)

**Problema.** `README.md` y `docs/VERSION_HISTORY.md` dicen runtime `v1.2`,
`docs/ROADMAP.md` dice `v1.4`, y `VERSION` y `VERSIONING_POLICY.md` dicen `v1.7`.
`docs/CHANGELOG.md` dice "todavía no existe v1.3". `ARCHITECTURE.md` lista
FakeBinanceClient como pendiente, pero ya existe.

**Resolución.** `README.md`, `docs/VERSION_HISTORY.md` y `docs/ROADMAP.md` ya no fijan
una versión: remiten a `VERSION` y a `trading/version_history.py`.
`ARCHITECTURE.md` registra que `FakeBinanceClient` existe. La entrada antigua
de `CHANGELOG.md` se conserva como historial.


## F-17 — Mojibake en comentarios

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)

**Problema.** Comentarios y algunos mensajes de consola con texto doblemente
decodificado (`â”€â”€`, `âœ…`), por ejemplo en `cycle_runner.py` y `bot.py`
(que además tiene BOM).

**Resolución.** se repararon 51 líneas de `orchestration/cycle_runner.py` y 2 de
`bot.py` (comentarios y mensajes de consola), y se quitó el BOM de `bot.py`.
No cambia ninguna decisión. Además del texto de consola, cambia el motivo
por defecto de rechazo que se guarda en el timeline: `sin candidatos vÃ¡lidos`
pasa a `sin candidatos válidos` desde este deploy (agrupar ambos al analizar
motivos).


## F-18 — `blacklist_dynamic.json` versionado y escritura no atómica

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)

**Problema.** Es un archivo runtime mutable, pero está versionado en git (no
está en `.gitignore`) y se escribe con `open('w')` sin reemplazo atómico.

**Resolución.** `_persist_blacklist` y `_remove_from_dynamic_blacklist` escriben con
`atomic_persistence.atomic_write_text`, que respeta el symlink de la release
inmutable y conserva el modo del archivo. El archivo sigue versionado: el
deploy lo trata como ruta mutable (`MUTABLE_PATHS`) y lo reemplaza por el
compartido, así que dejar de versionarlo requiere validar el deploy en el
VPS y queda como seguimiento sin urgencia.


## F-19 — `manage_short` da por cerrado un SHORT cuyo cierre MARKET falló

- **Severidad:** Crítica · **Estado:** RESUELTO (mergeado en [PR #5](https://github.com/matias98vega/BinanceBot/pull/5); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/shorts.py:553` (`_close_short_market`), llamado desde
  `manage_short` (SL por software y salidas por estancamiento).
- **Origen:** revisión independiente del PR #1.

**Problema.** Es el mismo defecto que F-02, pero en el ciclo principal.
`_close_short_market` traga cualquier excepción y devuelve un PnL estimado;
`manage_short` devuelve `closed_sl`/`closed_manual`, `handle_close` borra la
posición y `_cancel_tp` cancela el TP.

### Resolución

- **Qué:** la confirmación de cierre de F-02 pasó al módulo compartido
  `trading/futures_close.py`, que ahora usan el Guardian y `manage_short`
  (SL por software y las dos salidas por estancamiento). Si el cierre no se
  confirma `FILLED` por la cantidad completa, `manage_short` devuelve
  `close_failed`; el ciclo conserva la posición con su TP y su SL nativo y
  registra `short_close_not_confirmed` (CRITICAL).
- **Hallazgo adicional:** tras un cierre por software o cuando la posición ya
  no existe en el exchange (por ejemplo, porque se ejecutó el TP), solo se
  cancelaba el TP y el STOP_MARKET nativo quedaba huérfano, con riesgo de
  cerrar un SHORT futuro del mismo símbolo. Ahora se cancelan ambas
  protecciones.
- **Revisión independiente:** detectó que, al cancelar también el SL nativo,
  una respuesta vacía o momentánea de `positionRisk` dejaría sin protección un
  short vivo. Ahora una posición cuenta como cerrada solo si dos lecturas
  consecutivas traen una fila del símbolo sin cantidad short.
- **Prevención:** `trading/test_short_cycle_close.py`, con cierre confirmado,
  fallido, expirado, parcial y `NEW`, posición ya cerrada en el exchange,
  respuesta vacía, una sola lectura en cero y contrato del módulo compartido.
  6 de esos tests fallaban con el código anterior.
- **Versionado:** se incluye en `v1.8-guardian-short-close-fix`, que todavía
  no se había desplegado ni tenía trades abiertos.

## F-20 — Un error transitorio borra `sl_order_id` del estado

- **Severidad:** Media · **Estado:** RESUELTO (mergeado en [PR #5](https://github.com/matias98vega/BinanceBot/pull/5); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/shorts.py:436` (`manage_short`).
- **Origen:** revisión independiente del PR #1.

**Problema.** Si falla la consulta `GET /fapi/v1/order` del SL nativo, el código
pone `sl_order_id = ''` aunque el STOP_MARKET siga activo. Se pierde el id para
cancelarlo, y un stop huérfano podría cerrar un SHORT nuevo en el mismo símbolo.

### Resolución

- **Qué:** el id se borra solo ante un estado terminal confirmado
  (`CANCELED`, `EXPIRED`, `REJECTED`, `EXPIRED_IN_MATCH`, `FILLED`). Ante un
  error de consulta se conserva, y mientras el SL nativo pueda estar activo no
  se lanza el cierre por software; el Guardian sigue verificando la posición
  real vía `positionRisk`.
- **Prevención:** tests de error transitorio (conserva el id y no cierra) y de
  estado terminal (borra el id y habilita el SL por software).

## F-21 — Guardian repite alertas mientras un cierre sigue fallando

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)
- **Archivo:** `trading/sl_guardian.py` (alerta "GUARDIAN SL SHORT … cerrando").

**Problema.** Tras un cierre fallido, la posición se conserva y cada corrida del
Guardian (cada 1 minuto) vuelve a alertar. El antispam de Telegram usa el texto
exacto del mensaje, y este incluye el precio, así que no deduplica.

**Corrección propuesta.** Usar `event_key` estable por posición en `send_alert`.

**Resolución.** Las alertas de cierre del Guardian (LONG y SHORT) usan
`guardian_sl:<id>` y `guardian_sl:<id>:failed`; las del ciclo SHORT,
`short_close:<id>`. El episodio se rearma cuando el cierre se confirma o el
precio vuelve del lado sano del SL. Un cierre aceptado pero sin confirmar
(posible ejecución parcial) usa su propio episodio (`:unconfirmed`), así no lo
oculta un "no enviado" anterior. Desde v1.13 openclaw no recibe de nuevo un
mensaje que ya entregó en el episodio activo (se registra solo si el envío
terminó bien; un mensaje distinto en la misma clave sí se envía);
`critical_alerts` del Guardian (stdout) sigue listándolas en cada corrida.
Versión `v1.11-protective-order-idempotency` (capability `protective-order-idempotency-v1`).

## F-22 — Reintento de cierre SHORT no confirmado sin releer el tamaño real

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)
- **Archivo:** `trading/shorts.py` (salidas por estancamiento en `manage_short`).
- **Origen:** revisión independiente del PR #5.

**Problema.** Si un cierre por estancamiento queda sin confirmar (por ejemplo,
ejecución parcial), el ciclo siguiente reenvía un MARKET `reduceOnly` por la
cantidad local original y vuelve a alertar. `reduceOnly` impide abrir un LONG,
pero la cantidad local queda desalineada hasta que la reconciliación o
`positionRisk` la resuelven, y las alertas se repiten cada 2 minutos. Tampoco
hay un test a nivel `CycleRunner` de la acción `close_failed`.

**Corrección propuesta.** Releer `positionRisk` antes de reintentar y ajustar
la cantidad; usar `event_key` estable en la alerta; agregar el test de
`CycleRunner`.

**Resolución.** `futures_close.close_quantity` relee `positionRisk` antes de
cada cierre MARKET (ciclo y Guardian) y usa el tamaño real solo cuando es menor
que el local; registra `short_quantity_resynced`. Si no se puede leer, mantiene
la cantidad local (`reduceOnly` acota el riesgo). En el Guardian, si el tamaño
no se puede leer pero el SL nativo figura `FILLED`, se limpia el estado sin
reenviar el cierre. El PnL de una parte cerrada antes queda en F-28. Alertas con `event_key`
estable (ver F-21). El test a nivel `CycleRunner` queda pendiente. Versión `v1.11-protective-order-idempotency` (capability `protective-order-idempotency-v1`).

## F-23 — Creación de OCO de protección sin id idempotente

- **Severidad:** Media · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)
- **Archivo:** `trading/longs.py` (bucle `OCO_MAX_RETRIES` y recolocación de OCO).
- **Origen:** corrección de F-03.

**Problema.** La creación de una OCO se reintenta (en la capa HTTP y en el
bucle de `open_long`) sin un id idempotente. Si una OCO se creó y su
respuesta se perdió, el reintento falla por balance bloqueado
(-2010) y el flujo puede terminar en recálculo de balance, venta de emergencia
o `recovery_pending`, en lugar de reconocer la OCO existente.

**Corrección propuesta.** Enviar `listClientOrderId` determinístico y, ante un
resultado ambiguo, consultar `GET /api/v3/orderList` por ese id antes de
reintentar, con el mismo patrón de `order_idempotency`.

**Resolución.** `order_idempotency.place_protective_oco` envía un
`listClientOrderId` nuevo por intento (`po<tag>_...`) y, ante cualquier error
del POST, busca la lista por ese id (con sondeo si el error es ambiguo) y la
devuelve si existe. Lo usan la entrada LONG, el trailing, la recolocación, el
parcial, el cierre preventivo y los pipelines de auditoría y ciclo de vida.
Antes de una venta de emergencia, la entrada adopta una OCO `EXECUTING` propia
del símbolo, solo si su `listClientOrderId` es uno que esa misma entrada
envió (nunca la OCO de otra posición). Un rechazo por id duplicado (reenvío
HTTP de un POST que sí entró) se trata como ambiguo y se sondea. El caso de
resultado desconocido fuera de la entrada queda en F-29. Versión `v1.11-protective-order-idempotency` (capability `protective-order-idempotency-v1`); la v1.10 la registra como `known_bug`.

## F-24 — Parcial LONG con comisión en el activo base queda trabado y sin protección

- **Severidad:** Crítica · **Estado:** RESUELTO (mergeado en [PR #7](https://github.com/matias98vega/BinanceBot/pull/7); desplegado 2026-12-03 en `2077d25`)
- **Archivo:** `trading/partial_spot_long.py` (`attempt_partial_long_spot`,
  `reconcile_pending_partial_long_spot`).
- **Origen:** incidente en producción, detectado el 2026-12-03 en el VPS.

**Problema.** Cuando la cuenta paga las comisiones con el mismo activo de la
posición (BNB en BNBUSDT), tras la venta parcial el saldo baja por la cantidad
ejecutada **más** la comisión. Ambas comprobaciones exigían
`saldo == saldo_anterior − ejecutado` exacto, así que la parcial se marcaba
`BALANCE_EXECUTION_MISMATCH` / `BALANCE_OR_ORDER_MISMATCH` para siempre.

**Evidencia (producción).** `long_BNBUSDT_1796142975`: venta parcial de 0.017
BNB ejecutada a 566.12 (orden 13132376373), comisión 0.00001275 BNB. El saldo
real 0.01783954 = 0.03485229 − 0.017 − 0.00001275, exacto. La OCO original se
canceló para la parcial y la nueva nunca se colocó: la posición quedó **sin
protección en el exchange durante más de 33 horas**, el ciclo difería su
gestión y el Guardian la salteaba. Además bloqueaba el deploy automático,
que espera cero posiciones.

### Resolución

- **Qué:** la comisión cobrada en el propio activo de la posición se lee de los
  trades de esa orden (`GET /api/v3/myTrades` por `orderId`) y se suma antes de
  comparar o de probar el remanente. Si esa lectura falla se usa 0, es decir,
  la comprobación estricta anterior (falla cerrada).
- **Revisión independiente:** si la cuenta no tiene saldo extra del activo,
  la comisión sale de la propia posición y la OCO por el remanente completo
  sería rechazada. Ahora se protege lo realmente libre (redondeado al paso),
  solo cuando el faltante se explica por esa comisión; cualquier otro
  faltante sigue bloqueando. La lectura de la comisión se reintenta una vez si
  el trade todavía no aparece.
- **Prevención:** `trading/test_partial_spot_base_fee.py` reproduce el caso con
  los números de producción: parcial con comisión en el activo base protegida,
  reconciliación de una posición ya trabada, y ambos caminos sin evidencia de
  comisión que siguen bloqueados. Los 2 casos de éxito fallaban con el código
  anterior. El `FakeBinanceClient` puede cobrar la comisión de venta en el
  activo base y filtra `myTrades` por `orderId`.
- **Versionado:** incluido en `v1.9-idempotent-entry-orders`, todavía no
  desplegada.
- **Posición afectada (resuelta el 2026-12-03):** no podía destrabarse sola con
  la v1.7 y a su vez impedía desplegar la corrección. Con autorización
  explícita del operador ("sí, vendé BNB"), la sesión del VPS ejecutó
  `ops/oneoff/2026-12-03_close_stuck_bnb_long.py`: bajo el lock del bot, con
  pasada en seco previa y backup de `state.json`, vendió 0.017 BNB a mercado
  (orden 13140714016, fill 563.49, `FILLED`) y cerró la posición en el estado y
  en analytics con `exit_reason=OPERATOR_RECOVERY_CLOSE`. Resultado neto del
  trade completo (parcial + cierre, comisiones en BNB descontadas): +0.0646
  USDT. Backup: `/home/binancebot/backups/state-before-bnbfix-1796263987.json`.

## F-25 — El vaciado previo al deploy no se ve en Telegram ni en BotState

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)
- **Origen:** revisión independiente del PR #7.

**Problema.** Mientras el bot no abre entradas por un deploy pendiente, el
ciclo termina como `IDLE_NO_SIGNAL` y Telegram no explica la pausa.

**Corrección propuesta.** Reflejarlo en el estado operativo (por ejemplo
`operational_reason=DEPLOY_DRAIN`) y mostrarlo en Diagnóstico.

**Resolución.** con el flag de vaciado activo y sin trades abiertos en el ciclo, el estado
operativo queda `MAINTENANCE` con razón `DEPLOY_DRAIN` (bloquea entradas
nuevas en el heartbeat), y Diagnóstico de Telegram lo muestra en
"Operational reason".


## F-26 — Trailing LONG: si falla la nueva OCO, la posición queda sin protección

- **Severidad:** Alta · **Estado:** RESUELTO (mergeado en [PR #11](https://github.com/matias98vega/BinanceBot/pull/11); desplegado en `61a9880`)
- **Archivo:** `trading/longs.py` (`manage_long`, bloque de trailing stop).
- **Origen:** revisión de F-23, 2026-12-03.

**Problema.** El trailing cancela la OCO y coloca una nueva con el SL subido.
Si la nueva OCO fallaba, la excepción se tragaba (`except Exception: pass`) y
`oco_order_list_id` seguía apuntando a la OCO ya cancelada. El Guardian saltea
los LONG con id de OCO, y `manage_long` veía la lista `ALL_DONE` sin ninguna
pata `FILLED` y seguía de largo, sin recolocar. Si el precio no volvía a
disparar el trailing, el LONG quedaba sin SL en el exchange y sin SL de
software hasta la salida por estancamiento (5 a 12 h).

### Resolución

- **Qué:** una lista OCO terminada (`ALL_DONE`/`REJECT`) sin ninguna pata
  ejecutada se considera muerta: se borra el id y se recoloca la protección
  con `_recolocar_oco` (que usa el saldo real y vende si el precio ya está
  bajo el SL). Si falla el reemplazo del trailing, se envía alerta CRITICAL y
  se borra el id salvo que el exchange confirme que la OCO anterior sigue
  `EXECUTING` (por ejemplo, porque la cancelación misma falló); así el
  Guardian cubre el SL de inmediato.
- **Versionado:** `v1.10-long-oco-protection-recovery` (capability
  `long-oco-protection-recovery-v1`). La v1.9 registra F-26 como `known_bug`.
- **Revisión independiente (`/code-review`):** se corrigieron:
  - Si la respuesta del POST de la nueva OCO se pierde pero la OCO existe, se
    la busca en `openOrderList` y se adopta. Antes de recolocar también se
    adopta una OCO viva del símbolo que no use otra posición.
  - Si no hay saldo libre pero sí saldo bloqueado (o ilegible), nunca se
    registra `closed_manual`.
  - La venta MARKET bajo SL solo se contabiliza si hubo fill (con el precio
    real). Si no lo hubo, la posición queda abierta y se alerta URGENTE.
  - Las patas ejecutadas parcialmente antes de cancelar se guardan en
    `oco_partial_fills`, con evento CRITICAL y alerta URGENTE.
  - Una lista inexistente (-2011/-2013) se trata como muerta.
  - La alerta del trailing es CRITICAL, y la de recuperación dice la causa.

  No se aplicó: recolocar con el SL nuevo del trailing en vez del anterior.
  Es más conservador mantener el SL ya registrado, y cambiarlo es de
  estrategia.
- **Prevención:** `trading/test_long_oco_replacement.py`, con 11 casos. Con el
  código anterior fallan 3 de los 6 originales y los 5 agregados por la
  revisión.
- **Estado en producción al corregirlo:** sin LONGs abiertos.

---

## F-27 — Tests que llegan a `residuals` escriben datos reales

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)
- **Archivo:** `trading/residuals.py` (`_status_path`).
- **Origen:** verificación de F-26, 2026-12-03.

**Problema.** Un test que pasa por `residuals.handle_unprotectable_residual`
sin mockearlo escribe `data/history/residuals_status.json` del checkout donde
corre. Si corre en el VPS sobre `/opt/binancebot/current`, puede escribir los
datos reales. El guard de escrituras para tests (analytics y estado
operativo) no cubre este archivo. Detectado porque un test nuevo lo creó en
el contenedor de desarrollo (se borró y el test ahora lo mockea).

**Resolución.** `offline_guard.production_write_blocked` impide que un proceso de test
escriba un archivo runtime real (ruta capturada al importar, antes de que los
tests la redirijan a temporales). Lo usan `residuals._save`,
`futures_reconciliation._write_json`, `utils.log_trade` y
`utils.log_analysis` y el log de cierres preventivos del ciclo (rutas reales
fijadas en `config` al importarlo): la suite completa escribía además
`futures_reconciliation_status.json` y `trades_log.txt` reales. Verificado:
tras correr la suite no cambia ningún archivo fuera de temporales.


## F-28 — Cierre SHORT con tamaño releído no contabiliza la parte cerrada antes

- **Severidad:** Baja · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)
- **Archivo:** `trading/shorts.py` (`_close_short_market`), `trading/sl_guardian.py`.
- **Origen:** revisión independiente del PR #14 (F-22).

**Problema.** Si un cierre anterior ejecutó parte del SHORT sin confirmarse,
el reintento cierra solo el tamaño real y el trade se registra con el PnL de
ese resto. El PnL de la parte cerrada antes falta en `total_pnl_usdt`,
`daily_pnl_usdt` y analytics. El evento `short_quantity_resynced` deja la
diferencia en el timeline. Antes de F-22 el reintento reenviaba la cantidad
local y el PnL se calculaba igual sobre el ejecutado, así que no empeora.

**Corrección propuesta.** Guardar el `orderId` del cierre no confirmado y, al
reintentar, sumar su fill real al PnL del trade.

**Resolución.** Un cierre aceptado pero sin confirmar guarda su `orderId` en
la posición (`unconfirmed_close_order_ids`; el Guardian persiste el estado
para conservarlo). Cuando un cierre posterior se confirma, se suma al PnL del
trade lo que ejecutaron esas órdenes (`futures_close.settle_earlier_closes`),
con un evento `short_earlier_close_booked`; las órdenes que no se pueden leer
quedan listadas en `unresolved_order_ids`. Lo mismo vale cuando la posición
aparece ya plana (ciclo) o la cerró el SL nativo (Guardian): esas órdenes se
contabilizan con su fill y solo el resto se estima a precio de mercado.
Versión `v1.13-execution-follow-ups`.


## F-29 — OCO de protección con resultado desconocido fuera de la entrada LONG

- **Severidad:** Media · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)
- **Archivo:** `trading/order_idempotency.py` (`place_protective_oco`) y sus
  llamadores (trailing, `_recolocar_oco`, parcial, cierre preventivo,
  auditoría de huérfanos).
- **Origen:** revisión independiente del PR #14 (F-23).

**Problema.** Si el POST de la OCO y todas las consultas por
`listClientOrderId` fallan, la OCO puede existir pero el error no lo
distingue de un rechazo. Solo la entrada LONG adopta la lista enviada desde
`openOrderList`. En el trailing el id se borra y el Guardian cubre con SL de
software. Si luego vende, la venta falla por saldo bloqueado y la posición
puede limpiarse como `already_closed` con la OCO viva.

**Corrección propuesta.** Lanzar un error de resultado desconocido y que los
llamadores adopten la lista enviada (`protective_list_client_id` ya viaja en
la excepción) antes de borrar ids o marcar la posición sin protección.

**Resolución.** Si la consulta directa por `listClientOrderId` falla,
`place_protective_oco` busca la lista en `openOrderList` antes de rendirse; el
error marca `protective_outcome_unknown` solo cuando tampoco se pudo leer
`openOrderList`. El Guardian ya no da por cerrado un LONG sin saldo libre si
hay saldo bloqueado por encima de los mínimos del exchange: devuelve `locked`,
conserva la posición y alerta CRITICAL; si el saldo bloqueado no se puede leer
devuelve `balance_unknown`. Que los llamadores (trailing, `_recolocar_oco`,
parcial, cierre preventivo, auditoría de huérfanos) adopten la lista cuando el
resultado es desconocido queda como F-30. Versión `v1.13-execution-follow-ups`.


## F-30 — Los llamadores de la OCO protectora ignoran un resultado desconocido

- **Severidad:** Media · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)
- **Archivo:** llamadores de `order_idempotency.place_protective_oco`
  (trailing, `_recolocar_oco`, parcial, cierre preventivo, auditoría de
  huérfanos).
- **Origen:** revisión independiente del PR #17.

**Problema.** `place_protective_oco` marca `protective_outcome_unknown` y
`protective_list_client_id` en el error, pero ningún llamador los lee: ante
un timeout del POST con todas las consultas caídas siguen borrando el id de
la OCO o marcando la posición sin protección, aunque la OCO pueda existir.
Desde v1.13 el Guardian ya no limpia esa posición como cerrada (alerta
`locked`), así que el riesgo es una alerta CRITICAL persistente y una OCO
viva sin seguimiento, no una pérdida de la posición.

**Corrección propuesta.** Cuando `protective_outcome_unknown` es True, conservar
el id anterior o guardar `protective_list_client_id` como pendiente, y que el
ciclo siguiente la adopte desde `openOrderList`.

**Resolución.** Revisando los llamadores: el trailing ya adopta una OCO viva
(F-26) y toda LONG sin id pasa por `_reprotect_long`, que adopta la OCO viva
del símbolo antes de recolocar, y `_recolocar_oco` no cierra con saldo
bloqueado. El hueco real era la auditoría de huérfanos: tras un resultado
desconocido las monedas quedaban bloqueadas y no volvían a verse como
huérfanas. Ahora la posición se registra sin id (`protection_warning =
oco_outcome_unknown`) y el ciclo siguiente adopta o recoloca. Además, un
rechazo explícito 4xx ya no se marca como desconocido. Los reconciliadores de
parcial y cierre preventivo siguen deteniéndose (sin vender) ante una OCO no
rastreada y requieren revisión manual; la OCO viva protege las monedas.
Versión `v1.14-closed-candle-volume`.


## F-31 — El deploy nunca borra releases viejas y llena el disco

- **Severidad:** Alta · **Estado:** RESUELTO (automatizador reinstalado en
  `e89374c` el 2026-12-03 20:43Z; su primera corrida borró los sandboxes de
  validación de `/var/tmp` y quedó `UP_TO_DATE`)
- **Archivo:** `ops/auto_deploy.sh`, `ops/deploy_immutable_release.sh`.
- **Origen:** incidente en producción, 2026-12-03 desde las 15:11.

**Problema.** Cada deploy crea una release en `/opt/binancebot/releases` y un
venv completo en `/opt/binancebot/venvs`, y ninguno de los dos scripts borra
las anteriores. Después de varios deploys en el día, el disco se llenó: cada
ciclo terminó en `Bot error inesperado: [Errno 28] No space left on device` y
el deploy de v1.14 quedó en `BLOCKED_PRE_CUTOVER`. Las protecciones en el
exchange (OCO y STOP_MARKET) siguieron activas, pero el bot no podía escribir
su estado.

**Resolución.** `auto_deploy.sh` borra en cada corrida las releases viejas y su
venv: conserva la activa y las 2 más recientes, y nunca borra nada en uso ni en
construcción; una release fallida no cuenta entre las conservadas. Con menos
de 1 GB libre avisa una vez por día y no despliega ni pausa entradas. Quedan dos pasos manuales en el VPS: liberar disco la primera vez y
reinstalar la copia root (`sudo bash ops/install_auto_deploy.sh`), porque el
timer no ejecuta el archivo del repositorio.

**Reparación en el VPS (2026-12-03, aprobada por el operador).** El disco llegó
al 100 %. Se liberaron ~11 GB y quedó al 50 % (12 GB libres):

- 13 releases y venvs viejos (~3.9 GB); se conservaron `441646f`, `02a5b48`,
  `31fb65f` y `697bcc6`;
- 21 carpetas `/var/tmp/binancebot-{immutable-deploy,candidate-validation}-*`
  (~6.2 GB; ~516 MB por validación), que el deploy tampoco borraba;
- el journal, reducido a 500 MB (~1.1 GB).

Después se instaló el automatizador (`4dbddf4`), y su primera corrida borró
`697bcc6`. Ahora también borra los sandboxes de validación y deja solo las 3
carpetas de deploy más recientes de `/var/tmp` (`AUTO_DEPLOY_KEEP_DEPLOY_TMP`).


## F-32 — Un ENOSPC deja líneas JSONL cortadas y bloquea los deploys

- **Severidad:** Alta · **Estado:** RESUELTO (desplegado 2026-12-03, `e89374c`)
- **Archivo:** escritores de `data/history/*.jsonl` (`history.py`,
  `decision_timeline.py`, `operational_state.py`, `analytics.py`,
  `capital_ledger.py`, `feature_store.py`, `pre_entry_gate_evidence.py`,
  `reconcile_existing_positions.py`).
- **Origen:** incidente F-31, 2026-12-03.

**Problema.** Los escritores hacían `open(path, 'a').write(línea)`. Con el disco
lleno, la escritura quedaba a mitad y dejaba una línea cortada. Entre 18:11Z y
18:44Z quedaron 6: `decision_snapshots#74186`, `operational_state#72183` y
`#72190`, `snapshots#74602`, `timeline#5678` y `#5726`. `audit_data_quality.py`
las marca como CRITICO, y eso hizo fallar dos veces el deploy de `4dbddf4`
antes del cutover.

**Reparación de datos (aprobada por el operador).** Se hizo un backup completo
y las 6 líneas se movieron a cuarentena en
`data/history/backups/*.pre-enospc-fix-20261203` y
`*.corrupt-20261203.jsonl`. El audit solo escanea `data/history/*.jsonl` (sin
subcarpetas), así que la cuarentena debe quedar en `backups/`. Después se
borraron el marcador `failed-4dbddf4` y sus contadores para reintentar.

**Resolución.** `trading/jsonl_append.py` agrega una línea completa o nada. Toma
un `flock` exclusivo y, si la escritura falla o queda corta, trunca el archivo
al tamaño previo. Si el archivo ya termina en una línea cortada, el registro
nuevo empieza en su propia línea, sin reescribir bytes existentes. Lo usan todos
los escritores JSONL de `data/history`. No cambia el comportamiento de trading
ni la `bot_version`.

---


## F-33 — El registro de capital nunca recibe el PnL realizado

- **Severidad:** Alta · **Estado:** RESUELTO para cierres nuevos; ajuste histórico aprobado (script en v1.17, lo aplica el operador)
- **Archivo:** `trading/capital_ledger.py` (`register_realized_pnl`,
  `register_commission`, `register_funding_fee`), `trading/capital_accounting.py`.
- **Origen:** pregunta del operador sobre "UNEXPLAINED_DIFFERENCE" en Telegram, 2026-12-03.

**Problema.** Ningún flujo del runtime llama a `register_realized_pnl`,
`register_commission` ni `register_funding_fee`; solo se registran el capital
inicial y los rebalances. En el VPS, `capital_ledger.jsonl` tiene 1
`realized_pnl` (+0,0255) y 1 `commission` (+0,0021), contra 1.216 trades
cerrados desde el bootstrap del 2026-07-20. `capital_accounting` compara el
capital inicial (51,30) con el equity real sin ningún trade, así que el estado
queda en `UNEXPLAINED_DIFFERENCE` y el "PnL Trading neto" de Telegram (+0,03)
no significa nada.

**Corrección propuesta.** Registrar en el ledger, en cada cierre confirmado, el
PnL realizado neto y la comisión real (del fill del exchange), y el funding de
Futures desde el historial de income. Cargar los trades pasados en el ledger es
un backfill de históricos y requiere aprobación del operador.

**Corrección.** `analytics.log_trade_close`, por donde pasan todos los cierres
(ciclo, Guardian, parciales, preventivos), registra el PnL neto del cierre en el
ledger con `capital_ledger.register_trade_close`, una sola vez por trade id
(`reference_id = trade-close:<id>`); un proceso de test nunca escribe el ledger
real. Las comisiones ya van descontadas del PnL (convención
`realized_pnl_net_of_fees`), así que no se registran aparte. Pendiente: el
funding de Futures y el backfill de los trades anteriores (requiere aprobación);
hasta entonces el estado contable sigue en `UNEXPLAINED_DIFFERENCE`. Versión
`v1.16-net-pnl-accounting`.

**Ajuste histórico (aprobado por el operador el 2026-12-03).** El operador
confirmó que no hubo depósitos ni retiros desde el bootstrap y aprobó registrar
una sola vez la diferencia como PnL de trading histórico, en lugar de cargar
trade por trade. `trading/record_historical_pnl_adjustment.py` es de solo
lectura por defecto (consultas firmadas GET, sin órdenes) y muestra la
diferencia; con `--apply --amount X` escribe un único `realized_pnl`
(`reference_id = historical-pnl-adjustment-pre-v1.16`) solo si la observación
está completa, no hay posiciones abiertas (su PnL no realizado se valúa sin
comisiones), el estado es `UNEXPLAINED_DIFFERENCE`, la diferencia recién
calculada coincide con X (tolerancia 0,50) y el ajuste no existe. No reescribe
ni borra líneas del ledger. Lo ejecuta el operador en el VPS, idealmente
después de la primera limpieza de polvo. Versión `v1.17-dust-cleaning`.

**Funding de Futures.** `trading/funding_ledger.py` corre una vez por hora al
final del ciclo (fuera de `DRY_RUN`). Lee `/fapi/v1/income` con
`incomeType=FUNDING_FEE` (GET firmado) y registra cada evento una sola vez como
`funding_fee`, con `reference_id = funding:<tranId>` y la hora del evento.
Registra solo eventos desde el 2026-12-04 y, si ya existe el ajuste histórico,
solo los posteriores a él, porque ese ajuste ya absorbe el funding anterior.
No toca el estado, `trades.jsonl` ni el PnL diario; sin nueva `bot_version`.
Con esto, el ledger recibe PnL neto estimado, la corrección con las comisiones
reales (F-34) y el funding.

**Incidente del deploy de `8086352` (2026-12-03, revertido automáticamente).**
Antes del 2026-12-04 UTC, la consulta de funding salía con inicio posterior al
fin y Binance la rechazaba. El `except` que debía registrarlo fallaba con
`UnboundLocalError`, porque `CycleRunner.run` tenía tres `import logging`
locales que vuelven local el nombre en toda la función. El ciclo del canary
terminó en error, el deploy hizo rollback y producción siguió en `d0032bb`.
Corrección: se quitaron los imports locales, con un test AST que lo impide, y
el funding no consulta mientras el inicio no es anterior a ahora. `d0032bb`
tenía el mismo riesgo latente en el `except` de la conciliación de comisiones.

---

## F-34 — El PnL registrado por trade es bruto y no coincide con el exchange

- **Severidad:** Alta · **Estado:** RESUELTO para cierres nuevos (desplegado 2026-12-03 con v1.17, `9ac0b04`); comisión real del exchange pendiente
- **Archivo:** escritores de `data/history/trades.jsonl` (`history.record_trade_close`
  y sus llamadores en `longs.py`, `shorts.py`, `sl_guardian.py`,
  `orchestration/position_lifecycle.py`).
- **Origen:** misma investigación que F-33, 2026-12-03.

**Evidencia (VPS, lecturas firmadas de solo lectura aprobadas por el operador).**

- Los 1.486 trades de `trades.jsonl` tienen `fees` vacío: `fees_sum = 0`.
- Desde el 2026-07-20 el bot registra +19,53 USDT (LONG +13,39, SHORT +6,15).
  El capital pasó de 51,30 a ~31,7 USDT (24,32 USDT más ~7,36 en monedas Spot),
  sin depósitos ni retiros: una pérdida real de ~19,6.
- Futures desde el 2026-09-05 (`/fapi/v1/income`): realizado +4,30,
  comisiones −3,82, funding +0,02, neto +0,50. El bot registra +6,42 para los
  SHORT del mismo período.
- Spot, 30 símbolos LONG desde el 2026-07-20 (`myTrades`): ventas − compras
  −16,48 y comisiones 14,88. El neto queda entre −16,5 y −31,4 (las comisiones
  en el activo base ya están dentro de lo vendido), más ~7,4 de monedas que
  siguen en la cuenta (cota superior: incluye BTC, ETH y BNB, que pueden no ser
  símbolos LONG del bot): entre −9 y −24 USDT, o algo peor. El bot registra +13,39. En agosto
  de 2026 registra +3,35 y Binance da entre −20 y −25.

**Problema.** El PnL por trade es bruto (sin comisiones ni funding), y en LONG
Spot tampoco el bruto coincide con las ejecuciones: el desvío (~30 USDT) es
mayor que las comisiones. Las estadísticas de Telegram (win rate 64 %,
profit factor 1,32, PnL total +24,20) se calculan sobre ese PnL y muestran
ganancia en un sistema que pierde.

**Pendiente.** Identificar la causa del desvío LONG (precio de disparo en vez
de fill, parciales, restos sin vender, cierres sin trade) con los fills reales
por trade, y registrar el PnL neto desde el fill del exchange. Corregir
registros históricos requiere aprobación del operador.

**Causas encontradas en el código.**

1. Todas las rutas de cierre calculaban `(salida − entrada) × qty × (1 − 2 × fee)`:
   eso escala la ganancia en vez de pagar las comisiones. Un trade cerrado a su
   precio de entrada quedaba en 0 en vez de perder ~0,2 % del nocional, y una
   pérdida quedaba apenas reducida. Explica que las 384 salidas por
   estancamiento sumen +0,23 en bruto. Los parciales no descontaban comisión
   ninguna.
2. En la entrada LONG, el bot paga todo `cummulativeQuoteQty` pero registra solo
   la cantidad vendible tras la comisión en el activo base y el redondeo por
   step (`_adjust_spot_qty`). El costo del resto nunca se contabilizaba, y ese
   resto es el polvo que se acumula en Spot (F-35).
3. Las tasas estimadas eran bajas: `BNB_FEE_RATE` 0,075 % asume descuento BNB,
   pero la cuenta casi no tiene BNB; Futures usaba 0,04 % contra el 0,05 %
   taker estándar.

**Corrección.** `trading/trade_pnl.py` resta las comisiones sobre ambos
nocionales (`SPOT_FEE_RATE` 0,1 %, `FUTURES_FEE_RATE` 0,05 %) y lo usan todas las
rutas de cierre: ciclo, Guardian, parciales LONG y SHORT, y cierres
preventivos. Los LONG nuevos guardan `entry_cost_usdt` y `entry_managed_qty`;
el costo completo de la compra se reparte sobre las monedas gestionadas, así
que el resto no vendible queda como costo (si después se convierte, es
ganancia). Pendiente: leer la comisión real de cada fill del exchange en vez
de estimarla, y el funding de los SHORT. Los trades históricos conservan su PnL
bruto (corregirlos requiere aprobación). Versión `v1.16-net-pnl-accounting`.

**Pendientes registrados en la revisión del PR #24.** El cierre LONG del
Guardian contabiliza al precio leído antes de vender, no al fill de la orden
MARKET (`_close_spot_market` no devuelve el precio). Un cierre preventivo que
deja polvo no carga el costo de ese resto. Las estadísticas globales de
Telegram suman PnL bruto (antes de v1.16) y neto (desde v1.16); para comparar,
filtrar por versión. Los cierres simulados (`DRY_RUN` o posiciones `dry_run`)
no se registran en el ledger.

**Conciliación con el exchange.** `trading/fee_reconciliation.py` corre al final
de cada ciclo (fuera de `DRY_RUN`), con hasta 3 trades por ciclo. Toma los
trades cerrados hace más de 10 minutos y menos de 30 días cuyo cierre está en el
ledger (`trade-close:<id>`), y lee sus ejecuciones con GET firmados:
`myTrades` en Spot, en ventanas de 23 horas, y `userTrades` en Futures. Calcula
el PnL real con las comisiones reales: en LONG, ventas − compras − comisiones
no pagadas en la moneda; en SHORT, `realizedPnl` − comisiones. Escribe una línea
por trade en `data/history/fee_reconciliation.jsonl` y registra en el ledger,
una sola vez, la diferencia real − estimado como `realized_pnl`
(`fee-reconcile:<id>`). Si otro trade del mismo símbolo se superpone en la
ventana queda `AMBIGUOUS`; si las cantidades no cuadran, el trade duró más de 7
días o Binance rechaza la consulta (4xx) queda `MISMATCH`; en esos casos no
registra nada. Los trades cerrados antes del ajuste histórico quedan
`COVERED_BY_HISTORICAL_ADJUSTMENT`, porque ese ajuste ya absorbe su resultado
real. Un error de red, 429 o 5xx se reintenta en el ciclo siguiente. Corre
después de guardar el estado y con un presupuesto de 20 segundos por ciclo. No toca `trades.jsonl`, el estado ni el PnL diario que usa el límite
de pérdida, así que no cambia decisiones de trading y no requiere nueva
`bot_version`. La página Capital muestra los trades conciliados, el PnL estimado
contra el real y las comisiones reales. Aproximaciones: la comisión en BNB se
valúa al precio actual, y en LONG el resto sin vender queda como costo, como en
el estimado. Pendiente: que las estadísticas por trade usen el PnL conciliado.

---

## F-35 — El capital de Telegram ignora las monedas que quedan en Spot

- **Severidad:** Media · **Estado:** RESUELTO (limpieza de polvo en v1.17; monedas visibles en Telegram, mergeado)
- **Archivo:** página Capital de `trading/telegram_commands.py` y su origen en
  `bot_state.py`.
- **Origen:** misma investigación que F-33, 2026-12-03.

**Problema.** "Spot Real" muestra solo USDT (0,10). En la cuenta había ~7,36
USDT en 13 monedas (BTC ~3,05, NEAR ~1,46 y restos menores), así que el
"Total Real" (24,32) subestima el capital (~31,7). Son restos por debajo del
mínimo vendible que la auditoría de huérfanos ignora (umbral de 5 USDT) y que
el limpiador de polvo no convierte (`AUTO_CLEAN_DUST=False` por defecto).

**Corrección propuesta.** Mostrar el valor de las monedas Spot por separado
del USDT libre. Convertir o vender los restos es una orden real y requiere
aprobación del operador.

**Limpieza de polvo (aprobada por el operador el 2026-12-03).**
`AUTO_CLEAN_DUST` pasa a `True` y `DUST_CLEAN_DRY_RUN` a `False` por defecto:
los lunes (`DUST_CLEAN_DAY`) el ciclo convierte a BNB, un activo por hora, las
monedas de menos de 5 USDT. Nunca convierte USDT, USDC ni BNB, ni las monedas de
una posición LONG que el bot sigue. Un error transitorio (red, 429, 5xx) se
reintenta a la hora siguiente; solo los rechazos definitivos cierran la semana.
En simulación informa una vez y cierra la semana, en lugar de repetirse cada
hora. El `.env` puede desactivarla. Versión `v1.17-dust-cleaning`.

**Visibilidad en Telegram.** La observación en vivo de solo lectura
(`reconcile_capital_ledger.observe_capital`) calcula
`spot_untracked_coins_value`: el valor de mercado de las monedas Spot menos el
USDT, BNB, USDC y FDUSD y menos la cantidad de las posiciones LONG seguidas;
el BNB (comisiones y polvo convertido) se informa aparte. La página Capital
muestra "Con monedas Spot (mercado)" en Total y "Monedas fuera de posiciones" y
"BNB" en Spot, con una sola observación por página; si la observación está
incompleta muestra "No disponible", nunca 0. `spot_real`, que usa el rebalance,
no cambia. Cambio de UI, sin nueva `bot_version`. Limitación conocida: un activo
sin par USDT (por ejemplo, un token deslistado) vuelve incompleta toda la
observación y la página muestra "No disponible".

---

## F-36 — El aviso de cierre preventivo por BTC se repite y llega sin posiciones

- **Severidad:** Baja · **Estado:** RESUELTO (mergeado)
- **Archivo:** `trading/orchestration/cycle_runner.py` (`sync_preventive_telegram_alert`).
- **Origen:** reporte del operador, 2026-12-04: desde hace meses llegan varios
  "BTC −X % en 4h — cierre preventivo de LONGS" por día (01:00, 15:09 y 17:04
  el 2026-12-04), con los LONG pausados y ninguno abierto.

**Problema.** El aviso se deduplicaba por episodio, pero tenía dos fallas:
1. Se enviaba aunque no hubiera ninguna posición de esa dirección para cerrar.
2. El episodio se re-armaba en el primer ciclo en que BTC volvía por encima del
   umbral (−4 %). Con BTC oscilando alrededor de ese valor, cada cruce era un
   aviso nuevo.

**Corrección.** El aviso sale solo si hay posiciones abiertas de esa dirección,
e indica cuántas. Si no hay ninguna, el episodio no se consume. Una dirección se
re-arma recién cuando BTC se alejó 1,5 puntos del umbral (−2,5 % para LONG,
+2,5 % para SHORT). Sin dato de BTC (error de lectura) no se re-arma, y no se
cuentan las posiciones con recuperación Spot pendiente, que el cierre preventivo
saltea.

**Ajuste 2026-12-09 (pedido del operador; reemplaza la histéresis de 1,5 puntos).**
Con lo anterior desplegado, el 2026-12-09 llegaron dos avisos de SHORTS
(04:09 y 09:39), cada uno con 1 abierta. Sin acceso a los logs del VPS desde
la sesión, la causa queda sin confirmar: la explicación compatible con el
código es que el episodio terminó entremedio y abrió un SHORT nuevo. Más allá
de la causa, el operador pidió un aviso al cerrar y uno al terminar:
- El episodio termina cuando BTC vuelve dentro de la banda de pausa de
  entradas (|cambio 4h| < `BTC_MOMENTUM_PAUSE_PCT`, 2 %, en cualquier sentido),
  y se manda un único "Terminó el cierre preventivo".
- Mientras el episodio está activo, y una vez que Telegram y openclaw lo
  recibieron, no se reenvía nada. Mientras openclaw no lo haya recibido,
  conserva su reintento.
- Registrado: el inicio del episodio depende de que Telegram entregue. Con
  Telegram deshabilitado u offline, openclaw repite y no hay aviso de fin.
  Además, el aviso de fin se envía después de re-armar y no se reintenta si
  falla. El cierre preventivo en sí
no cambia: es solo la notificación, sin nueva `bot_version`.

---

## F-37 — Observación incompleta con SHORTs abiertos y falsos AMBIGUOUS en comisiones

- **Severidad:** Media · **Estado:** RESUELTO (mergeado)
- **Archivos:** `trading/reconcile_capital_ledger.py`, `trading/fee_reconciliation.py`.
- **Origen:** revisión de salud del 2026-12-11, con datos de producción.

**Problema 1.** `observe_capital` usa `/fapi/v2/account`, cuyas posiciones no
traen `markPrice`. Cualquier posición de Futures abierta generaba
`missing_futures_position_fields:<símbolo>:current_price` y marcaba toda la
observación como incompleta. Así, el estado contable quedaba en
`INCOMPLETE_DATA` y la lista de posiciones abiertas vacía, aunque hubiera
SHORTs. En producción lo provocaron NVDAUSDT y SKHYNIXUSDT, dos posiciones del
bot.

**Corrección 1.** Si falta `markPrice`, se deriva de `notional / positionAmt` y,
si tampoco hay `notional`, de `entryPrice + unrealizedProfit / positionAmt`. La
equity no cambia: ya se calculaba con `totalWalletBalance +
totalUnrealizedProfit`.

**Problema 2.** De 33 trades, 13 quedaron AMBIGUOUS, todos SHORT de Futures.
Todos chocaban con LONGs Spot de julio a noviembre que tienen apertura pero no
cierre en `trades.jsonl` (hueco previo a v1.16): un trade sin cierre se
consideraba abierto para siempre. Pero un LONG Spot y un SHORT de Futures salen
de endpoints distintos, así que sus fills no se mezclan.

**Corrección 2.**
- El solapamiento solo considera trades del mismo lado.
- Una apertura sin cierre de más de `MAX_WINDOW` (7 días) antes de la ventana se
  toma como un hueco del registro, no como una posición abierta.
- Las filas AMBIGUOUS con el motivo anterior se reintentan una vez, solo si el
  trade sigue dentro de `LOOKBACK` (30 días): se agrega una fila nueva y no se
  reescribe nada. Es el flujo normal de conciliación aprobado el 2026-12-03, no
  un backfill.
- `summary()` usa la última fila de cada trade.
- Un precio derivado ≤ 0 o no finito deja la observación incompleta.
- Los LONGs sin cierre no se tocan, porque son datos históricos.
- Estado posterior: el 2026-12-11 el operador aplicó el ajuste histórico de
  F-33 (`historical-pnl-adjustment-pre-v1.16`, −20,996 USDT, sin posiciones
  abiertas). La contabilidad quedó `ALIGNED`.
- Registrado (preexistente): el bootstrap del capital inicial compara las
  posiciones con sus precios, así que con posiciones abiertas puede fallar con
  `observation_changed`. En producción no aplica, porque el capital inicial ya
  existe. Solo cambia la
contabilidad; el trading no, así que no hace falta nueva `bot_version`.

---

## F-38 — Ningún SHORT tenía stop loss nativo en Binance

- **Severidad:** Alta · **Estado:** RESUELTO (`v1.18-native-algo-stops`, mergeado)
- **Archivos:** nuevo `trading/futures_stops.py`; `shorts.py`, `futures_close.py`,
  `sl_guardian.py`, `preventive_futures_close.py`,
  `orchestration/position_lifecycle.py`, `futures_residuals.py`,
  `futures_recovery.py`, `futures_reconciliation.py`.
- **Origen:** revisión de rentabilidad del 2026-12-16. En el journal desde el
  2026-12-03, las 60 aperturas de SHORT dicen "guardian software" y ninguna
  "STOP_MARKET nativo". El 2026-12-11, NVDA y SKHYNIX tenían solo la orden LIMIT
  del TP.

**Problema.** Desde el 2025-12-09, Binance USD-M Futures atiende las órdenes
condicionales (STOP_MARKET, etc.) solo en la Algo Order API
(`/fapi/v1/algoOrder`, `algoType=CONDITIONAL`, `triggerPrice`). En
`/fapi/v1/order` las rechaza con -4120. El bot trataba -4120 como "no
soportado" y seguía sin avisar. Todas las posiciones dependían del Guardian
software:
- corre una vez por minuto;
- cierra a mercado después del cruce: de los 14 stops desde el 3/12, 10 los
  cerró el Guardian, con −0,18 de media;
- si el VPS o el timer caen, la posición queda sin stop.

La referencia se verificó con las librerías python-binance 1.0.38 y ccxt
4.5.97, porque la documentación de Binance no es accesible desde la sesión.

**Corrección.**
- El SL nativo se coloca como STOP_MARKET condicional (`reduceOnly`,
  `CONTRACT_PRICE`) y se guarda como `algo:<algoId>`.
- Estado, fill, cancelación y reemplazo (trailing, breakeven y recreación tras
  un parcial) usan los endpoints algo. Los ids numéricos de posiciones
  anteriores siguen por el camino viejo.
- Antes de poner un stop y después de un cierre confirmado, se cancelan los
  stops algo reduce-only que hayan quedado en el símbolo (evita F-19 con
  órdenes que no aparecen en `openOrders`).
- El Guardian sigue como respaldo, sin cambios.
- Si Binance rechaza el stop algo, la posición queda con el Guardian y se avisa,
  como antes.
- Niveles de SL/TP, estrategia y sizing: sin cambios.

**Revisión del PR.** Se corrigieron cuatro caminos que no veían los stops algo:
- el cierre de un residual chico y el cierre de recovery ahora cancelan el stop
  algo y barren los que queden;
- la recreación de protección conserva un stop algo que sigue vivo (o cuyo
  estado no se puede leer) en lugar de barrerlo y arriesgar quedarse sin stop;
- un SHORT encontrado plano con su stop nativo ejecutado se registra como
  `closed_sl` al precio real del fill, no clasificado por el precio actual;
- la reconciliación cuenta un stop algo reduce-only como protección, así que
  una posición con solo el stop nativo no se marca "sin protección" ni bloquea
  entradas.

**Verificación en producción (2026-12-29).** 41 aperturas con stop nativo, sin
errores al colocarlo ni al moverlo. Las 12 salidas por stop que encontró el
Guardian después del deploy las había ejecutado Binance.

## F-39 — Los stops de Binance se registraban como cierres del Guardian

- **Severidad:** Baja · **Estado:** RESUELTO
- **Archivos:** `sl_guardian.py`, `analytics_engine.py`.

**Problema.** El Guardian registraba `GUARDIAN_SL` tanto si cerraba él como si
encontraba el stop nativo ya ejecutado. Además, las estadísticas no conocían esa
etiqueta y la contaban en "Otros".

**Corrección.** El stop ejecutado por Binance se registra como `SL`, igual que
en el ciclo; `GUARDIAN_SL` queda solo para cierres del Guardian. Las estadísticas
cuentan ambos como SL; los totales guardados por motivo de salida se recalculan
desde `trades.jsonl` en el próximo cierre. No se reescribe el histórico: las filas anteriores al
cambio conservan `GUARDIAN_SL`.

---

## F-40 — El resto de un SHORT cerrado con su parcial no se registraba

- **Severidad:** Media · **Estado:** RESUELTO para cierres nuevos (`v1.19-short-only-capital`)
- **Archivos:** `orchestration/position_lifecycle.py`, `orchestration/cycle_runner.py`.

**Problema.** Tras un parcial, si lo que queda vale 3 USDT o menos, el bot lo
cierra en el mismo ciclo. El ciclo salteaba después toda la gestión de esa
posición: no había cierre base en `trades.jsonl`, ni PnL en el estado ni en el
ledger, ni aviso. Caso confirmado: `short_KORUUSDT_1798413210` (2026-12-27 23:53Z).

**Corrección.** Ese cierre pasa por `handle_close` con el precio y la cantidad
reales de la orden (o el precio actual si no se puede leer) y motivo
`PARTIAL_TP`. No cuenta como stop. Si la posición ya estaba cerrada, sigue la
gestión normal, que la confirma y la registra. El histórico no se reescribe.

---

## Observaciones de estrategia

Solo se informan. Cambiarlas es conductual y requiere nueva `bot_version`.

- **S-01 — Volumen de la vela en curso** (`market.py:519`, `market.py:732`).
  `vol_ratio` usa `vols[-1]`, la vela de 1h todavía abierta. Al inicio de cada
  hora el volumen parcial es bajo y casi todo se descarta por `< 0.5`, lo que
  sesga las entradas hacia el final de la hora.
  **Resuelto** (aprobado por el operador el 2026-12-03): se usa la última vela
  cerrada y el promedio de velas cerradas; el umbral no cambia. Versión
  `v1.14-closed-candle-volume`.
- **S-02 — ATR expansión** (`market.py:529`, `market.py:754`). `atr_7d_avg`
  divide el mismo ATR actual por los últimos 7 cierres horarios, así que
  ≈ `atr_pct` y la condición `> 2×` casi nunca se cumple.
  **Sin cambios** (2026-12-03; recomendación del agente, el operador aprobó solo S-01): activarlo sumaría puntaje en picos de
  volatilidad y aflojaría el riesgo sin evidencia; queda como está.
- **S-03 — Bonus horario inalcanzable** (`market.py:507`, `market.py:721`).
  `hour_penalty` nunca es negativo (se aplica `max(0, …)`).
  **Sin cambios** (2026-12-03; recomendación del agente, el operador aprobó solo S-01): activarlo bajaría el puntaje mínimo en
  ciertos horarios sin evidencia de que rindan mejor; queda como está.
- **S-04 — `MAX_OPEN_POSITIONS = 3`** (`cycle_runner.py:283`). Solo imprime un
  mensaje. El máximo real es hasta 3 longs más 4 shorts según capital.
  **Resuelto** (aprobado por el operador el 2026-12-03): `config.MAX_OPEN_POSITIONS = 3`
  bloquea entradas nuevas, contando las posiciones tras los cierres del ciclo y
  tras un LONG nuevo. Versión `v1.12-approved-risk-guards` (capability `approved-risk-guards-v1`).
- **S-05 — Los LONG Spot pierden en neto** (evidencia en F-34). Desde el
  2026-07-20 los LONG perdieron entre 9 y 24 USDT netos según Binance, mientras
  el registro del bot los mostraba en +13,39; los SHORT quedan cerca de cero.
  **Resuelto** (aprobado por el operador el 2026-12-03: "pausá longs"): el ciclo
  no abre LONG nuevos (`config.LONG_ENTRIES_PAUSED`). Cuando el ciclo igual
  habría escaneado LONG (hay cupo de LONG por capital Spot y ninguna otra
  pausa), registra la mejor señal como rechazada con su puntaje, también en el
  snapshot de decisiones, para medir lo que se evitó. Sin capital en Spot no hay
  escaneo ni registro. Las
  posiciones LONG abiertas se siguen gestionando; rebalance, SHORT, scoring,
  sizing y TP/SL no cambian. Reanudar requiere una nueva `bot_version`. Versión
  `v1.15-long-entry-pause` (capability `long-entry-pause-v1`).
- **S-06 — Capital inactivo en Spot con LONG pausados.** Desde S-05 el rebalance
  seguía moviendo 100% a Spot en bullish y 50% en neutral. En el VPS, del
  2026-12-27 al 2026-12-30: 80 transferencias (28 cambios de sentido en 5 minutos
  o menos). En 48 h, 149 SHORT rechazados por tamaño mínimo (39 episodios), la
  mayoría apenas debajo de 5 USDT; no se verificó el régimen de cada rechazo. SHORT
  cerrados desde el 2026-12-03 21:00Z por régimen de apertura: bearish 92, +1,19 USDT,
  PF 1,25; neutral 6, −0,27 USDT, PF 0,10 (muestra muy chica).
  **Resuelto** (aprobado por el operador el 2026-12-30): mientras los LONG estén
  pausados, `config.short_only_operation()` deja 100% del capital en Futures en
  todo régimen y solo se abren SHORT con BTC bearish. El mejor candidato en
  neutral se registra como rechazado para medir la decisión. Ambas reglas
  terminan al reanudar los LONG. Versión `v1.19-short-only-capital`
  (capability `short-only-capital-v1`).

## Historial de correcciones

| Fecha | IDs | PR/commit | Resumen |
|---|---|---|---|
| 2026-12-01 | F-01, F-02 | [PR #1](https://github.com/matias98vega/BinanceBot/pull/1) | Guardian SHORT: alerta codificable y cierre fallido no borra posición ni protecciones |
| 2026-12-01 | — | [PR #2](https://github.com/matias98vega/BinanceBot/pull/2), [PR #3](https://github.com/matias98vega/BinanceBot/pull/3) | Trabajo de Codex que estaba solo en el VPS, rescatado e integrado |
| 2026-12-01 | F-12 (mitigación) | [PR #4](https://github.com/matias98vega/BinanceBot/pull/4) | Deploy automático que espera a no tener posiciones abiertas |
| 2026-12-01 | F-19, F-20 | [PR #5](https://github.com/matias98vega/BinanceBot/pull/5) | Cierres SHORT del ciclo confirmados, SL nativo huérfano cancelado e id de SL preservado |
| 2026-12-03 | F-03 | [PR #6](https://github.com/matias98vega/BinanceBot/pull/6) | Entradas idempotentes por client id y sin reenvío HTTP de órdenes ni transferencias |
| 2026-12-03 | F-24 | [PR #7](https://github.com/matias98vega/BinanceBot/pull/7) | Parcial LONG con comisión en el activo base: reconciliación correcta en vez de bloqueo sin protección |
| 2026-12-03 | F-12 (mitigación) | [PR #7](https://github.com/matias98vega/BinanceBot/pull/7) | Vaciado de entradas mientras un deploy espera cero exposición |
| 2026-12-03 | F-24 (posición) | acción del operador | Cierre autorizado de `long_BNBUSDT_1796142975` (0.017 BNB a 563.49, +0.0646 USDT netos) |
| 2026-12-03 | F-04, F-05, F-06, F-07, F-08 | [PR #9](https://github.com/matias98vega/BinanceBot/pull/9) | Gestión en pausa, guardado inmediato y atómico, Guardian LONG con saldo desconocido, sin operar sin contexto BTC |
| 2026-12-03 | F-09, F-11 | [PR #10](https://github.com/matias98vega/BinanceBot/pull/10) | Lock de proceso permanente (sin carrera bot/Guardian) y tests sin acceso a Binance real |
| 2026-12-03 | F-26, F-11 (proxy) | [PR #11](https://github.com/matias98vega/BinanceBot/pull/11) | LONG re-protegido si su OCO termina sin ejecutarse, y guard offline sin túnel por proxy local |
| 2026-12-03 | F-12 (mitigación) | [PR #12](https://github.com/matias98vega/BinanceBot/pull/12) | El auto-deploy limpia compilaciones interrumpidas (OOM) y reintenta en vez de fallar para siempre |
| 2026-12-03 | F-12 (mitigación) | [PR #13](https://github.com/matias98vega/BinanceBot/pull/13) | La auditoría de datos del deploy deja de cargar el histórico en memoria (OOM en el VPS) |
| 2026-12-03 | F-23, F-22, F-21, F-15 | [PR #14](https://github.com/matias98vega/BinanceBot/pull/14) | OCO de protección idempotente, cierre SHORT con tamaño real, alertas por episodio y PnL real del SL nativo |
| 2026-12-03 | F-13, F-16, F-17, F-18, F-25, F-27 | [PR #15](https://github.com/matias98vega/BinanceBot/pull/15) | Tests aislados y sin esperas reales, docs de versión, mojibake, blacklist atómica, razón `DEPLOY_DRAIN` y guard de residuals |
| 2026-12-03 | F-10, F-14, S-04 | [PR #16](https://github.com/matias98vega/BinanceBot/pull/16) (v1.12) | Aprobados por el operador: blacklist por 3 SL persistente, reglas de riesgo del ciclo en el Guardian y límite total de 3 posiciones |
| 2026-12-03 | F-12, F-28, F-29, F-21 (openclaw) | [PR #17](https://github.com/matias98vega/BinanceBot/pull/17) (v1.13) | Deploy solo con exposición cero como política; PnL de cierres SHORT previos; OCO con resultado desconocido y saldo bloqueado; alertas repetidas fuera de openclaw |
| 2026-12-03 | S-01 (aprobado), F-30; S-02/S-03 sin cambios | [PR #18](https://github.com/matias98vega/BinanceBot/pull/18) (v1.14) | Filtro de volumen con vela cerrada; huérfanos con OCO de resultado desconocido quedan registrados para adopción |
| 2026-12-03 | F-31 (seguimiento), F-32 | [PR #20](https://github.com/matias98vega/BinanceBot/pull/20) | Limpieza de `/var/tmp` del deploy y appends JSONL seguros ante ENOSPC; `e89374c` desplegado (v1.14) y automatizador reinstalado a las 20:43Z |
| 2026-12-03 | S-05 (aprobado); F-33, F-34, F-35 abiertos | PR (v1.15) | Pausa de entradas LONG; registro de la investigación contable con evidencia de Binance |
| 2026-12-03 | F-33, F-34 (cierres nuevos) | PR (v1.16) | PnL neto de comisiones en todas las rutas de cierre; costo completo de la entrada LONG; cada cierre se registra en el ledger de capital |
| 2026-12-03 | F-33 (ajuste histórico), F-35 (parcial) | PR (v1.17) | Limpieza semanal de polvo activada; script de un solo uso para registrar el resultado histórico en el ledger (aprobado por el operador) |
| 2026-12-03 | F-35 | PR | La página Capital de Telegram muestra el valor de las monedas Spot fuera de posiciones y el total con ellas |
| 2026-12-03 | F-33, F-34 (comisiones reales) | PR | Conciliación de cada trade cerrado con sus ejecuciones en Binance; la diferencia con el estimado se registra en el ledger |
| 2026-12-03 | F-33 (funding) | PR | El funding de Futures se registra en el ledger de capital una vez por hora |
| 2026-12-03 | Incidente deploy `8086352` | PR | `UnboundLocalError` de `logging` en `CycleRunner.run` y consulta de funding con inicio futuro; deploy revertido automáticamente |
| 2026-12-04 | F-36 | PR | Aviso de cierre preventivo por BTC solo con posiciones abiertas y con histéresis de 1,5 puntos |
| 2026-12-09 | F-36 (ajuste) | PR | Aviso de cierre preventivo una vez al cerrar y una al terminar (banda de pausa ±2 %); sin repeticiones en openclaw |
| 2026-12-11 | F-37 | PR | `markPrice` derivado en la observación de capital; AMBIGUOUS solo contra trades del mismo lado, con reintento único de los anteriores |
| 2026-12-11 | Auto-deploy | PR | Aviso de deploy completado/fallido con reintento; los commits solo de documentación no se despliegan (requiere reinstalar con sudo) |
| 2026-12-16 | F-38 | PR | SL nativo de SHORT vía Algo Order API (`v1.18-native-algo-stops`) |
| 2026-12-29 | F-39 | PR | Etiqueta `SL` para el stop nativo; `GUARDIAN_SL` cuenta como SL en las estadísticas |
| 2026-12-30 | S-06 (aprobado), F-40 | PR (v1.19) | Capital en Futures y SHORT solo con BTC bearish mientras los LONG estén pausados; el resto cerrado con el parcial se registra |
