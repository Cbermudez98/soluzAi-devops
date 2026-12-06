# Mutation testing con mutmut

La cobertura dice qué líneas se ejecutaron, no si alguna prueba falla cuando el código está mal. El mutation testing lo comprueba: introduce un error pequeño en el código (un **mutante**: `<` por `<=`, `-` por `+`, un argumento en `None`, un texto cambiado) y corre las pruebas. Si alguna falla, el mutante muere; si todas pasan, sobrevive y deja ver un comportamiento que nadie verifica.

## Herramienta: mutmut 3

- Está pensada para pytest y no necesita configuración extra: basta un bloque `[tool.mutmut]` en `pyproject.toml`.
- Es rápida. No reescribe archivos por cada mutante: deja todas las variantes en el código y cambia de una a otra en tiempo de ejecución. Además, para cada mutante solo corre las pruebas que ejecutan esa función.
- Es incremental: guarda los resultados en `mutants/` y en la siguiente corrida solo prueba lo que cambió.
- `mutmut browse` abre una vista interactiva de los sobrevivientes y `mutmut show <id>` muestra el diff.
- Alternativa: **cosmic-ray**, más configurable (eliges los operadores) y distribuible, pero más laboriosa de montar. Para JavaScript/TypeScript, C# o Scala, el estándar es **Stryker**, con los mismos conceptos.

## Cómo correrlo

```bash
pip install -r requirements-dev.txt
mutmut run              # ~1 min en este repo
mutmut results          # lista los sobrevivientes
mutmut show <mutante>   # diff del mutante
mutmut browse           # vista interactiva
```

La configuración está en `pyproject.toml` (`[tool.mutmut]`). `mutants/` está en `.gitignore`.

## Resultado

| | Antes | Después |
|---|---|---|
| Cobertura de líneas | 99 % | 99 % |
| Mutantes muertos | 397 de 551 (72 %) | 523 de 523 (100 %) |
| Sobrevivientes | 78 | 0 |
| Sin prueba que los ejecute | 76 | 0 |
| Pruebas | 58 | 85 |

Con 99 % de cobertura, 154 mutantes no hacían fallar ninguna prueba.

![mutmut antes y después](evidencias/33-mutmut-antes-despues.png)

## Qué encontró

Huecos reales, ahora cubiertos con pruebas:

- **Filtros de conversaciones.** `GET /conversations?store_id=…&escalated=…` podía ignorar los filtros, o combinarlos con `or` en lugar de `and`, sin que nada fallara.
- **Siembra al arrancar.** Quitar el `lifespan` de la app no rompía ninguna prueba, porque el fixture siembra la base de datos. En producción la API habría arrancado sin datos.
- **Unidades de tiempo.** `latency_ms` del chat, `duration_ms` del log y la duración del histograma admitían `/1000` en lugar de `*1000`, o `+ start` en lugar de `- start`.
- **Etiquetas del histograma.** La latencia podía registrarse sin `handler`, `method` o `status`, que son justo las etiquetas que separan la latencia de las solicitudes exitosas y las fallidas.
- **Límites de 400.** Si una respuesta 400 se registra como `info` o `warning`, y si un error expone la ruta cruda como etiqueta.
- **Mensajes de error y respuestas fijas del agente.** El texto que recibe el cliente no se verificaba.
- **Zona horaria.** `created_at` podía salir sin zona horaria, y el log sin UTC.
- **Datos de demostración.** Los pedidos 1001–1020 de los que dependen k6 y el README.
- **Código del logger y de la fábrica `create_app()`.** Se ejecutaba al importar, así que ninguna prueba lo verificaba. El fixture `client` ahora crea una app nueva por prueba.

Código que sobraba, eliminado:

- La condición `"{" not in path` de `route_template` era inalcanzable: una URL igual a una plantilla siempre coincide con su ruta.
- `docs_url`, `redoc_url` y `openapi_url` repetían los valores por defecto de FastAPI.
- `round(…, 2)` sobre totales que nunca tienen más de un decimal.

Mutantes equivalentes, marcados con `# pragma: no mutate`. Cambian el código pero no el comportamiento:

- `status = None` → `""`: los dos son falsos para `status or "500"`.
- `ensure_ascii=False` → `None`: `json` trata los dos igual.

## Recomendaciones para usarlo en un proyecto real

- **Puntaje en el CI.** Medir la puntuación de mutación en el CI solo sobre el código que cambió (mutmut es incremental), o en una corrida nocturna, porque es más lento que las pruebas normales.
- **Cada sobreviviente es una pregunta.** Puede pasar una de tres cosas: falta una prueba, sobra código, o el mutante es equivalente. No todos se matan con una prueba nueva.
- **100 % no es la meta.** Lo que importa es revisar cada sobreviviente. Un `# pragma: no mutate` sin razón es lo mismo que un `# pragma: no cover`.
