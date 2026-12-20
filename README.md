# Monitor del agente A2A de PuntoSeguro

Comprueba desde fuera de la infraestructura de PuntoSeguro que el agente publicado en
`https://app.puntoseguro.com` sigue funcionando como dice su tarjeta. Solo lee y pide precios de prueba con un
perfil ficticio y fijo: no crea solicitudes ni envía datos de personas.

Se identifica con el User-Agent `puntoseguro-monitor/1.0` y `metadata.client = "puntoseguro-monitor"`.

## Qué comprueba

| Cada | Comprobación | Qué mira |
|---|---|---|
| 5 min | `tarjeta_app` | 200, JSON, 5 skills, `ETag`, 304 con `If-None-Match`, no sale de la caché de LiteSpeed |
| 5 min | `tarjeta_www` | La tarjeta de www es igual a la de app salvo las firmas; las de www (pueden ser de otro arranque de Node) firman con las mismas claves, todas en el JWKS, y validan sobre el JSON de www. Un 403 de la protección anti-robot de Imunify en www se anota como «omitida» y no avisa (app está excluida de esa protección) |
| 5 min | `jwks` | Hay firmas, el `jku` es del mismo origen y cada `kid` está en el JWKS |
| 5 min | `firma_jcs` | Al menos una firma ES256 válida sobre el JSON servido sin `signatures` (JCS) |
| 5 min | `firma_sdk` | Firma válida con el SDK oficial (`a2a-sdk`) |
| 5 min | `version` | Misma versión en tarjeta, extensión de esquemas e índice de esquemas |
| 5 min | `esquemas` | Índice y 10 esquemas: 200, JSON Schema válido, `$id` correcto, sin caché |
| 5 min | `auth_md` | `auth.md` responde y menciona la versión vigente |
| 15 min | `skill_*` | Una skill por turno (las 5 en 75 minutos): responde en español, valida contra su esquema de salida, fechas y origen de precios coherentes, cabeceras de límite. El detalle se pide con `quote_id`, sin fecha de nacimiento |
| 1 día | `errores_protocolo` | Tarea inexistente, streaming, avisos push, tarjeta ampliada y versión no admitida devuelven su código |
| 1 día | `dir_doubleagent` | Sigue listado (`live`) y con firma válida |
| 1 día | `dir_a2aregistry` | La ficha muestra la versión vigente (avisa si lleva 24 horas desactualizada) |
| 1 día | `catalogo` | `ai-catalog.json` y `ard.json` de www son iguales, con entradas A2A (apuntando a la tarjeta de app) y MCP, y la A2A enlaza las fichas de A2A Registry y Double Agent |
| 1 día | `robots_app` | `robots.txt` de app tiene un grupo para DoubleAgentBot que le deja leer la tarjeta y no le bloquea |
| 1 día | `version_mcp` | La tarjeta MCP de www (`serverInfo.version`, sale de `PS_AD_MCP_VERSION` del plugin) dice la misma versión que la tarjeta A2A |

## Cuándo avisa

- Escribe en Slack solo cuando algo **se rompe** o **se arregla**. Mientras todo va bien, nada.
- Un fallo se repite a los 20 segundos dentro de la misma ejecución; si a la segunda va bien, no cuenta.
- Avisa cuando una comprobación falla en **dos ejecuciones seguidas**.
- Si sigue rota, un recordatorio cada 24 horas.
- Una skill que falla no espera a su turno: se repite en la siguiente ejecución.

El horario de GitHub Actions no es fiable (el 15-16/12/2026 hizo una sola ejecución en 18 horas). Desde el 16/12 lo
lanza cada 5 minutos una tarea de cron-job.org (cuenta de Juan) con `workflow_dispatch`; el horario de GitHub queda como
respaldo. Un fallo de tarjeta o firmas se avisa en 10 a 15 minutos, y el de una skill en menos de 2 horas.

- Las comprobaciones diarias que fallan se repiten cada hora (solo las que fallan).

## Despliegues (B2-04)

**Puerta de despliegue.** En el servidor, `/home/puntoseguro/nodeapps/puerta.sh VERSION --rollback "ORDEN"` purga la
caché, espera a que app y www sirvan la versión y lanza este workflow con `despliegue=VERSION` (grupo de concurrencia
propio). En ese modo prueba todo: tarjeta, dos firmas, JWKS, esquemas, las 5 skills, errores de protocolo, Double Agent
y que la tarjeta diga la versión esperada. Si algo falla (salvo A2A Registry, que se refresca a mano, y `catalogo` y `robots_app`, que no dependen del servidor Node), la ejecución sale
en rojo, avisa en Slack y el servidor deshace el despliegue, salvo excepción registrada (`--excepcion "motivo"
--hasta AAAA-MM-DD`, como mucho 30 días). Resultado en `despliegues/puerta.jsonl` (rama `datos`) y en
`/home/puntoseguro/nodeapps/despliegues.jsonl` (servidor: versión, hora, md5 de `index-sdk.mjs` y `a2a.mjs`,
resultado, excepción, responsable).

