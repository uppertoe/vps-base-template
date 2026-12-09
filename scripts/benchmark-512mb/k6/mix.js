// The 512 MB benchmark's request mix: signed-in staff using two Gas apps and
// a visitor reading Monitor, at a fixed arrival rate. Each iteration is one
// person's action, drawn from the weights below, so the rate is the server's
// requests a second. run.sh runs it once for each rate, from a second box.
//
//   k6 run -e SUT_IP=... -e TOKENS=tokens.txt -e RATE=50 -e DURATION=45s mix.js
//
// Every request goes over HTTPS to the server's public address, by name
// (options.hosts), through Caddy and the gateway's forward_auth. The sessions
// were seeded on the server (benchload seedmany), so no request signs in.
import http from 'k6/http';
import { check } from 'k6';
import { SharedArray } from 'k6/data';

const DOMAIN = __ENV.DOMAIN || 'bench.test';
const IP = __ENV.SUT_IP;
const RATE = Number(__ENV.RATE || 20);
const DURATION = __ENV.DURATION || '45s';
const PEOPLE = Number(__ENV.PEOPLE || 0); // 0 means every seeded session
const tokens = new SharedArray('tokens', () => open(__ENV.TOKENS).split('\n').filter(Boolean));
const COOKIE = __ENV.COOKIE || 'vps_auth_session';

// weight, route name, gated (a request that reaches the gateway's /verify)
const MIX = [
  [55, 'notes-list', true], // GET /notes: the page, and the list of the latest 50 notes
  [10, 'note-post', true], // POST /notes: the form post
  [20, 'app-landing', false], // GET /
  [5, 'app-privacy', false], // GET /privacy
  [10, 'monitor-page', false], // GET Monitor's pages
];
const TOTAL = MIX.reduce((a, m) => a + m[0], 0);

const routeNames = MIX.map((m) => m[1]);
const thresholds = { http_req_failed: [], checks: [], dropped_iterations: [] };
// A threshold that can never fail makes k6 export each route's own figures.
for (const r of routeNames) thresholds[`http_req_duration{route:${r}}`] = ['max>=0'];
thresholds['http_req_duration{gated:yes}'] = ['max>=0'];
thresholds['http_req_duration{gated:no}'] = ['max>=0'];
thresholds['http_req_duration'] = ['max>=0'];

export const options = {
  insecureSkipTLSVerify: true, // Caddy's own CA; the drill box has no public name
  hosts: Object.fromEntries(['app1', 'app2', 'monitor', 'auth'].map((h) => [`${h}.${DOMAIN}`, IP])),
  summaryTrendStats: ['avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  discardResponseBodies: false,
  scenarios: {
    mix: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: DURATION,
      preAllocatedVUs: Math.min(2000, Math.max(20, RATE)),
      maxVUs: 3000,
    },
  },
  thresholds,
};

function pick() {
  let r = Math.random() * TOTAL;
  for (const m of MIX) {
    if ((r -= m[0]) < 0) return m;
  }
  return MIX[0];
}

export default function () {
  const [, route, gated] = pick();
  const n = tokens.length;
  const who = PEOPLE > 0 && PEOPLE < n ? PEOPLE : n;
  const token = tokens[Math.floor(Math.random() * who)];
  const app = 1 + Math.floor(Math.random() * 2);
  const host = `https://app${app}.${DOMAIN}`;
  const tags = { route, gated: gated ? 'yes' : 'no' };
  const headers = { Cookie: `${COOKIE}=${token}` };
  let res;
  switch (route) {
    case 'notes-list':
      res = http.get(`${host}/notes`, { headers, tags });
      break;
    case 'note-post':
      res = http.post(`${host}/notes`, { body: `Load test note ${__VU}-${__ITER}` }, {
        headers: { ...headers, Origin: host, 'Sec-Fetch-Site': 'same-origin', 'HX-Request': 'true' },
        tags,
      });
      break;
    case 'app-landing':
      res = http.get(`${host}/`, { tags });
      break;
    case 'app-privacy':
      res = http.get(`${host}/privacy`, { tags });
      break;
    default:
      res = http.get(`https://monitor.${DOMAIN}/${Math.random() < 0.5 ? '' : 'monitor/services/'}`, { tags });
  }
  check(res, { 'status 200': (r) => r.status === 200 });
}
