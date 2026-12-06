// Carga del incidente simulado de la Actividad 2 (U3): mal despliegue de SoporteIA v1.1.0.
// Lo lanza docs/incidente-a2/run-incident.sh como Job de Kubernetes (dentro de kind) y envía
// sus métricas a Prometheus por remote write para medirlas por fase:
//
//   k6 run --out experimental-prometheus-rw -e BASE_URL=http://soporteia-api.soporteia.svc \
//     k6/incident-a2.js
//
// Perfil fijo (hora 0 = inicio de k6):
//   0:00-0:30 subida a 20 VU · 0:30-8:00 carga normal (20 VU; el despliegue de v1.1.0 es a las 5:30)
//   8:00-8:30 subida al pico · 8:30-25:00 pico de 150 VU · 25:00-26:00 bajada a 20 VU
//   26:00-32:00 carga normal (post-recuperación) · 32:00-32:30 bajada a 0
//
// Además de los checks de contenido de load-test.js, cada mensaje al agente lleva la respuesta
// correcta esperada (ground truth). Las métricas intent_correct y escalation_missed miden la
// calidad del agente, que Prometheus no ve porque todo responde 200.
import http from 'k6/http';
import { check, group, sleep } from 'k6';
import { Counter, Rate } from 'k6/metrics';
import { textSummary } from 'https://jslib.k6.io/k6-summary/0.1.0/index.js';

const BASE_URL = (__ENV.BASE_URL || 'http://localhost:8080').replace(/\/$/, '');
const API = `${BASE_URL}/api/v1`;
const STEADY_VUS = Number(__ENV.STEADY_VUS || 20);
const SPIKE_VUS = Number(__ENV.SPIKE_VUS || 150);
const TIMEOUT = __ENV.REQUEST_TIMEOUT || '10s';
const STORES = ['tienda-demo', 'tienda-moda'];
const JSON_HEADERS = { 'Content-Type': 'application/json' };

// Preguntas de estado de pedido (peso, plantilla). v1.0.x las clasifica todas como order_status.
const ORDER_QUESTIONS = [
  [0.55, (c) => `Hola, ¿dónde está mi pedido ${c}?`],
  [0.15, (c) => `¿Cuál es el estado de mi orden ${c}?`],
  [0.15, (c) => `¿Ya enviaron mi pedido ${c}?`],
  [0.15, (c) => `¿Cuándo llega mi compra ${c}?`],
];
// Mensajes que deben escalar a una persona.
const ESCALATIONS = [
  [0.25, () => 'Quiero poner una queja, necesito hablar con un humano'],
  [0.25, () => 'Quiero hablar con un asesor'],
  [0.25, () => 'Necesito hablar con una persona'],
  [0.25, (c) => `Tengo un reclamo con mi pedido ${c}`],
];

const intentCorrect = new Rate('intent_correct');
const escalationMissed = new Rate('escalation_missed');
const failures = new Counter('failed_requests');

