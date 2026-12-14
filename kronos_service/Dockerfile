FROM python:3.11-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple torch \
    && pip install --no-cache-dir -r /app/requirements.txt \
    && git clone --depth 1 https://github.com/shiyu-coder/Kronos.git /opt/Kronos
COPY app.py /app/app.py
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/opt/Kronos
ENV KRONOS_MODEL_ID=NeoQuasar/Kronos-mini
ENV KRONOS_TOKENIZER_ID=NeoQuasar/Kronos-Tokenizer-2k
EXPOSE 8080
CMD ["python", "/app/app.py"]
