#!/bin/bash
set -euo pipefail

# Workaround for the first request timing out in podman
wait_seconds=1
echo "Waiting for $wait_seconds seconds..."
sleep "$wait_seconds"
cd /app
# exec: python становится PID 1 и получает SIGTERM от `docker stop`,
# иначе bash поглощает сигнал и контейнер убивают по таймауту посреди записи.
exec python parser_cls.py
