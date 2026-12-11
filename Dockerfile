# AI-for-RAN Resilience — web dashboard image.
#
# Fully self-contained: the framework runtime packages are vendored into ./framework
# (see framework/VENDORED.txt) and copied into the image, so this builds and runs on
# any device with Docker — no external directory required.
FROM python:3.12-slim

# Faster, quieter Python in a container.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app:/app/framework

WORKDIR /app

# Install dependencies first for better layer caching.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# The vendored framework runtime + the web app package.
COPY framework ./framework
COPY app ./app

EXPOSE 8080

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
