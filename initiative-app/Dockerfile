FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-zenhei && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY initiative-app/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY initiative-download/server.py initiative-download/content.json initiative-download/heading-font.b64 initiative-download/heading-font-license.txt /app/initiative-download/
COPY initiative-app /app/initiative-app/
WORKDIR /app/initiative-app
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 24 --timeout 60 --access-logfile /dev/null 'app:create_app()'"]
