#!/bin/bash
# Azure App Service start script (keep it simple to avoid CRLF issues and memory pressure)
# 白总语音 requires a single process and a single worker. Keep --workers 1.

# Start the application with a single Uvicorn worker
python -m uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 1
