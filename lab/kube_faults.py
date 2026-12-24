"""쿠버네티스 장애 4가지. 사용법: LAB=k8s python -m lab.kube_faults list | inject 이름 | clear

관리자가 수동으로 잘못 변경한 상황을 재현한다. 주입한 뒤 그 장애가 클러스터에 나타날 때까지 기다린다.
"""

from __future__ import annotations

import json
import sys
import time

from .faults import Fault
from .kube import deploy, k


def pods() -> list[dict]:
    return json.loads(k("get", "pods", "-n", "shop", "-l", "app.kubernetes.io/instance=api", "-o", "json"))["items"]


def until(what: str, ok, s: float = 60) -> None:
    end = time.time() + s
    while not ok():
        if time.time() > end:
            raise RuntimeError(f"{what}이(가) {s:.0f}초 안에 나타나지 않음")
        time.sleep(1)


def states(p: dict) -> list[dict]:
    return p.get("status", {}).get("containerStatuses", [])


def patch(kind: str, body: dict) -> None:
    k("patch", kind, "api", "-n", "shop", "--type", "strategic", "-p", json.dumps(body))


def container(**v) -> dict:
    return {"spec": {"template": {"spec": {"containers": [{"name": "api", **v}]}}}}


def bad_image() -> None:
    patch("deployment", container(image="localhost/shop-api:1.1-rc"))
    until(
        "이미지 오류",
        lambda: any(
            s.get("state", {}).get("waiting", {}).get("reason") in ("ErrImagePull", "ImagePullBackOff") for p in pods() for s in states(p)
        ),
    )


def small_memory() -> None:
    patch("deployment", container(resources={"requests": {"memory": "24Mi"}, "limits": {"memory": "32Mi"}}))
    dead = lambda s: (
        "OOMKilled" in (s.get("lastState", {}).get("terminated", {}).get("reason"), s.get("state", {}).get("terminated", {}).get("reason"))
    )
    until("OOMKilled", lambda: any(s.get("restartCount", 0) > 0 and dead(s) for p in pods() for s in states(p)))


def wrong_label() -> None:
    patch("service", {"spec": {"selector": {"app": "api-v2"}}})
    path = "{.items[*].endpoints[*].addresses[0]}"
    until(
        "빈 엔드포인트",
        lambda: not k("get", "endpointslices", "-n", "shop", "-l", "kubernetes.io/service-name=api", "-o", f"jsonpath={path}").strip(),
    )


def wrong_check() -> None:
    patch(
        "deployment", container(readinessProbe={"httpGet": {"path": "/ready", "port": "http"}, "periodSeconds": 2, "failureThreshold": 2})
    )
    failed = lambda: (
        "Readiness probe failed"
        in k("get", "events", "-n", "shop", "--field-selector", "reason=Unhealthy", "-o", "jsonpath={.items[*].message}")
    )
    until("readiness 프로브 실패", lambda: failed() and any(s.get("started") and not s.get("ready") for p in pods() for s in states(p)))
    time.sleep(12)  # 방금 시작한 파드와 멈춘 파드를 구분하려면 시간이 지나야 한다


FAULTS = {
    f.cause: f
    for f in [
        Fault(
            "image_pull",
            bad_image,
            [
                "주문 API 새 버전을 배포했는데 화면은 계속 예전 버전이에요",
                "주문 API 배포가 10분째 끝나지 않아요. 서비스는 되긴 해요",
                "주문 쪽 롤아웃이 progressing에서 멈춰 있습니다",
            ],
        ),
        Fault(
            "oom_killed",
            small_memory,
            [
                "주문 API 새 파드가 떴다가 계속 다시 시작돼요",
                "주문 API 설정을 바꿔 배포한 뒤로 CrashLoopBackOff가 보여요",
                "주문 파드의 재시작 횟수가 계속 올라가요. 로그에는 별 내용이 없어요",
            ],
        ),
        Fault(
            "selector_mismatch",
            wrong_label,
            [
                "주문 화면이 전부 안 열려요. 그런데 파드는 다 떠 있대요",
                "배포 스크립트를 손본 뒤로 주문 API가 응답을 안 해요",
                "주문 목록에 502가 떠요. 파드 상태는 Running이에요",
            ],
        ),
        Fault(
            "pod_not_ready",
            wrong_check,
            [
                "주문 API 새 파드가 0/1에서 멈춰 있어요",
                "주문 API를 배포했는데 새 파드가 한참 동안 준비가 안 돼요. 죽지는 않아요",
                "주문 배포가 시간 초과로 실패했어요. 파드는 Running인데요",
            ],
        ),
    ]
}


def clear() -> None:
    deploy()
    until("이전 파드 정리", lambda: len(pods()) == 2)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "list"
    if what == "list":
        print("\n".join(FAULTS))
    elif what == "clear":
        clear()
    else:
        FAULTS[sys.argv[2]].inject()
