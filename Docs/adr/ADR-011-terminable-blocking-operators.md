# ADR-011: operadores bloqueantes terminables

- Estado: aceptado
- Fecha: 2026-08-10
- Depende de: ADR-008 y ADR-010

## Contexto

Los operadores `blocking=true` se ejecutaban con `asyncio.to_thread`. Un
`wait_for` o una cancelación del awaitable no detiene el hilo subyacente; el
pipeline podía marcar el stage como fallido mientras el operador seguía
escribiendo archivos o consumiendo CPU. Un reintento podía entonces solaparse
con ese trabajo huérfano.

## Decisión

`OperatorSpec` incorpora `process_isolated`, opcional y falso por defecto. Los
operadores que necesitan cancelación dura se ejecutan en un proceso hijo creado
con `multiprocessing` en modo `spawn`. El proceso padre conserva el lease, la
autoridad sobre artefactos y toda escritura durable.

Ante timeout, cancelación o pérdida de ownership, el padre termina el hijo,
espera su salida y registra el resultado durable antes de permitir un retry.
Los resultados que cruzan el límite de proceso son descriptores portables; el
padre vuelve a validar rutas y artefactos dentro del workspace.

La marca se aplica inicialmente a los operadores bloqueantes de `apparel-v1`:
review board, delivery, master, OpenRaster y roundtrip. El resto conserva la
semántica cooperativa existente.

## Invariantes y límites

- Un proceso hijo nunca posee ni renueva leases.
- Un timeout duro persiste `hard_cancel=true` y no deja vivo el worker.
- Una cancelación persiste `retry_class=cancelled` y `safe_to_retry=false`.
- No se ejecutó GPU ni ComfyUI real para validar este corte; las pruebas usan
  un operador determinista que duerme.
- Los operadores aislados deben aceptar inputs serializables y no depender de
  estado mutable exclusivo del proceso padre.
