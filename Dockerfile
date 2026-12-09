FROM python:3.12-slim

WORKDIR /app

# 1. System dependencies (Playwright Chromium, curl, wget ke liye)
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata curl wget ca-certificates \
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
    libgbm1 libasound2 libpango-1.0-0 libcairo2 libx11-xcb1 \
    && rm -rf /var/lib/apt/lists/*

# 2. Python dependencies
COPY requirements.txt requirements-browser.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir -r requirements-browser.txt

# 3. Install Playwright Chromium (Fallback ke liye)
ENV PLAYWRIGHT_BROWSERS_PATH=/root/.cache/ms-playwright
RUN playwright install chromium
RUN playwright install-deps chromium || true

# 4. Download and install Obscura binary
ARG OBSCURA_VERSION=0.2.7
RUN curl -fsSL -o /tmp/obscura.tar.gz \
       "https://github.com/h4ckf0r0day/obscura/releases/download/v${OBSCURA_VERSION}/obscura-x86_64-linux.tar.gz" \
    && tar -xzf /tmp/obscura.tar.gz -C /usr/local/bin/ \
    && chmod +x /usr/local/bin/obscura /usr/local/bin/obscura-worker \
    && rm /tmp/obscura.tar.gz \
    || echo "Obscura not available — Playwright will be used"

# 5. Copy app files
COPY . .

# 6. Runtime config
ENV PYTHONUNBUFFERED=1
EXPOSE 8080

# 7. Start bot (health server + bot polling)
CMD ["sh", "-c", "python bot.py"]
