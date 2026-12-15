# Monitor del agente A2A de PuntoSeguro

Comprueba desde fuera de la infraestructura de PuntoSeguro que el agente publicado en
`https://app.puntoseguro.com` sigue funcionando como dice su tarjeta. Solo lee y pide precios de prueba con un
perfil ficticio y fijo: no crea solicitudes ni envía datos de personas.

Se identifica con el User-Agent `puntoseguro-monitor/1.0` y `metadata.client = "puntoseguro-monitor"`.

## Qué comprueba

| Cada | Comprobación | Qué mira |
|---|---|---|
| 5 min | `tarjeta_app` | 200, JSON, 5 skills, `ETag`, 304 con `If-None-Match`, no sale de la caché de LiteSpeed |
| 5 min | `tarjeta_www` | La tarjeta de www es igual (como JSON) a la de app |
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

## Cuándo avisa

- Escribe en Slack solo cuando algo **se rompe** o **se arregla**. Mientras todo va bien, nada.
- Un fallo se repite a los 20 segundos dentro de la misma ejecución; si a la segunda va bien, no cuenta.
- Avisa cuando una comprobación falla en **dos ejecuciones seguidas**.
- Si sigue rota, un recordatorio cada 24 horas.
- Una skill que falla no espera a su turno: se repite en la siguiente ejecución.

El horario de GitHub Actions no es exacto: una ejecución puede salir con minutos de retraso. Con el ritmo de 5 minutos,
un fallo de tarjeta o firmas se avisa normalmente en 10 a 15 minutos, y el de una skill en menos de 2 horas.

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
   - `dir_a2aregistry`: «Sync Manifest» en la consola de A2A Registry.
   - `dir_doubleagent`: mirar `last_error` en su ficha; su robot relee la tarjeta una vez al día.
3. Cuando vuelva a ir bien, el monitor lo dice solo.

## Silenciar un falso positivo

Añadir una entrada a `silencios.json`. Solo vale con comprobación, fecha de caducidad y responsable; al caducar
vuelve a avisar sin tocar nada. El resto de comprobaciones sigue activo.

```json
[{"comprobacion": "dir_a2aregistry", "hasta": "2026-12-20T00:00:00Z", "responsable": "juan", "motivo": "despliegue"}]
```

## Dónde están los datos

Rama `datos`: `estado.json` (qué falla ahora), `registro/AAAA-MM-DD.jsonl` (una línea por ejecución, con resultado y
milisegundos) y `RESUMEN.md` (disponibilidad y latencia de los últimos 7 días, una vez al día).

## Puesta en marcha

1. Secreto del repositorio `SLACK_WEBHOOK_URL` con la dirección del webhook entrante del canal de alertas.
2. Pestaña Actions → «monitor» → «Run workflow» para una primera pasada. Sin el secreto, comprueba y no avisa.

## Probar en local

Las pruebas (`tests/`) necesitan un agente local y `tests/falso.py`, que reenvía al agente y estropea una respuesta
según un fichero de modo: firma inválida, `kid` ausente, esquema que no valida, versión incoherente, caché, tarjeta de
www distinta, skill con error, salida que no valida, límite de peticiones.
