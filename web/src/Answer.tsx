import type { Dispatch, MouseEvent } from "react";
import { Approve } from "./Approve";
import type { Ev } from "./sse";
import type { State } from "./state";

export function Answer({ s, send }: { s: State; send: Dispatch<Ev> }) {
  const [f, ...rest] = s.findings;
  const running = s.phase === "running";
  return (
    <section className="answer" aria-live="polite" aria-busy={running}>
      {f ? (
        <>
          <p className="layer">
            {f.layer} · {f.confidence}
          </p>
          <h2>{f.title}</h2>
          <p>{f.note}</p>
          <p className="refs">
            증거{" "}
            {f.evidence.map((n) => (
              <a key={n} href={`#e${n}`} onClick={(e) => flash(e, n)}>
                E{n}
              </a>
            ))}
          </p>
          {s.summary?.by === "model" && (
            <p className="told">
              <b>AI 설명</b>
              {s.summary.text}
            </p>
          )}
          {rest.length > 0 && <p>이 문제를 조치한 뒤 「{rest.map((x) => x.title).join("」, 「")}」도 확인해야 합니다.</p>}
        </>
      ) : running ? (
        <h2>점검하는 중입니다</h2>
      ) : (
        s.summary && (
          <>
            <h2>원인을 찾지 못했습니다</h2>
            <p>{s.summary.text.replace(/^원인을 찾지 못했습니다\.\s*/, "")}</p>
          </>
        )
      )}

      {s.proposal && s.incident && <Approve key={s.proposal.digest} s={s} p={s.proposal} incident={s.incident} send={send} />}

      {s.cards.length > 0 && (
        <details open={!s.proposal}>
          <summary>비슷한 사례와 공식 문서 {s.cards.length}개</summary>
          <ul className="cards">
            {s.cards.map((c) => (
              <li key={c.id}>
                <h3>{c.title}</h3>
                <p>{c.why}</p>
                <p>
                  <b>확인 방법</b> {c.check_how}
                </p>
                <p>
                  <b>조치</b> {c.fix}
                </p>
                <a href={c.url} target="_blank" rel="noreferrer">
                  {new URL(c.url).hostname}
                </a>
              </li>
            ))}
          </ul>
        </details>
      )}

      {s.missing.length > 0 && (
        <div className="missing">
          <h3>확인하지 못한 항목</h3>
          <ul>
            {s.missing.map((m) => (
              <li key={m}>{m}</li>
            ))}
          </ul>
        </div>
      )}
      {s.ms !== undefined && <p className="time">진단 시간 {(s.ms / 1000).toFixed(1)}초</p>}
    </section>
  );
}

/** URL의 #은 화면 전환에 쓰므로 직접 스크롤한다 */
function flash(e: MouseEvent, n: number) {
  e.preventDefault();
  const row = document.getElementById(`e${n}`);
  row?.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  row?.classList.remove("flash");
  requestAnimationFrame(() => row?.classList.add("flash"));
}
