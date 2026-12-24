import type { Ev } from "./sse";

export type Call = { probe: string; target: string; path?: string | null };
export type Check = Call & { ok: boolean; result: Record<string, any>; took_ms: number; id?: number };
export type Finding = { cause: string; title: string; layer: string; confidence: string; evidence: number[]; note: string };
export type Card = { id: string; title: string; why: string; check_how: string; fix: string; url: string; layer: string };
export type Proposal = { action: string; title: string; effect: string; undo: string; digest: string };
export type Service = { id: string; title: string; kind: string; depends_on: string[] };

export type State = {
  phase: "idle" | "running" | "asking" | "done" | "fixing" | "fixed";
  incident?: string;
  symptom?: string;
  planned: Call[];
  checks: Check[];
  after?: Check[]; // 조치한 뒤 다시 실행한 같은 점검
  findings: Finding[];
  cards: Card[];
  summary?: { text: string; by: string };
  proposal?: Proposal;
  question?: string;
  choices: { id: string; title: string }[];
  missing: string[];
  ms?: number;
  fix: Ev[];
  error?: string;
};

export const start: State = { phase: "idle", planned: [], checks: [], findings: [], cards: [], choices: [], missing: [], fix: [] };

export const same = (a: Call, b: Call) => a.probe === b.probe && a.target === b.target && (a.path ?? null) === (b.path ?? null);
const FIXING = new Set(["fixing", "applied", "failed", "recheck", "next", "resolved", "rolled_back", "refused"]);
const ENDS = new Set(["failed", "next", "resolved", "rolled_back", "refused"]);

export function reduce(s: State, e: Ev): State {
  const d = e.data;
  if (FIXING.has(e.kind)) {
    const after: Check[] | undefined = d.evidence?.map((x: Check) => ({ ...x, path: x.result.path ?? null }));
    return { ...s, phase: ENDS.has(e.kind) ? "fixed" : "fixing", fix: [...s.fix, e], after: after ?? s.after };
  }
  switch (e.kind) {
    case "reset":
      return { ...start };
    case "begin":
      return { ...start, phase: "running", symptom: d.symptom };
    case "opened":
      return { ...s, incident: d.incident, symptom: d.symptom };
    case "plan":
      return { ...s, planned: [...s.planned, ...d.calls] };
    case "evidence":
      return { ...s, checks: [...s.checks, { ...d, path: d.result.path ?? null }] };
    case "numbered":
      return { ...s, checks: s.checks.map((c) => ({ ...c, id: c.id ?? d.items.find((x: Check) => same(x, c))?.id })) };
    case "findings":
      return { ...s, findings: d.findings };
    case "cards":
      return { ...s, cards: d.cards };
    case "summary":
      return { ...s, summary: d };
    case "proposal":
      return { ...s, proposal: d };
    case "asking":
      return { ...s, question: d.question, choices: d.choices };
    case "error":
      return { ...s, phase: "done", error: d.why };
    case "done":
      return { ...s, phase: d.status === "asking" ? "asking" : "done", missing: d.missing ?? [], ms: d.ms, error: d.why ?? s.error };
    default:
      return s; // 모르는 이벤트는 무시한다. 서버가 먼저 업데이트돼도 화면이 멈추지 않는다
  }
}

/** 화면에 남길 줄을 고른다. 실행 중이라는 줄은 결과가 오면 바꾸고, 이어진 재점검 실패는 한 줄로 합쳐 횟수를 센다 */
export function steps(fix: Ev[]): Ev[] {
  const out: Ev[] = [];
  for (const e of fix) {
    const last = out.at(-1);
    const again = e.kind === "recheck" && !e.data.ok && last?.kind === "recheck" && !last.data.ok;
    if (again) out[out.length - 1] = { ...e, data: { ...e.data, times: last.data.times + 1 } };
    else if (last?.kind === "fixing") out[out.length - 1] = e;
    else out.push(e.kind === "recheck" ? { ...e, data: { ...e.data, times: 1 } } : e);
  }
  return out;
}

/** 아직 결과가 오지 않은 점검 */
export const waiting = (s: State) => s.planned.filter((p) => !s.checks.some((c) => same(c, p)));

