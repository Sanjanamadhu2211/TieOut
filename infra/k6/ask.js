// Load test for POST /api/ask. Each request reads the whole SSE stream and
// counts it as a failure unless it ends with an answer event.
//
// Run (k6 is not installed in this repo):
//   BASE_URL=https://your-host k6 run infra/k6/ask.js
//
// The target's RATE_LIMIT_PER_MINUTE counts per client IP, so raise it on a
// test deployment first or most requests will return 429 and fail the run.

import http from 'k6/http';
import { check, sleep } from 'k6';
import { Rate } from 'k6/metrics';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000';
const askErrors = new Rate('ask_errors');

const QUESTIONS = [
  'What was TCS revenue in FY2026?',
  'What was Infosys profit in FY2025?',
  'What was Reliance EPS in FY2026?',
  'How much did Reliance revenue grow from FY2025 to FY2026?',
  'Compare TCS and INFY revenue in FY2026',
  'What was HDFC Bank total income in Q1FY2026?',
];

export const options = {
  stages: [
    { duration: '30s', target: 5 },
    { duration: '2m', target: 5 },
    { duration: '10s', target: 0 },
  ],
  thresholds: {
    http_req_failed: ['rate<0.02'],
    http_req_duration: ['p(95)<30000'],
    ask_errors: ['rate<0.02'],
    checks: ['rate>0.98'],
  },
};

export default function () {
  const question = QUESTIONS[Math.floor(Math.random() * QUESTIONS.length)];
  const res = http.post(`${BASE_URL}/api/ask`, JSON.stringify({ question }), {
    headers: { 'Content-Type': 'application/json' },
    responseType: 'text',
    timeout: '90s',
  });
  const answered = res.status === 200 && res.body.includes('event: answer');
  askErrors.add(!answered);
  check(res, {
    'status is 200': (r) => r.status === 200,
    'answer event streamed': () => answered,
  });
  sleep(1);
}
