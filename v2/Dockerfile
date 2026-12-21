FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
COPY pyproject.toml ./
RUN pip install --no-cache-dir \
    fastapi==0.128.2 uvicorn==0.48.0 playwright==1.66.0 pydantic==2.13.5 \
    httpx==0.28.1 websockets==15.0.1
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    xvfb xauth x11vnc novnc websockify openbox util-linux openssl \
    && rm -rf /var/lib/apt/lists/*
RUN python -m playwright install chromium
RUN python -c "import urllib.request; urllib.request.urlretrieve('https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb', '/tmp/google-chrome.deb')" \
    && apt-get update && apt-get install -y --no-install-recommends /tmp/google-chrome.deb \
    && rm -f /tmp/google-chrome.deb && rm -rf /var/lib/apt/lists/*
COPY gateway ./gateway
RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 gateway \
    && mkdir -p /data/profiles && chown -R gateway:gateway /data && chmod 700 /data /data/profiles
COPY entrypoint.sh /app/entrypoint.sh
RUN chmod 755 /app/entrypoint.sh
USER gateway
EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["api"]
