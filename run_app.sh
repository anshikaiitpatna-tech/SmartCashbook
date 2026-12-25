#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
export CASHBOOK_MODE="${CASHBOOK_MODE:-production}"
for v in CLERK_PASSWORD AO_PASSWORD ADMIN_PASSWORD; do
  if [ -z "${!v}" ]; then read -rsp "$v (min 8 chars): " "$v"; echo; fi
  export "$v"
done
python3 -m streamlit run app.py --server.address localhost
