FROM python:3.12-slim-bookworm
ENV BIND=0.0.0.0 DB_PATH=/data/stats.db PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
RUN pip install --no-cache-dir playwright==1.55.0 "aiohttp>=3.12,<4" && playwright install --with-deps --only-shell chromium && useradd -m runner && mkdir -p /data && chown runner /data
WORKDIR /app
COPY server.py index.html ./
USER runner
EXPOSE 8080
CMD ["python","server.py"]
