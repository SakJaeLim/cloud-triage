import { useEffect, useState } from "react";

type Row = { id: string; opened_at: string; title: string | null; status: string; symptom: string; total_ms: number | null };
type Audit = { lines: number; ok: boolean; broken: { seq: number; reason: string } | null };
const STATUS: Record<string, string> = {
  open: "점검 중",
  asking: "질문 대기",
  diagnosed: "원인 확인",
  fixing: "조치 중",
  resolved: "해결",
  rolled_back: "롤백",
  gave_up: "원인 미확인",
};
const when = new Intl.DateTimeFormat("ko", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });

export function Ledger() {
  const [rows, setRows] = useState<Row[]>();
  const [audit, setAudit] = useState<Audit>();
  const [down, setDown] = useState(false);

  useEffect(() => {
    const get = (u: string) => fetch(u).then((r) => (r.ok ? r.json() : Promise.reject()));
    Promise.all([get("/api/incidents"), get("/api/audit")])
      .then(([r, a]) => {
        setRows(r);
        setAudit(a);
      })
      .catch(() => setDown(true));
  }, []);

  if (down) return <p className="alert">기록을 불러오지 못했습니다. 잠시 뒤 다시 시도해 주세요.</p>;
  if (!rows || !audit) return <p>기록을 불러오는 중입니다.</p>;
  return (
    <>
      <p className={audit.ok ? "sealed" : "alert"}>
        {audit.ok
          ? `감사 로그 ${audit.lines.toLocaleString()}건의 해시 체인을 검증했습니다. 변조된 기록이 없습니다.`
          : `감사 로그 ${audit.broken?.seq}번에서 해시 체인이 끊겼습니다: ${audit.broken?.reason}`}
      </p>
      {rows.length === 0 ? (
        <p>접수된 사건이 없습니다.</p>
      ) : (
        <ul className="log">
          {rows.map((r) => (
            <li key={r.id}>
              <h3>{r.title ?? (r.status === "asking" ? "대상 서비스 확인이 필요합니다" : "원인을 찾지 못했습니다")}</h3>
              <p>{r.symptom}</p>
              <p className="meta">
                <span>{when.format(new Date(r.opened_at))}</span>
                <span className={r.status}>{STATUS[r.status] ?? r.status}</span>
                {r.total_ms !== null && r.status !== "asking" && <span>진단 {(r.total_ms / 1000).toFixed(1)}초</span>}
              </p>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
