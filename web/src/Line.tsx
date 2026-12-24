import { type Check, cutAt, look, PROBE, type Service, type State, same, waiting } from "./state";

const ORDER = ["name_check", "port_check", "workload_check", "http_check", "db_check"];
const by = (a: { probe: string }, b: { probe: string }) => ORDER.indexOf(a.probe) - ORDER.indexOf(b.probe);

/** 요청 경로. 장애 지점에서 선이 끊긴다 */
export function Line({ s, services }: { s: State; services: Service[] }) {
  const proof = new Set(s.findings[0]?.evidence);
  const cut = cutAt(services, s.checks, proof);
  const left = waiting(s);
  const healed = s.fix.some((e) => e.kind === "resolved");

  return (
    <section className="line" aria-label="요청 경로">
      <h2>요청 경로</h2>
      <ol>
        <li className="stop from">
          <h3>브라우저</h3>
        </li>
        {services.map((x, i) => {
          const mine = s.checks.filter((c) => c.target === x.id).sort(by);
          const wait = left.filter((c) => c.target === x.id).sort(by);
          const state = cut < 0 || healed ? (left.length ? "wait" : "ok") : i < cut ? "ok" : i === cut ? "bad" : "after";
          return (
            <li key={x.id} className={`stop ${state}`}>
              <h3>
                {x.title}
                {state === "bad" && <span className="tag">{proof.size ? "장애 지점" : "이상 확인"}</span>}
                {healed && i === cut && <span className="tag good">조치 완료</span>}
              </h3>
              <ul>
                {mine.map((c) => (
                  <Row
                    key={`${c.probe}${c.path}${c.id ?? c.took_ms}`}
                    c={c}
                    now={s.after?.find((a) => same(a, c))}
                    proof={proof.has(c.id ?? -1)}
                  />
                ))}
                {wait.map((c) => (
                  <li key={`${c.probe}${c.path}`} className="check wait">
                    <span className="what">{PROBE[c.probe]}</span>
                    <span>{c.path ?? ""} 확인 중</span>
                  </li>
                ))}
              </ul>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

const SIGN = { ok: "정상", bad: "이상", none: "확인 불가" };

/** 재점검 값이 있으면 그것을 먼저 표시하고, 달라진 항목에는 조치 전 값을 함께 표시한다. 증거 번호는 항상 옆에 있는 값의 번호다 */
function Row({ c, now, proof }: { c: Check; now?: Check; proof: boolean }) {
  const was = look(c);
  const l = now ? look(now) : was;
  const good = proof && now && l.mood === "ok";
  const muchFaster = c.probe === "http_check" && now && c.result.ms - now.result.ms > 20 && now.result.ms < c.result.ms / 2;
  return (
    <li id={c.id ? `e${c.id}` : undefined} className={`check ${l.mood}${proof ? (good ? " healed" : " proof") : ""}`}>
      <span className="what">{PROBE[c.probe]}</span>
      <span>
        <i role="img" aria-label={SIGN[l.mood]} />
        {l.text}
        {now && (proof || was.mood !== l.mood || muchFaster) && (
          <small>
            조치 전 E{c.id}: {was.text}
          </small>
        )}
      </span>
      {c.id && <span className="no">E{now?.id ?? c.id}</span>}
    </li>
  );
}
