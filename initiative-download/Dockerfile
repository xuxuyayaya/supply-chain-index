FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-zenhei && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir reportlab==4.4.9
WORKDIR /app
COPY initiative-download/server.py initiative-download/content.json initiative-download/heading-font.b64 initiative-download/heading-font-license.txt ./
CMD ["python", "server.py"]
