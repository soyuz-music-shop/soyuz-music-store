#!/usr/bin/env bash
# Run in a disposable, unprivileged Linux environment with local PostgreSQL binaries.
# No production credentials, endpoints, existing databases or git operations.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
base=$(realpath "${1:?pass path to pinned server-199 server directory}")
tmp=$(mktemp -d)
cleanup() {
  if [[ -s "$tmp/pg/postmaster.pid" ]]; then
    pg_ctl -D "$tmp/pg" -m fast stop >/dev/null || return 1
  fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
for v in $(compgen -v | grep -E '^(PAY_|PG|DB_|STORE_|OZON_|SUPABASE_|AVITO_|MAIL_|RESEND_)' || true); do unset "$v"; done
export PYTHONDONTWRITEBYTECODE=1
export PGHOST=127.0.0.1 PGUSER=postgres PGDATABASE=postgres
export PGPORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
initdb -U postgres -A trust -D "$tmp/pg" --no-locale -E UTF8 >/dev/null
pg_ctl -D "$tmp/pg" -o "-h 127.0.0.1 -k '' -p $PGPORT" -l "$tmp/server.log" start >/dev/null
createdb pay_test
export PAY_TEST_DSN="postgresql+psycopg://postgres@127.0.0.1:$PGPORT/pay_test"
export DB_USER=unused DB_PASSWORD=unused DB_HOST=localhost DB_NAME=pay_test
export STORE_AUTH_RATE_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
export STORE_AUTH_MAIL_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
python3 pay199/build.py "$base" "$tmp/default"
python3 pay199/build.py "$base" "$tmp/test" --origin https://test199.soyuz-music.ru
for host in "$tmp/default" "$tmp/test"; do
  (cd "$host" && python3 -m pytest -p no:cacheprovider -q tests)
done
for js in admin.js app.js checkout.js shadow-catalog.js pay199/admin.js; do node --check "$js"; done
node --test scripts/test_admin_prices.js
PYTHONPATH="$tmp/test:$PWD" python3 -m pytest -p no:cacheprovider -q tests scripts
TEST_ADMIN_UI="$tmp/default/app/admin_ui" python3 pay199/check_admin_ui.py
TEST_STOREFRONT="$tmp/default/app/storefront" python3 tests/browser_checkout.py
