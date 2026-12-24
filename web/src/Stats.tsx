import { type FormEvent, useState } from "react";
import { why } from "./sse";

type Got = { state: "rows" | "empty" | "unanswerable" | "blocked" | "error"; rows?: Record<string, unknown>[]; sql?: string; why?: string };
const EXAMPLES = ["지난 7일 동안 가장 많은 원인은?", "점검별 평균 소요 시간은?", "롤백한 조치는 몇 번이야?"];
const HEAD = { rows: "", empty: "조건에 맞는 기록이 없습니다", unanswerable: "답할 수 없는 질문입니다", blocked: "차단된 질문입니다", error: "조회하지 못했습니다" };

export function Stats() {
  const [q, setQ] = useState("");
  const [got, setGot] = useState<Got>();
  const [busy, setBusy] = useState(false);

  async function ask(question: string) {
    setQ(question);
    setBusy(true);
    try {
      const r = await fetch("/api/stats", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ question }),
      });
      setGot(r.ok ? await r.json() : { state: "error", why: await why(r) });
    } catch {
      setGot({ state: "error", why: "서버에 연결할 수 없습니다" });
    }
    setBusy(false);
  }

  const cols = Object.keys(got?.rows?.[0] ?? {});
  return (
    <>
      <form
        className="ask"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          if (q.trim().length > 1) void ask(q.trim());
        }}
      >
        <label htmlFor="q">사건 기록을 질문으로 조회하세요</label>
        <div className="row">
          <input id="q" value={q} maxLength={500} onChange={(e) => setQ(e.target.value)} />
          <button type="submit" className="main" disabled={busy}>
            {busy ? "조회 중" : "조회하기"}
          </button>
        </div>
        <div className="row">
          {EXAMPLES.map((x) => (
            <button type="button" className="chip" key={x} disabled={busy} onClick={() => void ask(x)}>
              {x}
            </button>
          ))}
        </div>
      </form>
      <section className="panel" aria-live="polite" hidden={!got}>
        {got && HEAD[got.state] && <h2>{HEAD[got.state]}</h2>}
        {got?.why && <p>{got.why}</p>}
        {got?.rows && got.rows.length > 0 && (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  {cols.map((c) => (
                    <th key={c} className={typeof got.rows?.[0]?.[c] === "number" ? "num" : undefined}>
                      {c}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {got.rows.map((r, i) => (
                  <tr key={i}>
                    {cols.map((c) => (
                      <td key={c} className={typeof r[c] === "number" ? "num" : undefined}>
                        {typeof r[c] === "number" ? (r[c] as number).toLocaleString() : String(r[c] ?? "없음")}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {got?.sql && (
          <details>
            <summary>{got.state === "blocked" ? "차단한 SQL" : "실행한 SQL"}</summary>
            <pre>{got.sql}</pre>
          </details>
        )}
      </section>
    </>
  );
}
