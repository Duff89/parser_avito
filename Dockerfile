# trixie фиксируем явно: в bookworm пакеты называются без суффикса t64
FROM python:3.11-slim-trixie
LABEL org.opencontainers.image.source=https://github.com/Duff89/parser_avito

ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install \
-y --no-install-recommends --no-install-suggests \
	libatk-bridge2.0-0t64 \
	libatk1.0-0t64 \
	libatspi2.0-0t64 \
	libcairo2 \
	libcups2 \
	libdbus-1-3 \
	libdrm2 \
	libgbm1 \
	libglib2.0-0t64 \
	libnspr4 \
	libnss3 \
	libpango-1.0-0 \
	libxcomposite1 \
	libxdamage1 \
	libxfixes3 \
	libxrandr2 \
	libxkbcommon0 \
	libasound2 \
	fonts-liberation \
	&& apt-get clean \
	&& rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
WORKDIR /app
RUN pip install --upgrade pip && pip install -r requirements.txt

RUN python -m playwright install chromium

COPY . /app
COPY entrypoint.sh /

ENTRYPOINT ["/bin/bash", "/entrypoint.sh"]
