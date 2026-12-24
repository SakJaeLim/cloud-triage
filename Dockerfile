# syntax=docker/dockerfile:1
# 화면 빌드, 의존성 설치, 실행을 단계로 나눈다. 빌드 도구와 실습 코드(lab)는 최종 이미지에 넣지 않는다
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim AS deps
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/
ENV UV_PYTHON_DOWNLOADS=0 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
# 임베딩 모델(약 120MB)은 이미지에 넣는다. 실행할 때 받으면 외부 사이트가 멈췄을 때 새 인스턴스가 시작하지 못한다
COPY triage/__init__.py triage/config.py triage/models.py triage/search.py triage/
RUN FASTEMBED_CACHE=/models .venv/bin/python -c "from triage.search import embed; embed(['준비'], 'query')" \
    && chmod -R a+rX /models

FROM python:3.12-slim AS base
WORKDIR /app
COPY --from=deps /app/.venv .venv
COPY --from=deps /models /models
COPY --from=web /web/dist web/dist
COPY triage/ triage/
COPY db/ db/
COPY catalog.yaml ./
ENV PATH=/app/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FASTEMBED_CACHE=/models HF_HUB_OFFLINE=1
USER 10001
EXPOSE 8090
CMD ["uvicorn", "triage.api:app", "--host", "0.0.0.0", "--port", "8090", "--log-level", "warning"]

# 쿠버네티스를 점검할 때만 쓴다: docker build --target kube. kubectl에서 취약점이 자주 나와 기본 이미지에는 넣지 않는다
FROM base AS kube
COPY --from=registry.k8s.io/kubectl:v1.37.4 /bin/kubectl /usr/local/bin/kubectl

FROM base
