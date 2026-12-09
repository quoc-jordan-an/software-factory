#!/bin/sh
# Run the live pass once. A normal pytest skips it.

set -eu

cd "$(git rev-parse --show-toplevel)"

if [ ! -x .venv/bin/python ]; then
  echo "live-pass: .venv/bin/python is missing." >&2
  exit 1
fi

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

SOFTWARE_FACTORY_INTEGRATION=1
export SOFTWARE_FACTORY_INTEGRATION
exec .venv/bin/python -m pytest tests/test_integration.py -vv </dev/null
