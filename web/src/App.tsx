import { useEffect, useState } from "react";
import { Diagnose } from "./Diagnose";
import { Ledger } from "./Ledger";
import type { Service } from "./state";
import { Stats } from "./Stats";

const TABS = { diagnose: "진단", stats: "통계", ledger: "기록" } as const;
type Tab = keyof typeof TABS;
const here = (): Tab => (location.hash.slice(1) in TABS ? (location.hash.slice(1) as Tab) : "diagnose");

export function App() {
  const [tab, setTab] = useState<Tab>(here);
  const [cat, setCat] = useState<{ entry: string; services: Service[] }>({ entry: "", services: [] });
  const [down, setDown] = useState(false);

  useEffect(() => {
    const go = () => setTab(here());
    addEventListener("hashchange", go);
    fetch("/api/catalog")
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setCat)
      .catch(() => setDown(true));
    return () => removeEventListener("hashchange", go);
  }, []);

  return (
    <>
      <header className="top">
        <a className="name" href="#diagnose">
          어디서 막혔나
        </a>
        <nav aria-label="화면">
          {(Object.keys(TABS) as Tab[]).map((k) => (
            <a key={k} href={`#${k}`} aria-current={tab === k ? "page" : undefined}>
              {TABS[k]}
            </a>
          ))}
        </nav>
      </header>
      <main>
        {down && <p className="alert">서버에 연결할 수 없습니다. 서버가 실행 중인지 확인해 주세요.</p>}
        {/* 다른 화면을 보는 동안에도 진단이 이어지도록 숨기기만 한다 */}
        <div hidden={tab !== "diagnose"}>
          <Diagnose cat={cat} />
        </div>
        {tab === "stats" && <Stats />}
        {tab === "ledger" && <Ledger />}
      </main>
    </>
  );
}