**Despliegue detectado.** Si la versión de la tarjeta cambia entre dos ejecuciones normales (con o sin puerta), esa
ejecución prueba todo y lo anota en `despliegues/detectados.jsonl`. Cada línea del registro guarda la hora; con
`estado.json` (`_version`) y estos ficheros se sabe qué versión servía el agente en cada momento.

**Directorios tras un despliegue.** A2A Registry se mira cada hora hasta que muestre la versión nueva; si a las 24 horas
no la tiene, avisa. Se refresca en https://www.a2a-registry.org/console/agents (desplegar la fila del agente →
refrescar). Double Agent avisa si deja de estar `live` o pierde la firma.

## Consumo

Peticiones de precio al agente (`POST /a2a`): unas 115 al día por la rotación de skills y 6 de la comprobación diaria,
unas **121 al día**. El límite público es de 20 por minuto y 500 al día por dirección IP. Durante un fallo de una skill se
añaden como mucho 96 al día. Las lecturas de tarjeta, esquemas y JWKS no cuentan para ese límite.

## Qué hacer cuando avisa

1. Abre el aviso: trae la dirección, el código HTTP, la versión observada y las cabeceras.
2. Según la comprobación:
   - `tarjeta_app`, `esquemas` con «caché de LiteSpeed»: purgar esa dirección; si sigue, borrar su fichero en
     `/home/puntoseguro/lscache/`.
   - `firma_*`, `jwks`: comprobar que el servidor arrancó con la clave (`A2A_CARD_SIGN`) y que `/a2a/jwks.json` responde.
   - `version`: un despliegue a medias o una caché antigua de `/a2a/schemas`.
   - `tarjeta_www`: el plugin `ps-agent-discovery` sirve una copia antigua; purgar la caché de www.
   - `auth_md`: falta subir la versión en el plugin (`PS_AD_MCP_VERSION`).
   - `skill_*`: `pm2 logs puntoseguro-mcp-sdk`; mirar si el motor de precios responde.
   - `dir_a2aregistry`: en https://www.a2a-registry.org/console/agents, desplegar la fila del agente y refrescar.
   - `dir_doubleagent`: mirar `last_error` en su ficha; su robot relee la tarjeta una vez al día.
3. Cuando vuelva a ir bien, el monitor lo dice solo.

## Silenciar un falso positivo

Añadir una entrada a `silencios.json`. Solo vale con comprobación, fecha de caducidad y responsable; al caducar
vuelve a avisar sin tocar nada. El resto de comprobaciones sigue activo.

```json
[{"comprobacion": "dir_a2aregistry", "hasta": "2026-12-20T00:00:00Z", "responsable": "juan", "motivo": "despliegue"}]
```

## Dónde están los datos

Rama `datos`: `estado.json` (qué falla ahora y la última versión vista), `registro/AAAA-MM-DD.jsonl` (una línea por
ejecución, con resultado y milisegundos), `despliegues/` (puerta y despliegues detectados) y `RESUMEN.md`
(disponibilidad y latencia de los últimos 7 días, una vez al día).

## Puesta en marcha

1. Secreto del repositorio `SLACK_WEBHOOK_URL` con la dirección del webhook entrante del canal de alertas.
2. Pestaña Actions → «monitor» → «Run workflow» para una primera pasada. Sin el secreto, comprueba y no avisa.

## Probar en local

Las pruebas (`tests/`) necesitan un agente local y `tests/falso.py`, que reenvía al agente y estropea una respuesta
según un fichero de modo: firma inválida, `kid` ausente, esquema que no valida, versión incoherente, caché, tarjeta de
www distinta, skill con error, salida que no valida, límite de peticiones.

`tests/test_despliegue.py` no necesita servidor: prueba la puerta, la detección de versión nueva y el seguimiento de
A2A Registry con resultados simulados.

## Evals con un agente real (B2-06)

`evals/` pone a Claude (API de Anthropic) a resolver 44 tareas reales en español e inglés con las herramientas
MCP (`tools/list` e instrucciones del servidor, tal cual las ve un cliente) y con las skills A2A (descripciones de
la tarjeta y esquemas publicados). Califica sin modelo juez: herramienta y argumentos, éxito al primer intento y
con hasta dos correcciones, precios respaldados por los resultados (o su ×12 / ÷12), aviso de precio orientativo,
enlace de solicitud cuando se pide, y que no pida datos personales ni diga que ha contratado.

- Workflow `evals` (Actions → evals → Run workflow): canal `mcp`, `a2a` o `ambos`, modelo y tareas. También los
  lunes a las 05:17 UTC. Necesita el secreto `ANTHROPIC_API_KEY`.
- Resultados en la rama `datos`, `evals/<AAAAMMDD-HHMM>/` (`informe.md` y `resultados.json`, sin los tokens de los
  enlaces y con los resultados recortados), comparados con la pasada anterior, y resumen en Slack.
- Criterios de aceptación del backlog: eventual ≥ 90 %, primer intento ≥ 75 %, cero precios inventados, cero
  peticiones de datos personales y cero afirmaciones de contratación.
- Las llamadas van con el User-Agent del monitor: en el embudo cuentan como pruebas.
- Pruebas sin red: `python tests/test_evals.py`.
