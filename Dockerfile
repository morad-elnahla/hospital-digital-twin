FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HDT_HOST=0.0.0.0 \
    HDT_PORT=8000
WORKDIR /app
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system hdt \
    && useradd --system --gid hdt --home-dir /app hdt
COPY --chown=hdt:hdt . /app
RUN mkdir -p /app/runtime && chown -R hdt:hdt /app/runtime
USER hdt
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+(os.getenv('PORT') or os.getenv('HDT_PORT','8000'))+'/readyz',timeout=3).close()" || exit 1
CMD ["python", "app.py"]
