# Crosscheck application image. Your data lives in /data (mounted from the host).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CROSSCHECK_DATA_DIR=/data \
    CROSSCHECK_HOST=0.0.0.0 \
    CROSSCHECK_PORT=8000

WORKDIR /app
COPY pyproject.toml ./
COPY crosscheck ./crosscheck
RUN pip install --no-cache-dir . \
 && useradd --create-home --uid 1000 crosscheck \
 && mkdir -p /data

# Start as root only to hand the mounted data folder to the app user, then drop privileges.
ENTRYPOINT ["/bin/sh", "-c", "chown -R crosscheck:crosscheck /data && exec setpriv --reuid=crosscheck --regid=crosscheck --init-groups \"$@\"", "--"]
CMD ["crosscheck"]

EXPOSE 8000
