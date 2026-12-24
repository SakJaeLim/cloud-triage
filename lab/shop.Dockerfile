# 점검 대상 주문 API. 쿠버네티스 실습에서만 쓴다
FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir --disable-pip-version-check fastapi==0.168.4 uvicorn==0.58.0 "psycopg[binary]==3.3.11" psycopg-pool==3.3.4
COPY shop.py ./
USER 10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8081
CMD ["uvicorn", "shop:app", "--host", "0.0.0.0", "--port", "8081", "--log-level", "warning"]
