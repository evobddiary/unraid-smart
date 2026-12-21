FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY smart_dashboard /app/smart_dashboard
LABEL io.codex.unraid-smart.direct-reader=v1 io.codex.unraid-smart.web-ui=v1
RUN apt-get update \
    && apt-get install -y --no-install-recommends smartmontools tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 -m 0700 /data \
    && install -o 10001 -g 10001 -m 0600 /dev/null /data/.initialized
USER 10001:10001
HEALTHCHECK --interval=10s --timeout=4s --retries=3 CMD ["python", "-m", "smart_dashboard", "health"]
CMD ["python", "-m", "smart_dashboard.direct"]
