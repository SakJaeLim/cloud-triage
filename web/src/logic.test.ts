import { expect, test } from "vitest";
import { type Ev, splitter } from "./sse";
import { cutAt, look, path, reduce, start, steps, waiting } from "./state";

const ev = (kind: string) => ({ kind, data: {} });

test("청크가 어디서 끊겨도 같은 이벤트로 해석한다", () => {
  const text = 'event: opened\r\ndata: {"incident":"가나"}\r\n\r\n: 살아 있음\n\nevent: plan\ndata: {"calls":[]}\n\n';
  const read = (size: number) => {
    const got: Ev[] = [];
    const feed = splitter((e) => got.push(e));
    for (let i = 0; i < text.length; i += size) feed(text.slice(i, i + size));
    return got;
  };
  for (const size of [1, 2, 3, 7, 999]) {
    expect(read(size)).toEqual([
      { kind: "opened", data: { incident: "가나" } },
      { kind: "plan", data: { calls: [] } },
    ]);
  }
});

const run = (...es: Ev[]) => es.reduce(reduce, start);
const call = { probe: "http_check", target: "edge", path: "/orders" };

test("결과가 온 점검만 대기 목록에서 빠지고 증거 번호가 붙는다", () => {
  const s = run(
    { kind: "plan", data: { calls: [call, { probe: "port_check", target: "api" }] } },
    { kind: "evidence", data: { probe: "http_check", target: "edge", ok: true, took_ms: 9, result: { path: "/orders", status: 503, ms: 8 } } },
    { kind: "numbered", data: { items: [{ ...call, id: 41 }] } },
  );
  expect(waiting(s)).toEqual([{ probe: "port_check", target: "api" }]);
  expect(s.checks[0]?.id).toBe(41);
});

test("롤백은 종료 상태이지만 해결은 아니다", () => {
  const s = run({ kind: "fixing", data: {} }, { kind: "rolled_back", data: { undone: true } });
  expect(s.phase).toBe("fixed");
  expect(s.fix.at(-1)?.kind).toBe("rolled_back");
});

test("이어진 재점검 실패는 한 줄로 합치고 횟수를 센다", () => {
  const no = { kind: "recheck", data: { ok: false } };
  const got = steps([ev("fixing"), ev("applied"), no, no, no, { kind: "rolled_back", data: { undone: true } }]);
  expect(got.map((e) => [e.kind, e.data.times])).toEqual([["applied", undefined], ["recheck", 3], ["rolled_back", undefined]]);
});

test("실행하지 못한 조치를 실행했다고 표시하지 않는다", () => {
  const got = steps([ev("fixing"), { kind: "failed", data: { why: "이미 끝난 세션" } }]);
  expect(got.map((e) => e.kind)).toEqual(["failed"]);
});

test("모르는 이벤트는 무시한다", () => {
  expect(reduce(start, { kind: "새로운것", data: {} })).toBe(start);
});

test("점검 실패와 이상 결과를 구분해 표시한다", () => {
  const c = { ...call, took_ms: 1, result: { path: "/orders", status: 503, ms: 3 } };
  expect(look({ ...c, ok: false }).mood).toBe("none");
  expect(look({ ...c, ok: true })).toEqual({ mood: "bad", text: "/orders 503, 3ms" });
});

test("대기 사유와 직전 종료 사유를 함께 표시한다", () => {
  const pods = [{ ready: false, waiting: "CrashLoopBackOff", last_exit: "OOMKilled" }];
  const l = look({ probe: "workload_check", target: "api", ok: true, took_ms: 1, result: { pods, endpoints: 0 } });
  expect(l).toEqual({ mood: "bad", text: "CrashLoopBackOff, 직전 종료 OOMKilled, 엔드포인트 0개" });
});

test("요청 경로의 순서", () => {
  const s = (id: string, depends_on: string[]) => ({ id, title: id, kind: "http", depends_on });
  expect(path([s("db", []), s("api", ["db"]), s("edge", ["api"])], "edge").map((x) => x.id)).toEqual(["edge", "api", "db"]);
});

test("원인을 알면 증거가 있는 구간, 모르면 이상이 있는 가장 안쪽 구간에서 끊는다", () => {
  const line = ["edge", "api", "db"].map((id) => ({ id, title: id, kind: "http", depends_on: [] }));
  const http = (target: string, id: number, status: number) => ({ ...call, target, id, ok: true, took_ms: 1, result: { path: "/orders", status, ms: 1 } });
  const checks = [http("edge", 1, 500), http("api", 2, 500), http("db", 3, 200)];
  expect(cutAt(line, checks, new Set([1]))).toBe(0);
  expect(cutAt(line, checks, new Set())).toBe(1);
  expect(cutAt(line, [http("edge", 1, 200)], new Set())).toBe(-1);
});
