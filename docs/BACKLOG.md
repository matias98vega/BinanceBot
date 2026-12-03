# Backlog

Este backlog agrupa trabajo pendiente. No implica autorizacion para modificar estrategia ni comportamiento live.

## Bugs

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Revisar comportamiento con balances dust no vendibles | Media | Media | Evitar ruido de recovery pendiente imposible de vender |

## Hardening

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Formalizar releases historicos por fix con rangos temporales precisos | Alta | Media | Permitir excluir o marcar datos segun capacidades/bugs de cada version |
| Implementar modo write auditable en `repair_data_quality.py` con backup/checksum | Alta | Alta | Sanear deuda historica sin perder trazabilidad |
| Revisar plan dry-run `trade-gap` para `short_WLDUSDT_1782763085` en VPS antes de cualquier reparacion | Alta | Media | Resolver deuda historica sin fabricar eventos de apertura |
| Ampliar cobertura de Decision Timeline | Media | Media | Registrar filtros finos y motivos adicionales sin depender de journalctl |
| Implementar PaperBinanceClient | Media | Alta | Simular ordenes sin riesgo operativo |
| Implementar ShadowBinanceClient | Media | Alta | Comparar comportamiento alternativo sin afectar live |
| Polling de balance post-fill para Long Spot | Media | Media | Reducir carreras tras compra Spot |
| Auditoria de permisos API en setup | Media | Baja | Detectar claves sin permisos adecuados |
| Playbooks de recuperacion manual | Media | Baja | Reducir improvisacion ante fallos |
| Rotacion de `data/history/*.jsonl` | Media | Baja | Evitar crecimiento indefinido de memoria historica |
| Validacion periodica de consistencia `stats.json` vs JSONL | Media | Baja | Detectar indices stale o corruptos |
| Validacion de freshness de `insights.json` vs `stats.json` | Media | Baja | Evitar conclusiones derivadas de estadisticas stale |
| Enriquecer Trade Inspector con mas motivos de filtros | Media | Media | Explicar mejor rechazos y cambios relevantes |
| Validar fallback Guardian tras rechazo de SL nativo | Media | Media | Confirmar proteccion software antes de clasificar alertas |
| Validar completitud del Feature Store | Media | Media | Medir campos faltantes antes de usarlo en aprendizaje |
| Retirar `auto_loop.py` legacy junto con las tablas de `ops/deploy_spot_safety.py` que lo referencian | Baja | Media | Código muerto: verificado 2026-12-03 en el VPS que no está en cron (usuario ni root), systemd ni procesos, y su estado `/root/.openclaw/...` no existe. Borrarlo exige tocar los hashes y tests del chequeo legacy que corre en cada deploy y `trading/test_quantity_integrity.py`, que lo lee |

## UI

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Vista compacta de timeline en dashboard | Alta | Media | Diagnostico rapido |
| Vista compacta de insights en dashboard | Media | Media | Mostrar conclusiones sin depender de Telegram |
| Vista visual de Trade Inspector | Media | Media | Auditar un trade completo desde navegador |
| Vista de capacidad real por wallet | Alta | Baja | Entender slots disponibles |
| Separar paneles de capital, riesgo y sistema | Media | Media | Lectura mas clara |
| Filtros por simbolo/direccion/regimen | Media | Media | Analisis mas util |

## Telegram

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Paginacion y filtros avanzados para `/timeline` | Media | Media | Navegar historiales largos desde celular |
| Filtros avanzados para `/insights` | Media | Baja | Consultar conclusiones por categoria |
| Seleccion interactiva avanzada de Trade Inspector | Media | Media | Elegir trades desde Telegram sin escribir ids |
| Notificaciones de recovery/critical mas claras | Alta | Baja | Mejor respuesta operativa |
| Paginacion avanzada de rankings estadisticos Telegram | Media | Media | Navegar historiales largos sin mensajes extensos |
| Healthcheck resumido periodico configurable | Media | Media | Detectar degradacion sin revisar manualmente |
| Comandos de diagnostico no mutantes | Media | Media | Investigar sin tocar estado ni ordenes |

## Dashboard

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| UI visual para `/api/timeline` | Media | Media | Exponer eventos cronologicos en el dashboard web |
| UI visual para `/api/insights` | Media | Media | Exponer conclusiones generadas por el Insights Engine |
| UI visual para `/api/trade/<id>` | Media | Media | Navegar timeline, capital y protecciones de un trade |
| Graficos PnL por dia/simbolo/direccion | Media | Media | Mejor analisis de performance |
| Tabla de rechazos frecuentes | Media | Media | Detectar filtros dominantes |
| Panel de freshness de archivos | Media | Baja | Identificar observabilidad stale |

