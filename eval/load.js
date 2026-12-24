// 동시 진단 부하 테스트. 같은 장애를 여러 사람이 한꺼번에 신고하는 상황을 만든다.
// 사용법: python -m eval.load  (장애를 주입하고 이 스크립트를 실행한 뒤 해제한다)
import http from "k6/http";
import exec from "k6/execution";
import { Counter, Rate, Trend } from "k6/metrics";

const BASE = __ENV.BASE || "http://127.0.0.1:18090";
const SYMPTOMS = JSON.parse(__ENV.SYMPTOMS);
const first = new Trend("first_event_ms");
const total = new Trend("total_ms");
const right = new Rate("right_cause");
const byModel = new Rate("by_model");
const partial = new Counter("partial_answers");

export const options = {
  scenarios: { reports: { executor: "per-vu-iterations", vus: Number(__ENV.VUS || 20), iterations: Number(__ENV.ROUNDS || 2), maxDuration: "90s" } },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    first_event_ms: ["p(95)<2000"], // R02
    total_ms: ["p(95)<20000"], // 품질 목표
    right_cause: ["rate==1"],
  },
  summaryTrendStats: ["med", "p(95)", "max"],
};

const pick = (text, kind) => {
  const m = new RegExp(`event: ${kind}\\r?\\ndata: (.*)`).exec(text);
  return m ? JSON.parse(m[1]) : null;
};

export default function () {
  const symptom = SYMPTOMS[exec.scenario.iterationInTest % SYMPTOMS.length];
  const r = http.post(`${BASE}/api/incidents`, JSON.stringify({ symptom }), { headers: { "content-type": "application/json" }, timeout: "60s" });
  first.add(r.timings.waiting);
  total.add(r.timings.duration);
  const found = pick(r.body || "", "findings");
  right.add(found !== null && found.findings.length > 0 && found.findings[0].cause === __ENV.CAUSE);
  byModel.add((pick(r.body || "", "summary") || {}).by === "model");
  const done = pick(r.body || "", "done");
  if (!done || (done.missing || []).length) partial.add(1);
}

export function handleSummary(d) {
  const m = d.metrics;
  const t = (x) => ({ 중앙값: Math.round(x.values.med), p95: Math.round(x.values["p(95)"]), 최대: Math.round(x.values.max) });
  const out = {
    "동시 사용자": Number(__ENV.VUS || 20),
    요청: m.http_reqs.values.count,
    "실패한 요청 비율": m.http_req_failed.values.rate,
    "첫 이벤트_ms": t(m.first_event_ms),
    "전체 완료_ms": t(m.total_ms),
    "원인 판정 정답 비율": m.right_cause.values.rate,
    "모델이 설명을 쓴 비율": Number(m.by_model.values.rate.toFixed(3)),
    "빠진 항목이 있는 응답": m.partial_answers ? m.partial_answers.values.count : 0,
    "기준 통과": Object.values(m).every((x) => !x.thresholds || Object.values(x.thresholds).every((y) => y.ok)),
  };
  return { [__ENV.OUT || "stdout"]: JSON.stringify(out, null, 1), stdout: JSON.stringify(out) + "\n" };
}
