#!/bin/bash
# Plesk scheduled task:  bash /var/www/vhosts/cthr.ghca.com.au/cthrsync/scripts/run_sync.sh
# Must run more often than every 14 days or the refresh token expires and someone must re-authorize.
cd "$(dirname "$0")/.." || exit 1
mkdir -p logs
exec 9>logs/.lock; flock -n 9 || { echo "previous run still going"; exit 0; }
# export CTHR_APPLICATION=citationhr   # uncomment ONLY if authorize was run against Citation HR
export AWS_REGION=ap-southeast-2 CTHR_RDS_CA="$PWD/shared/rds-global-bundle.pem"
venv/bin/python -m cthrsync sync >> logs/sync.log 2>&1
