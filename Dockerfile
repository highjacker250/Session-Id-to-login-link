FROM python:3.12-slim

WORKDIR /app

# tzdata keeps log timestamps honest, curl is handy for health checks
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata curl && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PYTHONUNBUFFERED=1
VOLUME ["/app/data"]

CMD ["python", "bot.py"]
