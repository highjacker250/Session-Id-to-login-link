FROM python:3.12-slim

WORKDIR /app

# System deps for Playwright Chromium + Obscura
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata curl wget ca-certificates \
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
    libgbm1 libasound2 libpango-1.0-0 libcairo2 libx11-xcb1 \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps
COPY requirements.txt requirements-browser.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir -r requirements-browser.txt

# Install Playwright Chromium
ENV PLAYWRIGHT_BROWSERS_PATH=/root/.cache/ms-playwright
RUN playwright install chromium
RUN playwright install-deps chromium || true

# Download Obscura binary (antidetect browser)
# Obscura releases: https://github.com/h4ckf0r0day/obscura/releases
ARG OBSCURA_VERSION=v0.4.0
RUN wget -q "https://github.com/h4ckf0r0day/obscura/releases/download/${OBSCURA_VERSION}/obscura-x86_64-unknown-linux-gnu.tar.gz" \
    -O /tmp/obscura.tar.gz \
    && tar -xzf /tmp/obscura.tar.gz -C /usr/local/bin/ \
    && chmod +x /usr/local/bin/obscura* \
    && rm /tmp/obscura.tar.gz \
    || echo "Obscura download failed — skipping (Playwright will still work)"

COPY . .

ENV PYTHONUNBUFFERED=1
ENV BROWSER=obscura
ENV OBSCURA_CDP=http://127.0.0.1:9222

VOLUME ["/app/data"]

# Start both Obscura + bot
CMD ["sh", "-c", "obscura --headless --port 9222 --bind 127.0.0.1 2>/dev/null & sleep 3 && python bot.py"]
