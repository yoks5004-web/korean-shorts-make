# Render 배포용: Python + FFmpeg + 한국어 글꼴(Noto CJK)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=10000

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-noto-cjk fontconfig ca-certificates \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY shorts_maker ./shorts_maker
COPY webapp ./webapp
COPY wsgi.py .

RUN useradd --create-home appuser && mkdir -p /tmp/korean-shorts-data && chown appuser /tmp/korean-shorts-data
USER appuser

EXPOSE 10000
# 작업 목록을 메모리에 두므로 worker는 반드시 1개, 대신 스레드로 여러 요청을 처리합니다.
CMD gunicorn wsgi:app --bind 0.0.0.0:${PORT} --workers 1 --threads 8 --timeout 120 --access-logfile -
