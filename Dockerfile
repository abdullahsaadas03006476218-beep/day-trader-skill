FROM python:3.12-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir cryptography
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "-m", "railway_app.server"]