const SLOW_MS = 20; // triage/causes.py의 값과 같다

export type Look = { mood: "ok" | "bad" | "none"; text: string };

/** 점검 결과를 한 줄로 요약한다 */
export function look(c: Check): Look {
  const r = c.result;
  if (!c.ok) return { mood: "none", text: "점검을 실행하지 못했습니다" };
  const ms = r.ms === undefined || r.ms === null ? "" : `, ${r.ms}ms`;
  switch (c.probe) {
    case "name_check":
      return r.resolved ? { mood: "ok", text: `${r.host} → ${r.ip}` } : { mood: "bad", text: `${r.host} 조회 실패` };
    case "port_check": {
      const say: Record<string, string> = { open: "연결됨", refused: "연결 거절", timeout: "응답 없음" };
      return { mood: r.result === "open" ? "ok" : "bad", text: `${r.port}번 ${say[r.result] ?? r.result}${ms}` };
    }
    case "http_check": {
      const code = r.status ?? "응답 없음";
      const cors = r.cors && !r.cors.ok ? ", CORS 허용 안 됨" : "";
      return { mood: r.status >= 200 && r.status < 400 && !cors ? "ok" : "bad", text: `${r.path} ${code}${ms}${cors}` };
    }
    case "db_check": {
      if (r.connect !== "ok" && r.connect !== "skipped") return { mood: "bad", text: `접속 실패${r.sqlstate ? ` (${r.sqlstate})` : r.reason ? `: ${r.reason}` : ""}` };
      if (r.status_error) return { mood: "none", text: `${r.connect === "ok" ? "접속됨" : "서비스 계정 미확인"}, 상태 조회 실패` };
      const n = r.connections;
      const locks = r.blocked?.length ? `, 잠금 대기 세션 ${r.blocked.length}개` : "";
      const slow = r.slow?.find((q: any) => q.seq_scan && q.mean_ms >= SLOW_MS);
      const scan = slow ? `, 전체 스캔 쿼리 평균 ${Math.round(slow.mean_ms)}ms` : "";
      return { mood: locks || scan ? "bad" : "ok", text: `${r.connect === "ok" ? "접속됨" : "서비스 계정 미확인"}${n ? `, 연결 ${n.used}/${n.max - n.reserved}` : ""}${locks}${scan}` };
    }
    case "workload_check": {
      const bad = r.pods.filter((p: any) => !p.ready);
      const tail = `, 엔드포인트 ${r.endpoints}개`;
      if (!bad.length) return { mood: r.endpoints ? "ok" : "bad", text: `파드 ${r.pods.length}개 Ready${tail}` };
      const why = [bad[0].waiting, bad[0].last_exit && `직전 종료 ${bad[0].last_exit}`].filter(Boolean).join(", ");
      return { mood: "bad", text: `${why || "Ready 아님"}${tail}` };
    }
    default:
      return { mood: "none", text: "" };
  }
}

export const PROBE: Record<string, string> = {
  name_check: "DNS",
  port_check: "포트",
  http_check: "HTTP",
  workload_check: "파드",
  db_check: "DB",
};

/** 요청이 지나는 순서. 게이트웨이에서 시작해 의존하는 서비스를 따라간다 */
export function path(services: Service[], entry: string): Service[] {
  const out: Service[] = [];
  const todo = [entry];
  while (todo.length) {
    const id = todo.shift();
    const s = services.find((x) => x.id === id);
    if (!s || out.includes(s)) continue;
    out.push(s);
    todo.push(...s.depends_on);
  }
  return out;
}

/** 선이 끊기는 곳. 원인을 찾았으면 그 증거가 있는 첫 구간이다.
 *  못 찾았으면 이상이 있는 구간 중 가장 안쪽이다. 바깥쪽은 안쪽의 오류를 전달했을 뿐일 수 있다 */
export function cutAt(services: Service[], checks: Check[], proof: Set<number>): number {
  const has = (x: Service, hit: (c: Check) => boolean) => checks.some((c) => c.target === x.id && hit(c));
  if (proof.size) return services.findIndex((x) => has(x, (c) => proof.has(c.id ?? -1)));
  return services.findLastIndex((x) => has(x, (c) => look(c).mood === "bad"));
}
