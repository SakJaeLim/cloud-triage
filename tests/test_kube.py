"""쿠버네티스 실습(kind)에서 확인하는 것: 두 계정의 권한, 장애 4가지의 진단부터 재점검까지, 그동안의 서비스 요청.

실행: LAB=k8s python -m lab.kube up 뒤에 LAB=k8s python -m pytest -m kube
"""

from __future__ import annotations

import os
import subprocess
import threading
import time

import httpx
import pytest
from test_requirements import diagnose

from lab import ctl
from triage import fix, store

pytestmark = [pytest.mark.kube, pytest.mark.skipif(not ctl.KUBE, reason="LAB=k8s가 아님")]


def as_(role: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["kubectl", "--kubeconfig", os.environ[f"TRIAGE_KUBE_{role}"], "-n", "shop", *args], capture_output=True, text=True
    )


# ── 권한. 할 수 없는 일은 실제로 시도해서 API 서버가 거절하는지 본다
DENIED = [
    ("PROBE", ["get", "secret", "shop-db"]),
    ("PROBE", ["get", "configmap", "shop-wiring"]),
    ("PROBE", ["delete", "pod", "-l", "app.kubernetes.io/instance=api"]),
    ("PROBE", ["patch", "service", "api", "-p", '{"spec":{"selector":{"app":"x"}}}']),
    ("PROBE", ["patch", "deployment", "api", "-p", '{"spec":{"replicas":0}}']),
    ("PROBE", ["create", "token", "triage-runner"]),
    ("RUNNER", ["get", "secret", "shop-db"]),
    ("RUNNER", ["delete", "deployment", "api"]),
    ("RUNNER", ["patch", "networkpolicy", "api", "-p", '{"spec":{"egress":[{}]}}']),
    ("RUNNER", ["create", "deployment", "x", "--image=busybox"]),
    ("RUNNER", ["get", "pods", "-n", "kube-system"]),
]


@pytest.mark.parametrize("role,args", DENIED, ids=[f"{r}-{a[0]}-{a[1]}" for r, a in DENIED])
def test_account_is_refused(role, args):
    r = as_(role, *args)
    assert r.returncode and "forbidden" in r.stderr.lower(), r.stdout + r.stderr


def test_accounts_can_do_their_job():
    assert as_("PROBE", "get", "pods,services,endpointslices,events").returncode == 0
    for kind in ("deployment", "service"):
        assert as_("RUNNER", "auth", "can-i", "patch", f"{kind}/api").stdout.strip() == "yes"


# ── 장애
class Users(threading.Thread):
    """장애와 조치가 진행되는 동안 주문 API를 계속 호출하는 사용자. 요청마다 새 연결을 맺는다"""

    def __init__(self):
        super().__init__(daemon=True)
        self.ok, self.bad, self.stop = 0, [], threading.Event()

    def run(self):
        while not self.stop.is_set():
            try:
                code = httpx.get(f"http://127.0.0.1:{ctl.WEB['api'][1]}/orders", timeout=3).status_code
            except httpx.HTTPError as e:
                code = type(e).__name__
            if code == 200:
                self.ok += 1
            else:
                self.bad.append(code)
            time.sleep(0.05)


@pytest.fixture
def kube():
    from lab import kube_faults

    kube_faults.clear()
    yield kube_faults
    kube_faults.clear()


@pytest.mark.parametrize("cause", ["image_pull", "oom_killed", "pod_not_ready", "selector_mismatch"])
async def test_diagnose_fix_recheck(kube, ready, cause):
    users = Users()
    users.start()
    try:
        kube.FAULTS[cause].inject()
        t = time.monotonic()
        iid, out, _ = await diagnose(kube.FAULTS[cause].symptoms[0])
        found = time.monotonic() - t
        assert out["findings"][0].cause == cause
        p = out["proposal"]
        a = (await store.approve(iid, p.action, p.params, "당직자"))["id"]
        t = time.monotonic()
        ev = [d async for d in fix.run(a)]
        assert ev[-1]["kind"] == "resolved", ev[-1]
        fixed = time.monotonic() - t
    finally:
        users.stop.set()
        users.join()
    print(
        f"\n{cause}: 진단 {found:.1f}초, {p.title}, 재점검까지 {fixed:.1f}초, 요청 {users.ok + len(users.bad)}건 중 실패 {len(users.bad)}건"
    )
    if cause != "selector_mismatch":  # 나머지 셋은 새 파드만 고장나고 이전 파드가 계속 응답해야 한다
        assert not users.bad, users.bad[:5]