## Estadisticas

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Win rate y profit factor por regimen | Alta | Media | Medir si el contexto BTC agrega valor |
| Drawdown diario/semanal | Alta | Baja | Medir riesgo acumulado |
| Drawdown detallado intradia con curva de equity completa | Media | Media | Mejor lectura de riesgo temporal |
| Distribucion de tiempo en posicion | Media | Baja | Evaluar stale exits |
| Analisis de SL/TP distance vs resultado | Media | Media | Entender sensibilidad de salidas |
| Insights por periodo con muestras minimas configurables | Media | Baja | Reducir falsos positivos en alertas |

## Machine Learning Futuro

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Dataset tabular desde analytics/snapshots | Media | Media | Base para investigacion offline |
| Export tabular desde Feature Store | Media | Media | Preparar Shadow Mode, Replay y Auto Optimizer |
| Migracion futura de JSONL historico a SQLite | Media | Media | Consultas mas rapidas sin cambiar el contrato de escritura |
| Modelo offline de probabilidad TP/SL | Baja | Alta | Evaluar senal predictiva |
| Feature importance de indicadores | Media | Media | Priorizar filtros utiles |
| Deteccion de outliers de simbolo | Media | Media | Alertar condiciones anormales |

## Adaptacion Dinamica

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Ajustes por regimen solo en simulacion | Media | Alta | Evitar cambios live sin evidencia |
| Cooldown dinamico por simbolo | Baja | Media | Ajustar proteccion a comportamiento historico |
| Risk budget por drawdown reciente | Media | Alta | Gestion de riesgo mas profesional |
| Shadow Mode sobre Feature Store | Media | Alta | Evaluar cambios sin tocar decisiones live |
| Auto Optimizer offline | Baja | Alta | Sugerir parametros futuros usando evidencia historica |

## Testing

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Tests de Telegram pages | Media | Media | Evitar regresiones UX |
| Tests dashboard APIs | Media | Baja | Mantener contrato read-only |
| Tests de rotacion JSONL | Media | Baja | Evitar crecimiento sin control |
| Tests de migracion JSONL a SQLite | Baja | Media | Preparar evolucion de storage |

## Performance

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Cache local de klines por ciclo | Media | Media | Menos llamadas Binance |
| Metricas de latencia por endpoint | Media | Media | Diagnosticar red/rate limits |
| Reducir scans redundantes | Baja | Media | Ciclos mas rapidos |

## Refactor

| Item | Prioridad | Complejidad | Impacto esperado |
|---|---|---:|---|
| Extraer orquestacion de entradas de `cycle_runner.py` | Media | Alta | Separar seleccion/apertura de la coordinacion del ciclo |
| Abstraer persistencia de estado | Media | Media | Migraciones mas seguras |
| Unificar nombres de campos de posicion | Alta | Media | Menos bugs por claves inconsistentes |

## Hecho (verificado 2026-12-03)

Ítems que figuraban arriba y ya están implementados en el código. Se retiraron
de las tablas activas para que el backlog refleje solo trabajo pendiente.

| Item | Evidencia |
|---|---|
| Auditar cierre preventivo BTC para confirmar orden real antes de remover posicion | `preventive_spot_close.attempt_preventive_long_spot_close` y `preventive_futures_close.attempt_preventive_short_close` solo piden borrar el estado local con `confirmed_close` (fill atribuible del exchange); tests en `test_preventive_spot_close.py` y `test_preventive_futures_close.py` |
| Revisar usos legacy de `oco_id` vs `oco_order_list_id` | El flujo usa solo `oco_order_list_id`; un `oco_id` legacy sin id canónico no se trata como protección válida y devuelve `LEGACY_OCO_IDENTIFIER` (`preventive_spot_close.py`, `version_history.py`) |
| Reconciliar `state.json` contra exchange antes de operar | Spot: `CycleRunner.run` llama a `audit_orphans` (que primero corre `reconcile_stale_spot_positions`) antes de gestionar posiciones y abrir entradas. Futures: `futures_reconciliation` corre al final del ciclo, después de las entradas, y una posición sin protección deja `futures_entries_blocked`, que bloquea los SHORT desde el ciclo siguiente (ver también F-05, F-29 y F-30 en `AUDIT_FINDINGS.md`) |
| Implementar FakeBinanceClient | `trading/testing/fake_binance_client.py` y `fake_exchange_state.py`; tests en `test_fake_binance_client.py` |
| Implementar ReplayBinanceClient | `trading/testing/replay_client.py` (`ReplayClient`), tapes y fixtures sanitizados en `trading/testing/`; tests en `test_replay_client.py` y `test_replay_end_to_end.py` |
| Tests de cierre preventivo BTC | `test_preventive_spot_close.py`, `test_preventive_futures_close.py` |
| Tests de state-vs-exchange reconciliation | `test_spot_position_reconciliation.py`, `test_futures_reconciliation.py`, `test_residuals_reconciliation.py` |
