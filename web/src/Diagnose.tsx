import { type FormEvent, useReducer, useRef } from "react";
import { Answer } from "./Answer";
import { Line } from "./Line";
import { stream } from "./sse";
import { path, reduce, type Service, start } from "./state";

const EXAMPLES = ["주문 화면이 503이에요", "매출 보고서만 안 열려요", "주문 API가 connection refused로 떨어져요"];

export function Diagnose({ cat }: { cat: { entry: string; services: Service[] } }) {
  const [s, send] = useReducer(reduce, start);
  const box = useRef<HTMLTextAreaElement>(null);
  const busy = s.phase === "running" || s.phase === "fixing";

  async function ask(symptom: string, target?: string) {
    send({ kind: "begin", data: { symptom } });
    try {
      await stream("/api/incidents", { body: { symptom, target, key: crypto.randomUUID() } }, send);
    } catch (e) {
      send({ kind: "error", data: { why: `진단 결과를 받지 못했습니다. ${(e as Error).message}` } });
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const text = box.current!.value.trim();
    if (text.length < 2) return box.current!.focus();
    void ask(text);
  }

  return (
    <>
      <form className="ask" onSubmit={submit}>
        <label htmlFor="symptom">어떤 장애가 발생했나요?</label>
        <textarea
          id="symptom"
          ref={box}
          rows={3}
          maxLength={4000}
          placeholder="오류 메시지나 로그를 그대로 붙여 넣어도 됩니다. 비밀번호와 키는 저장하기 전에 마스킹합니다."
        />
        <div className="row">
          <button type="submit" className="main" disabled={busy}>
            {s.phase === "running" ? "진단 중" : "진단하기"}
          </button>
          {s.phase === "idle" &&
            EXAMPLES.map((x) => (
              <button
                type="button"
                className="chip"
                key={x}
                onClick={() => {
                  box.current!.value = x;
                  void ask(x);
                }}
              >
                {x}
              </button>
            ))}
        </div>
      </form>

      {s.error && (
        <p className="alert" role="alert">
          {s.error}
        </p>
      )}

      {s.phase === "asking" && (
        <section className="panel">
          <h2>{s.question}</h2>
          <div className="row">
            {s.choices.map((c) => (
              <button type="button" key={c.id} onClick={() => void ask(s.symptom ?? box.current!.value, c.id)}>
                {c.title}
              </button>
            ))}
          </div>
        </section>
      )}

      {s.phase === "idle" && <Idle />}
      {s.planned.length > 0 && (
        <div className="split">
          <Line s={s} services={path(cat.services, cat.entry)} />
          <Answer s={s} send={send} />
        </div>
      )}
    </>
  );
}

function Idle() {
  return (
    <section className="intro">
      <h2>게이트웨이부터 데이터베이스까지 요청 경로를 점검합니다</h2>
      <ol>
        <li>
          <b>읽기 전용 점검</b>을 병렬로 실행합니다.
        </li>
        <li>
          장애가 시작된 지점을 <b>증거 번호</b>와 함께 표시하고, 비슷한 사례와 공식 문서를 연결합니다.
        </li>
        <li>
          <b>승인받은 조치만</b> 실행합니다. 같은 점검을 다시 실행해 개선되지 않으면 롤백합니다.
        </li>
      </ol>
    </section>
  );
}
