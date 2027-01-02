#!/bin/sh
# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
# The production `backup` service: an encrypted backup every day at XV_BACKUP_HOUR_UTC (default 02), and a
# restore drill every Sunday after it. Results go to ops_backup_runs; alerts fire when either is overdue.
HOUR="${XV_BACKUP_HOUR_UTC:-02}"
while true; do
  if [ "$(date -u +%H)" = "$HOUR" ]; then
    python -m xplovoice_api.ops backup || echo "backup failed"
    if [ "$(date -u +%u)" = "7" ]; then
      python -m xplovoice_api.ops verify-backup || echo "restore drill failed"
    fi
    sleep 3600
  fi
  sleep 300
done
