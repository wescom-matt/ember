# Test/staging image of Ember for the K3s cluster. No GPU or Ollama inside.
# Plain HTTP: ember serve exits unless TLS is set or EMBER_SECURE_COOKIES=0.
# The key file is on /data because uid 10001 has no home and the root filesystem is read-only.
# EMBER_SIGNUP=open: a test copy starts empty, with no admin to hand out an invite code.
# Pinned by digest. To take security updates: look up the new digest for 3.12-slim and change it here.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    EMBER_HOST=0.0.0.0 EMBER_PORT=8600 EMBER_DATA_DIR=/data \
    EMBER_SECURE_COOKIES=0 EMBER_SECRET_KEY_FILE=/data/secret.key EMBER_SIGNUP=open
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY pyproject.toml ./
COPY ember ./ember
RUN useradd --system --uid 10001 --no-create-home ember \
    && mkdir /data && chown 10001:10001 /data
USER 10001
EXPOSE 8600
CMD ["python", "-m", "ember", "serve"]
