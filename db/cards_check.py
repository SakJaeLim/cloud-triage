"""카드의 형식과 링크를 검사한다. 사용법: python db/cards_check.py [--net]"""

import collections
import concurrent.futures as cf
import pathlib
import sys
import urllib.request

HERE = pathlib.Path(__file__).parent


def cards():
    for name in ("cards_a.txt", "cards_b.txt"):
        lines = [l for l in (HERE / name).read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
        assert len(lines) % 4 == 0, f"{name}: 카드가 네 줄 단위가 아님 ({len(lines)}줄)"
        for i in range(0, len(lines), 4):
            cid, layer, cause, title, url = lines[i].split("|")
            why, check = lines[i + 2].split("|")
            yield dict(
                id=cid, layer=layer, cause=cause, title=title, url=url, symptom=lines[i + 1], why=why, check_how=check, fix=lines[i + 3]
            )


def alive(url):
    assert url.startswith("https://")
    q = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (link check)"})  # noqa: S310
    try:
        with urllib.request.urlopen(q, timeout=20) as r:  # noqa: S310
            return url, r.status, r.geturl()
    except Exception as e:
        return url, getattr(e, "code", type(e).__name__), ""


if __name__ == "__main__":
    cs = list(cards())
    ids = [c["id"] for c in cs]
    assert len(set(ids)) == len(ids), "번호가 중복됨"
    print("카드", len(cs), dict(collections.Counter(c["layer"] for c in cs)))
    print("원인별", dict(collections.Counter(c["cause"] for c in cs)))
    if "--net" in sys.argv:
        with cf.ThreadPoolExecutor(8) as ex:
            for url, st, to in ex.map(alive, sorted({c["url"] for c in cs})):
                base = lambda u: u.split("#")[0].rstrip("/").replace("/en-us/", "/")
                if st != 200 or base(to) != base(url):
                    print(st, url, "→", to)
