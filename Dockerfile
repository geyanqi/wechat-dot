FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY wechat_dot/ ./wechat_dot/
USER 65532:65532

ENTRYPOINT ["python", "-m", "wechat_dot"]
