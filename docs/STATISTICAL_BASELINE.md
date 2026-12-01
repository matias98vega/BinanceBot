# Reproducible statistical baseline

Run with `.venv/bin/python trading/run_statistical_baseline.py`. The tool is offline and read-only unless `--output PATH` is supplied.

The sample unit is one closed base `trade_id` classified `TRUSTED` by the ML dataset audit. Open, PARTIAL, EXCLUDED and partial close events are not samples. Bot version belongs to the opening.

Dependency groups use connected position overlap plus a one-hour UTC opening window and remain intact across chronological train/validation/final-test boundaries. The initial target is 60/20/20, adjusted to group boundaries.

Models are majority class, train prior, side, regime, side x regime, regularized logistic regression and a depth-two tree. Preprocessing is learned on train only. Labels, closing facts, identifiers and post-trade analytics are forbidden.

Stability reports PSI with train-derived bins, KS and unseen categories. Evaluation includes classification, calibration and economic retention metrics. All conclusions are exploratory, non-causal and disconnected from live trading.

## Evaluación temporal por versión

El campo aditivo `version_aware_evaluation` y el artefacto opcional
`version_aware_evaluation.json` evalúan reglas fijas de mayoría, prior,
lado, régimen y lado×régimen por `bot_version` de apertura. Cada cohorte usa
únicamente cierres `TRUSTED`, grupos de dependencia completos y un split
cronológico train/validation/test. Las reglas se ajustan con train; validation
elige una regla y test se informa una sola vez como evidencia exploratoria.

Un grupo que contiene más de una versión se cuenta y excluye del análisis por
cohorte; nunca se parte para aumentar la muestra. Por defecto se requieren al
menos 60/25/25 trades y dos grupos independientes por partición. Falta de muestra,
split inviable, cruce de grupos o una clase ausente producen un estado explícito
sin métricas de selección. El bootstrap del test remuestrea grupos, no trades
individuales. Las ventanas de distintas versiones no son pareadas ni
comparables causalmente: `NO_CROSS_VERSION_WINNER_CLAIM`.

El piso de muestra por cohorte es fijo e independiente de los mínimos ajustables
del CLI: train/validation/test requieren respectivamente 60/25/25 trades,
30/20/20 grupos de dependencia distintos y por lo menos 10 victorias y
10 derrotas en cada partición. `sample_policy` informa `MEETS_SAMPLE_FLOOR`,
`BELOW_SAMPLE_FLOOR` con razones por partición, o `NOT_ASSESSED` si el split no
se pudo evaluar. Este piso es una condición mínima de lectura del informe,
no una prueba de significancia, estabilidad, mejora económica, aptitud para
shadow ni autorización de cambios live. Reducir `--min-*` puede habilitar un
cálculo exploratorio, pero no relaja este piso.

El campo global `ready_for_xgboost_experiment` conserva su semántica anterior;
no certifica las cohortes individuales ni habilita shadow o trading live.
El informe por versión tiene un `fingerprint` propio que incorpora la evidencia
utilizada, el fingerprint del dataset de origen cuando existe, los mínimos,
la semilla y el conjunto fijo de reglas. El fingerprint global anterior no
cambia: dos ejecuciones con umbrales distintos pueden compartirlo, pero ya no
comparten la identidad del informe por versión.

Snapshot local del 2026-11-05, sin salida persistida: 867 cierres `TRUSTED`,
255 grupos y un grupo mixto de tres trades. v1.5 (240) y v1.7 (221) admiten
evaluación exploratoria; v1.3 (175) no consigue el split mínimo tras excluir
el grupo mixto; las demás cohortes son demasiado pequeñas. El baseline global
mantiene `stable_out_of_sample_signal=false`. Estas cifras son una observación
del dataset en esa fecha, no un criterio de activación live ni una promesa de
que la muestra futura mantenga la misma composición.
Con el piso de muestra fijado después de esa observación, ni v1.5 ni v1.7
alcanzan 20 grupos distintos en test; v1.7 tampoco los alcanza en
validation. Sus métricas permanecen exploratorias.

### Estabilidad temporal dentro de una versión

Para evaluar estabilidad se necesitan al menos dos ventanas de test futuras y
distintas dentro de la misma cohorte, con grupos de dependencia completos y sin
usar versiones ajenas. Aplicando el piso anterior a una primera partición y a
dos ventanas consecutivas de test, hacen falta como condición necesaria 30
grupos de train + 20 de validation + 20 por cada test = 90 grupos distintos.
Llegar a 90 no basta por sí solo: también deben cumplirse los mínimos de trades
y de ambas clases en cada partición. El walk-forward global agrupa versiones y
por eso sus pliegues no sustituyen esta evaluación dentro de una cohorte.

En el snapshot offline del 2026-11-05 (dataset fingerprint
`24eea3f35c0dc8f1005c47422f0d58bb18a077c437066b8086bb56dc73b8ff2d`),
v1.5 tiene 81 grupos elegibles y v1.7 tiene 75; las demás cohortes tienen
menos. El resultado de estabilidad temporal por cohorte es **no evaluable por
muestra insuficiente**, no estable ni inestable. Repetir la evaluación sólo
cuando una cohorte alcance el mínimo necesario, manteniendo el mismo criterio
antes de mirar sus métricas futuras.

```bash
.venv/bin/python trading/run_statistical_baseline.py --json
.venv/bin/python trading/run_statistical_baseline.py --walk-forward
.venv/bin/python trading/run_statistical_baseline.py --output /tmp/binancebot_statistical_baseline
```

XGBoost and live scoring remain outside this tool. `XGBOOST_EXPERIMENT.md` reuses this exact split without mutating it.

Baseline and XGBoost must not be repeated for schema v2 until the readiness gate in `FEATURE_REGISTRY.md` passes.
