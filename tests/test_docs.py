"""문서에 적은 숫자가 결과 파일과 같은지, 링크가 가리키는 파일이 있는지 확인한다"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]


def out(name: str) -> dict:
    return json.loads((ROOT / "eval/out" / f"{name}.json").read_text(encoding="utf-8"))["요약"]


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def sec(ms: float) -> str:
    return f"{ms / 1000:.1f}초"


def test_eval_report_matches_the_results():
    text = read("docs/04_eval.md")
    faults, base, lat, load, before = (out(n) for n in ("faults", "baseline", "latency", "load", "load_before"))
    sql, ret = out("nl2sql"), out("retrieval")
    steps = lat["단계별 완료 시각_ms"]
    for said in (
        f"| {faults['정답']} |",
        f"| 모델, 증상과 증거를 봄 | {base['모델(증상+증거)']['정답']} |",
        f"| 진단 한 건 p95 | 20초 이하 | {sec(lat['단건_ms']['p95'])} |",
        f"| 정답 {before['원인 판정 정답 비율']:.0%}, 중앙값 {sec(before['전체 완료_ms']['중앙값'])} "
        f"| 정답 {load['원인 판정 정답 비율']:.0%}, {sec(load['전체 완료_ms']['중앙값'])} |",
        f"| {sql['개발 세트']['실행 정확도']} | {sql['검증 세트']['실행 정확도']} |",
        f"| **{ret['하이브리드(RRF)']['Recall@1']:.3f}** | **{ret['하이브리드(RRF)']['Recall@5']:.3f}** |",
        *(f"| {a} | {steps[b]:,}ms |" for a, b in (("점검", "점검"), ("판정", "판정"), ("AI 설명", "설명"), ("조치 제안", "조치 제안"))),
    ):
        assert said in text, said


def test_every_repair_is_reported_as_measured():
    text = read("docs/04_eval.md")
    rows = json.loads(read("eval/out/fixes.json"))["상세"]
    for r in rows:
        before, after = (r[k].split(" ", 1) for k in ("전", "후"))
        assert f"| {r['조치']} | `{before[0]}` {before[1]} | {after[1]} | {r['재점검까지_초']}초 |" in text, r["장애"]
    assert f"로컬 장애 {len(rows)}가지 가운데 {sum(r['결과'] == 'resolved' for r in rows)}가지가 복구됐습니다" in text


def test_readme_uses_the_same_numbers():
    text, base, fixes = read("README.md"), out("baseline"), out("fixes")
    before, load, unknown = out("load_before"), out("load"), out("unknown")
    first = out("nl2sql_ablation")["뷰 이름만 / 검증 세트"]["실행 정확도"]
    model, rules = (base[k]["정답"].split("/")[0] for k in ("모델(증상+증거)", "규칙(증거)"))
    for said in (
        f"언어 모델이 고름 {model}건 | 규칙이 정함 {rules}건 |",
        f"| {before['원인 판정 정답 비율']:.0%} | {load['원인 판정 정답 비율']:.0%} |",
        f"| {first} | {out('nl2sql')['검증 세트']['실행 정확도']} |",
        f"로컬 장애 {fixes['장애']}가지와",
        f"원인 목록에 없는 장애 {unknown['신고']}건에는",
    ):
        assert said in text, said
    assert fixes["복구 비율"] == 1 and unknown["틀린 원인을 낸 경우"] == 0


def test_other_documents_use_the_same_numbers():
    lat, load = out("latency"), out("load")
    done = load["전체 완료_ms"]
    for name in ("docs/05_operate.md", "docs/adr/009-share-probes.md"):
        assert f"| {sec(done['중앙값'])} |" in read(name) and f"| {sec(done['p95'])} |" in read(name), name
    assert f"중앙값 {sec(lat['단건_ms']['중앙값'])}, p95 {sec(lat['단건_ms']['p95'])}" in read("docs/governance/model-card.md")
    assert f"측정값은 {sec(lat['단건_ms']['p95'])}" in read("docs/05_operate.md")
    assert f"최대 {sec(lat['동시 요청_ms']['동시 5건']['최대'])}" in read("docs/adr/004-separate-store.md")


def test_evidence_is_quoted_correctly():
    kube, box = read("docs/evidence/kubernetes.txt"), read("docs/evidence/container.txt")
    safe = [(int(a), int(b)) for a, b in re.findall(r"(?:롤백하기|올리기), 재점검까지 [\d.]+초, 요청 (\d+)건 중 실패 (\d+)건", kube)]
    assert len(safe) == 3
    assert f"서비스 요청 {sum(a for a, _ in safe)}건 중 실패는 {sum(b for _, b in safe)}건" in read("docs/04_eval.md")
    assert box.count("PASS") == 2 and "FAIL" not in box
    scan = read("docs/evidence/image_scan.txt")
    before, after = re.search(r"kubectl +HIGH (\d+)건", scan)[1], re.search(r"수정판이 있는 취약점 (\d+)건, 종료 코드 0", scan)[1]
    assert f"수정 가능한 HIGH 취약점 {before}건 | trivy. kubectl을 분리해 {after}건" in read("docs/04_eval.md")
    assert f"HIGH 취약점 {before}건이 모두 kubectl에서 나왔다. 분리한 뒤 기본 이미지는 {after}건" in read("docs/03_tasks.md")
    base, kube_left = re.search(r"Debian 13.8\) +HIGH (\d+)건", scan)[1], re.search(r"kubectl 1.37.4 +HIGH (\d+)건", scan)[1]
    assert f"HIGH 취약점이 {base}건 있습니다" in read("docs/04_eval.md") and f"HIGH 취약점이 {kube_left}건 있습니다" in read(
        "docs/04_eval.md"
    )
    faults = out("faults")
    assert f"| 설명이 검사를 통과한 비율 | {faults['AI 설명 채택']} |" in read("docs/governance/model-card.md")


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_links_and_images_exist(doc):
    text = doc.read_text(encoding="utf-8")
    assert "@@" not in text
    for link in re.findall(r"\]\(([^)#\s]+)", text):
        if not link.startswith(("http", "mailto:")):
            assert (doc.parent / link).exists(), link
