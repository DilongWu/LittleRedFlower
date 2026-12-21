#!/bin/bash
# Start the outbound voice worker. Intended for systemd or a manual durable session.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ -z "${VOICE_RELAY_ORIGIN:-}" || -z "${VOICE_WORKER_SECRET:-}" ]]; then
  echo "VOICE_RELAY_ORIGIN and VOICE_WORKER_SECRET are required" >&2
  exit 1
fi
if [[ "${VOICE_MOCK_AGENT:-}" != "1" && -z "${VOICE_BRIDGE_CODE_FILE:-}" ]]; then
  echo "VOICE_BRIDGE_CODE_FILE is required unless VOICE_MOCK_AGENT=1" >&2
  exit 1
fi

exec node "$ROOT/voice/worker.mjs"
