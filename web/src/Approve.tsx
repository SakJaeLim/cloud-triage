import { type Dispatch, type FormEvent, useState } from "react";
import { type Ev, stream, why } from "./sse";
import { type Proposal, type State, steps } from "./state";

/** 조치 하나를 승인하고 결과를 표시한다. 승인 토큰은 어디에도 저장하지 않는다 */
export function Approve({ s, p, incident, send }: { s: State; p: Proposal; incident: string; send: Dispatch<Ev> }) {
  const [token, setToken] = useState("");
  const [error, setError] = useState("");
  const [asked, setAsked] = useState(false);

  async function go(e: FormEvent) {
    e.preventDefault();
    if (!/^[\x21-\x7e]+$/.test(token)) return setError("승인 토큰에는 영문, 숫자, 기호만 쓸 수 있습니다");
    setError("");
    setAsked(true);
    try {
      const r = await fetch("/api/approvals", {
        method: "POST",
        headers: { "content-type": "application/json", authorization: `Bearer ${token}` },
        body: JSON.stringify({ incident, digest: p.digest }),
      });
      if (!r.ok) throw new Error(await why(r));
      await stream(`/api/approvals/${(await r.json()).approval}/run`, { token }, send);
    } catch (e) {
      setError((e as Error).message);
      setAsked(false);
    }
  }

  const last = s.fix.at(-1);
  return (
    <div className="fix">
      <h3>{p.title}</h3>
      <dl>
        <dt>변경 내용</dt>
        <dd>{p.effect}</dd>
        <dt>롤백</dt>
        <dd>{p.undo}</dd>
      </dl>
      {!last && (
        <form onSubmit={go}>
          <label htmlFor="token">승인 토큰</label>
          <div className="row">
            <input
              id="token"
              type="password"
              autoComplete="off"
              required
              value={token}
              onChange={(e) => setToken(e.target.value)}
              aria-describedby="rule"
            />
            <button type="submit" className="main" disabled={asked}>
              승인하고 실행
            </button>
          </div>
          <p id="rule" className="hint">
            이 조치에만 유효하고, 10분 안에 한 번만 사용할 수 있습니다.
          </p>
          {error && (
            <p className="alert" role="alert">
              {error}
            </p>
          )}
        </form>
      )}
      {last && (
        <ol className="steps">
          {steps(s.fix).map((e, i) => (
            <li key={i} className={e.kind}>
              {say(e)}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function say({ kind, data: d }: Ev): string {
  switch (kind) {
    case "fixing":
      return "조치를 실행하는 중입니다.";
    case "applied":
      return "조치를 실행했습니다. 같은 점검을 다시 실행합니다.";
    case "recheck":
      return d.ok ? "재점검 결과 이 원인이 해소됐습니다." : `${d.times}번 재점검했지만 아직 해소되지 않았습니다.`;
    case "resolved":
      return `해결됐습니다. ${d.seconds}초 걸렸습니다.`;
    case "next":
      return "이 원인은 해소됐지만 다른 원인이 남아 있습니다. 다시 진단해 주세요.";
    case "rolled_back":
      return d.undone ? "개선되지 않아 조치 전 상태로 롤백했습니다." : "개선되지 않았습니다. 이 조치는 롤백할 내용이 없습니다.";
    case "failed":
      return `조치를 실행하지 못했습니다(${d.why}). 다시 진단해 주세요.`;
    case "refused":
      return `승인을 사용할 수 없습니다. ${d.why}`;
    default:
      return kind;
  }
}