export const options = {
  scenarios: {
    incidente: {
      executor: 'ramping-vus',
      startVUs: 1,
      stages: [
        { duration: '30s', target: STEADY_VUS },
        { duration: '7m30s', target: STEADY_VUS },
        { duration: '30s', target: SPIKE_VUS },
        { duration: '16m30s', target: SPIKE_VUS },
        { duration: '1m', target: STEADY_VUS },
        { duration: '6m', target: STEADY_VUS },
        { duration: '30s', target: 0 },
      ],
      gracefulRampDown: '10s',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.005'],
    'http_req_duration{expected_response:true}': ['p(95)<500'],
    checks: ['rate>0.99'],
    intent_correct: ['rate>0.99'],
    escalation_missed: ['rate<0.01'],
  },
  summaryTrendStats: ['avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

http.setResponseCallback(http.expectedStatuses({ min: 200, max: 399 }));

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

function weighted(items) {
  let roll = Math.random();
  for (const [weight, value] of items) {
    roll -= weight;
    if (roll < 0) return value;
  }
  return items[items.length - 1][1];
}

// Clasifica las fallas que ve el cliente: el SLI de la app solo cuenta los 5xx que alcanzó a responder.
function recordFailure(res, name) {
  let kind = null;
  if (res.status === 0) {
    kind = res.error_code === 1050 ? 'timeout' : 'conexion';
  } else if (res.status >= 500) {
    kind = '5xx';
  }
  if (kind) failures.add(1, { kind, name });
}

function get(url, name, extra = {}) {
  const res = http.get(url, { timeout: TIMEOUT, tags: { name, expected: 'ok' }, ...extra });
  recordFailure(res, name);
  return res;
}

function post(payload, name, extra = {}) {
  const res = http.post(`${API}/chat`, JSON.stringify(payload), {
    headers: JSON_HEADERS,
    timeout: TIMEOUT,
    tags: { name, expected: 'ok' },
    ...extra,
  });
  recordFailure(res, name);
  return res;
}

function loadOrders() {
  const orders = [];
  for (const store of STORES) {
    const res = http.get(`${API}/stores/${store}/orders`, { timeout: TIMEOUT, tags: { name: 'setup' } });
    if (res.status !== 200) return null;
    for (const order of res.json()) orders.push({ id: order.id, code: order.code, store });
  }
  return orders;
}

export function setup() {
  const orders = loadOrders();
  if (orders === null) throw new Error('No se pudieron leer los pedidos');
  return { orders };
}

// Los IDs de los pedidos cambian cuando un pod nuevo vuelve a sembrar la base en memoria:
// cada VU los relee cada 60 s para no confundir la pérdida de estado con el incidente.
let orders = null;
let ordersAt = 0;
function currentOrders(data) {
  if (orders === null || Date.now() - ordersAt > 60000) {
    orders = loadOrders() || orders || data.orders;
    ordersAt = Date.now();
  }
  return orders;
}

function getOrder(order) {
  const res = get(`${API}/orders/${order.id}`, 'GET /orders/{order_id}');
  const body = json(res);
  check(res, {
    'pedido: 200': (r) => r.status === 200,
    'pedido: código correcto': () => body?.code === order.code,
  });
}

function orderConversation(order) {
  const res = post(
    { store_id: order.store, message: weighted(ORDER_QUESTIONS)(order.code) },
    'POST /chat (estado de pedido)',
  );
  const body = json(res);
  const ok = res.status === 200;
  const correct = body?.intent === 'order_status';
  if (ok) intentCorrect.add(correct, { expected: 'order_status' });
  check(res, {
    'chat pedido: 200': () => ok,
    'chat pedido: intención order_status': () => correct,
    'chat pedido: menciona el código': () => body?.reply?.includes(order.code) === true,
  });
  if (!ok || body === null || Math.random() > 0.4) return;

  const followUp = post(
    { store_id: order.store, conversation_id: body.conversation_id, message: '¿Cuánto tarda el envío?' },
    'POST /chat (FAQ)',
  );
  const faq = json(followUp);
  if (followUp.status === 200) intentCorrect.add(faq?.intent === 'faq', { expected: 'faq' });
  check(followUp, {
    'chat FAQ: 200': (r) => r.status === 200,
    'chat FAQ: responde tiempos de envío': () => faq?.reply?.includes('días') === true,
  });

  const history = get(`${API}/conversations/${body.conversation_id}`, 'GET /conversations/{conversation_id}');
  const conv = json(history);
  check(history, {
    'historial: 200': (r) => r.status === 200,
    'historial: 4 mensajes': () => conv?.messages?.length === 4,
  });
}

function escalation(order) {
  const res = post(
    { store_id: order.store, message: weighted(ESCALATIONS)(order.code) },
    'POST /chat (escalamiento)',
  );
  const body = json(res);
  if (res.status === 200) {
    const escalated = body?.escalated === true && body?.intent === 'escalation';
    intentCorrect.add(escalated, { expected: 'escalation' });
    escalationMissed.add(!escalated);
  }
  check(res, {
    'chat escalamiento: 200': (r) => r.status === 200,
    'chat escalamiento: escalado': () => body?.escalated === true && body?.intent === 'escalation',
  });
}

function listStores() {
  const res = get(`${API}/stores`, 'GET /stores');
  check(res, { 'tiendas: 200': (r) => r.status === 200 });
}

function listConversations() {
  const res = get(`${API}/conversations?store_id=${pick(STORES)}`, 'GET /conversations');
  check(res, { 'conversaciones: 200': (r) => r.status === 200 });
}

function health() {
  const res = get(`${BASE_URL}/health`, 'GET /health');
  check(res, { 'health: ok': (r) => r.status === 200 });
}

export default function (data) {
  const roll = Math.random();
  const order = pick(currentOrders(data));
  group('soporte', () => {
    if (roll < 0.15) listStores();
    else if (roll < 0.35) getOrder(order);
    else if (roll < 0.7) orderConversation(order);
    else if (roll < 0.82) escalation(order);
    else if (roll < 0.92) listConversations();
    else health();
  });
  sleep(0.3 + Math.random() * 0.7);
}

export function handleSummary(data) {
  // El Job no tiene volumen: el resumen en texto y el JSON salen por stdout (kubectl logs).
  return {
    stdout:
      textSummary(data, { indent: ' ', enableColors: false }) +
      '\n===K6_SUMMARY_JSON===\n' +
      JSON.stringify(data) +
      '\n===END===\n',
  };
}
