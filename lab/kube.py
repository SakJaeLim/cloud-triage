"""주문 API만 쿠버네티스(kind)에 배포한 실습 환경. 사용법: LAB=k8s python -m lab.kube up | check | down

게이트웨이와 데이터베이스 둘은 lab/ctl.py가 로컬 프로세스로 실행한다.
도우미에는 관리자 kubeconfig를 주지 않는다. 읽기 전용 계정과 조치 전용 계정의 kubeconfig를 따로 만들어 전달한다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime

import yaml

from . import ctl

NAME, IMAGE = "triage-lab", "localhost/shop-api:1.0"
ADMIN = ctl.RT / "kube-admin.yaml"
OVERLAY = ctl.ROOT / "infra/k8s/lab"


def k(*a: str, **kw) -> str:
    return ctl.sh("kubectl", "--kubeconfig", ADMIN, *a, **kw)


def account(role: str) -> str:
    """ServiceAccount 하나만 쓰는 kubeconfig를 만든다. 토큰은 8시간 뒤 만료된다"""
    base = yaml.safe_load(ADMIN.read_text(encoding="utf-8"))
    token = k("create", "token", f"triage-{role}", "-n", "shop", "--duration=8h").strip()
    f = ctl.RT / f"kube-{role}.yaml"
    conf = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": base["clusters"],
        "users": [{"name": role, "user": {"token": token}}],
        "contexts": [{"name": role, "context": {"cluster": base["clusters"][0]["name"], "user": role, "namespace": "shop"}}],
        "current-context": role,
    }
    f.write_text(yaml.safe_dump(conf), encoding="utf-8")
    os.chmod(f, 0o600)
    return str(f)


def deploy() -> None:
    """매니페스트를 적용하고 배포가 끝날 때까지 기다린다. 장애를 해제할 때도 쓴다"""
    k("apply", "-k", OVERLAY)
    k("rollout", "status", "deployment/api", "-n", "shop", "--timeout=120s")


def up() -> None:
    ctl.init()
    [ctl.start(n) for n in ("store", "db")]
    if NAME not in ctl.sh("kind", "get", "clusters").split():
        subprocess.run(
            ["kind", "create", "cluster", "--name", NAME, "--config", ctl.ROOT / "lab/kind.yaml", "--kubeconfig", ADMIN, "--wait", "120s"],
            check=True,
        )
    ctl.sh("docker", "build", "-q", "-t", IMAGE, "-f", ctl.ROOT / "lab/shop.Dockerfile", ctl.ROOT / "lab")
    ctl.sh("kind", "load", "docker-image", IMAGE, "--name", NAME)
    wiring = json.loads((ctl.RT / "wiring.json").read_text(encoding="utf-8"))
    wiring["db"]["host"] = "host.docker.internal"  # 파드에서 본 호스트 주소
    objs = [
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "shop-wiring", "namespace": "shop"},
            "data": {"wiring.json": json.dumps(wiring)},
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": "shop-db", "namespace": "shop"},
            "stringData": {"db.txt": (ctl.RT / "secrets/db.txt").read_text(encoding="utf-8")},
        },
    ]
    k("apply", "-f", ctl.ROOT / "infra/k8s/base/namespace.yaml")
    k("apply", "-f", "-", input=yaml.safe_dump_all(objs))
    deploy()
    known = [d for d in yaml.safe_load_all(k("kustomize", str(OVERLAY))) if d["kind"] == "Service"]
    (ctl.RT / "known-service.yaml").write_text(yaml.safe_dump_all(known), encoding="utf-8")
    f = ctl.RT / "env.json"
    env = json.loads(f.read_text()) | {"TRIAGE_KUBE_PROBE": account("probe"), "TRIAGE_KUBE_RUNNER": account("runner")}
    f.write_text(json.dumps(env, indent=1))
    ctl.wait_for(ctl.WEB["api"][1])
    ctl.start("edge")
    ctl.load_cards()


REACH = """
import socket
TO = {
    "데이터베이스": ("host.docker.internal", 15632),
    "인터넷": ("1.1.1.1", 443),
    "쿠버네티스 API": ("kubernetes.default.svc", 443),
}
for what, at in TO.items():
    try:
        socket.create_connection(at, 3).close()
        print(f"  {what} {at[1]}: 연결됨")
    except OSError as e:
        print(f"  {what} {at[1]}: 차단됨({type(e).__name__})")
"""


def check() -> None:
    """권한과 복구 시험을 실행하고, 클러스터가 실제로 막는 것을 확인해 docs/evidence/kubernetes.txt에 남긴다"""

    def out(*a: str | os.PathLike) -> str:
        r = subprocess.run([str(x) for x in a], capture_output=True, text=True, cwd=ctl.ROOT)
        return (r.stdout + r.stderr).strip()

    def rights(role: str) -> str:
        lines = out("kubectl", "--kubeconfig", ctl.RT / f"kube-{role}.yaml", "auth", "can-i", "--list", "-n", "shop").splitlines()
        return "\n".join(x.rstrip() for x in lines if "selfsubject" not in x and "[/" not in x)

    admin = ("kubectl", "--kubeconfig", ADMIN, "-n", "shop")
    test = subprocess.run(
        [sys.executable, "-m", "pytest", "-m", "kube", "-q", "-s", "-p", "no:cacheprovider"], capture_output=True, text=True
    )
    said = [x for x in test.stdout.splitlines() if x.strip()]
    label = "{.metadata.labels.pod-security\\.kubernetes\\.io/enforce}"
    text = f"""쿠버네티스 실습 확인 {datetime.now().astimezone():%Y-%m-%d %H:%M %Z}

$ python -m pytest -m kube
{chr(10).join(said)}

$ kubectl auth can-i --list  (점검 계정, 네임스페이스 shop)
{rights("probe")}

$ kubectl auth can-i --list  (조치 계정)
{rights("runner")}

아웃바운드 제한(NetworkPolicy). 파드 안에서 연결을 시도한 결과
{subprocess.run([*map(str, admin), "exec", "deploy/api", "--", "python", "-c", REACH], capture_output=True, text=True).stdout.rstrip()}

파드 보안 기준(enforce): {out(*admin, "get", "ns", "shop", "-o", f"jsonpath={label}")}

루트로 실행하는 파드를 만들려고 했을 때
{out(*admin, "run", "x", "--image=busybox", "--restart=Never")[:230]}
"""
    (ctl.ROOT / "docs/evidence/kubernetes.txt").write_text(text, encoding="utf-8")
    print(text)
    sys.exit(test.returncode)


def down() -> None:
    """클러스터를 삭제하고 데이터베이스를 중지한다. 빌드한 이미지는 남는다"""
    [ctl.stop(n) for n in ("triage", "edge")]
    subprocess.run(["kind", "delete", "cluster", "--name", NAME, "--kubeconfig", ADMIN], check=True)
    [ctl.stop(n) for n in ("db", "store")]


if __name__ == "__main__":
    if not ctl.KUBE:
        sys.exit("LAB=k8s를 붙여 실행하세요")
    {"up": up, "check": check, "down": down}[sys.argv[1]]()
