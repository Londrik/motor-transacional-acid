import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
  scenarios: {
    hot_account_contention: {
      executor: 'constant-vus',
      vus: 50,
      duration: '30s',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'], // Menos de 1% de falhas
    http_req_duration: ['p(95)<250', 'p(99)<400'], // SLA rigoroso
  },
};

const ACCOUNT_ID = __ENV.ACCOUNT_ID || 'c0eebc99-9c0b-4ef8-bb6d-6bb9bd380a33';
const BASE_URL = __ENV.API_URL || 'http://localhost:8000';

function generateUUID() {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function(c) {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

export default function () {
  const idempotencyKey = generateUUID();
  const payload = JSON.stringify({
    account_id: ACCOUNT_ID,
    amount_cents: 100, // Débito de 1 real por requisição
    transaction_type: 'DEBIT',
  });

  const params = {
    headers: {
      'Content-Type': 'application/json',
      'Idempotency-Key': idempotencyKey,
    },
  };

  const res = http.post(`${BASE_URL}/v1/transactions`, payload, params);

  check(res, {
    'transação processada ou idempotente': (r) => r.status === 201 || r.status === 200,
  });

  sleep(0.01);
}
