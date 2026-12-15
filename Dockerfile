FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright

WORKDIR /app

COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 tzdata xvfb x11vnc novnc websockify \
    && pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home painel \
    && mkdir -p /app/data /app/output \
    && chown painel:painel /app/data /app/output

COPY src ./src
COPY profile/template_cv.html ./profile/template_cv.html

USER painel
EXPOSE 5000
CMD ["waitress-serve", "--listen=0.0.0.0:5000", "--call", "painel:criar_app"]
