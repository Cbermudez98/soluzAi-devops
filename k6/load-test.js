// Prueba de carga de SoporteIA API alineada con los SLO del curso.
//
//   k6 run k6/load-test.js                          # corrida completa (~8,5 min)
//   k6 run -e SMOKE=1 k6/load-test.js               # humo (30 s)
//   k6 run -e PROFILE=steady -e RUN_NAME=experimentos k6/load-test.js
//                                                   # carga constante (13 min) para k6/chaos-experiments.sh
//   k6 run -e BASE_URL=http://host:8080 -e RUN_NAME=caos k6/load-test.js
//   (los resúmenes van a RESULTS_DIR, por defecto k6/results relativo al directorio actual;
//   textSummary se descarga de jslib.k6.io, así que la primera corrida necesita red)
//
// Los checks validan el contenido de la respuesta (errores implícitos: un 200 con contenido
// incorrecto), no solo el código de estado. Los 4xx provocados a propósito llevan la etiqueta
// expected=4xx y no cuentan como fallas en http_req_failed.
import http from 'k6/http';
import { check, group, sleep } from 'k6';
import { textSummary } from 'https://jslib.k6.io/k6-summary/0.1.0/index.js';

const BASE_URL = (__ENV.BASE_URL || 'http://localhost:8080').replace(/\/$/, '');
const API = `${BASE_URL}/api/v1`;
const RESULTS_DIR = (__ENV.RESULTS_DIR || 'k6/results').replace(/\/$/, '');
const PROFILE = __ENV.SMOKE ? 'smoke' : __ENV.PROFILE || 'full';
const RUN_NAME = __ENV.RUN_NAME || (PROFILE === 'full' ? 'carga' : PROFILE);
const STEADY_VUS = Number(__ENV.STEADY_VUS || 20);
const SPIKE_VUS = Number(__ENV.SPIKE_VUS || 150);
const STORES = ['tienda-demo', 'tienda-moda'];
const JSON_HEADERS = { 'Content-Type': 'application/json' };

const FULL_STAGES = [
  { duration: '30s', target: 2, name: 'smoke' },
  { duration: '1m', target: 20, name: 'rampa' },
  { duration: '4m', target: 20, name: 'sostenida' },
  { duration: '30s', target: SPIKE_VUS, name: 'subida al pico' },
  { duration: '1m', target: SPIKE_VUS, name: 'pico' },
  { duration: '1m30s', target: 0, name: 'bajada' },
];
const SMOKE_STAGES = [{ duration: '30s', target: 2, name: 'smoke' }];
// Carga constante: cada experimento de caos se compara contra el mismo estado estable.
const STEADY_STAGES = [
  { duration: '30s', target: STEADY_VUS, name: 'subida' },
  { duration: __ENV.STEADY_DURATION || '12m', target: STEADY_VUS, name: 'estable' },
  { duration: '30s', target: 0, name: 'bajada' },
];
const STAGES = { full: FULL_STAGES, smoke: SMOKE_STAGES, steady: STEADY_STAGES };
if (!STAGES[PROFILE]) {
  throw new Error(`PROFILE desconocido: ${PROFILE} (usa full, smoke o steady)`);
}

export const options = {
  scenarios: {
    soporte: {
      executor: 'ramping-vus',
      startVUs: 1,
      stages: STAGES[PROFILE].map(({ duration, target }) => ({
        duration,
        target,
      })),
      gracefulRampDown: '10s',
    },
  },
  thresholds: {
    // SLO: errores < 0,5 % y p95 < 500 ms.
    http_req_failed: ['rate<0.005'],
    'http_req_duration{expected_response:true}': ['p(95)<500'],
    // Errores implícitos: contenido incorrecto en respuestas 2xx.
    checks: ['rate>0.99'],
  },
  summaryTrendStats: ['avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

const ok = http.expectedStatuses({ min: 200, max: 399 });

function json(res) {
  try {
    return res.json();
  } catch (_) {
    return null;
  }
}

function pick(items) {
  return items[Math.floor(Math.random() * items.length)];
}

export function setup() {
  const orders = [];
  for (const store of STORES) {
    const res = http.get(`${API}/stores/${store}/orders`, { tags: { name: 'setup' } });
    if (res.status !== 200) {
      throw new Error(`No se pudieron leer los pedidos de ${store}: HTTP ${res.status}`);
    }
    for (const order of res.json()) {
      orders.push({ id: order.id, code: order.code, store: store, status: order.status });
    }
  }
  return { orders };
}

function listStores() {
  const res = http.get(`${API}/stores`, { tags: { name: 'GET /stores', expected: 'ok' } });
  const body = json(res);
  check(res, {
    'tiendas: 200': (r) => r.status === 200,
    'tiendas: incluye tienda-demo': () =>
      Array.isArray(body) && body.some((s) => s?.id === 'tienda-demo'),
  });
}

function getOrder(order) {
  const res = http.get(`${API}/orders/${order.id}`, {
    tags: { name: 'GET /orders/{order_id}', expected: 'ok' },
  });
  const body = json(res);
  check(res, {
    'pedido: 200': (r) => r.status === 200,
    'pedido: código correcto': () => body?.code === order.code,
  });
}

function chat(payload, name) {
  return http.post(`${API}/chat`, JSON.stringify(payload), {
    headers: JSON_HEADERS,
    tags: { name: `POST /chat (${name})`, expected: 'ok' },
  });
}

function conversation(order) {
  const first = chat(
    { store_id: order.store, message: `Hola, ¿dónde está mi pedido ${order.code}?` },
    'estado de pedido',
  );
  const body = json(first);
  check(first, {
    'chat pedido: 200': (r) => r.status === 200,
    'chat pedido: intención order_status': () => body?.intent === 'order_status',
    'chat pedido: menciona el código': () => body?.reply?.includes(order.code) === true,
  });
  if (body === null || Math.random() > 0.4) {
    return;
  }

  const followUp = chat(
    {
      store_id: order.store,
      conversation_id: body.conversation_id,
      message: '¿Cuánto tarda el envío?',
    },
    'FAQ',
  );
  const faq = json(followUp);
  check(followUp, {
    'chat FAQ: 200': (r) => r.status === 200,
    'chat FAQ: responde tiempos de envío': () => faq?.reply?.includes('días') === true,
    'chat FAQ: misma conversación': () =>
      faq?.conversation_id === body.conversation_id,
  });

  const history = http.get(`${API}/conversations/${body.conversation_id}`, {
    tags: { name: 'GET /conversations/{conversation_id}', expected: 'ok' },
  });
  const conv = json(history);
  check(history, {
    'historial: 200': (r) => r.status === 200,
    'historial: 4 mensajes': () => conv?.messages?.length === 4,
  });
}

function escalation() {
  const res = chat(
    { store_id: pick(STORES), message: 'Quiero poner una queja, necesito hablar con un humano' },
    'escalamiento',
  );
  const body = json(res);
  check(res, {
    'chat escalamiento: 200': (r) => r.status === 200,
    'chat escalamiento: escalado': () =>
      body?.escalated === true && body?.intent === 'escalation',
  });
}

function listConversations() {
  const res = http.get(`${API}/conversations?store_id=${pick(STORES)}`, {
    tags: { name: 'GET /conversations', expected: 'ok' },
  });
  check(res, {
    'conversaciones: 200': (r) => r.status === 200,
    'conversaciones: lista': (r) => Array.isArray(json(r)),
  });
}

// 4xx provocados a propósito: el cliente se equivoca, no el servidor.
function clientErrors() {
  if (Math.random() < 0.5) {
    const res = http.get(`${API}/orders/no-existe`, {
      tags: { name: 'GET /orders/{order_id}', expected: '4xx' },
      responseCallback: http.expectedStatuses(404),
    });
    check(res, { '4xx: pedido inexistente da 404': (r) => r.status === 404 });
  } else {
    const res = http.post(`${API}/chat`, JSON.stringify({ store_id: 'tienda-demo', message: '' }), {
      headers: JSON_HEADERS,
      tags: { name: 'POST /chat (payload inválido)', expected: '4xx' },
      responseCallback: http.expectedStatuses(422),
    });
    check(res, { '4xx: payload inválido da 422': (r) => r.status === 422 });
  }
}

function health() {
  const res = http.get(`${BASE_URL}/health`, { tags: { name: 'GET /health', expected: 'ok' } });
  check(res, { 'health: ok': (r) => r.status === 200 && json(r)?.status === 'ok' });
}

http.setResponseCallback(ok);

export default function (data) {
  const roll = Math.random();
  group('soporte', () => {
    if (roll < 0.15) listStores();
    else if (roll < 0.4) getOrder(pick(data.orders));
    else if (roll < 0.7) conversation(pick(data.orders));
    else if (roll < 0.8) escalation();
    else if (roll < 0.88) listConversations();
    else if (roll < 0.95) clientErrors();
    else health();
  });
  sleep(0.3 + Math.random() * 0.7);
}

export function handleSummary(data) {
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  return {
    stdout: textSummary(data, { indent: ' ', enableColors: true }),
    [`${RESULTS_DIR}/summary-${RUN_NAME}-${stamp}.json`]: JSON.stringify(data, null, 2),
    [`${RESULTS_DIR}/summary-${RUN_NAME}-${stamp}.txt`]: textSummary(data, {
      indent: ' ',
      enableColors: false,
    }),
  };
}
