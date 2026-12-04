#!/usr/bin/env bash
set -euo pipefail
cd /home/root1/SpadeScript
BIN="${1:-/home/root1/SpadeScript/target/release/spadescript}"
TIMEOUT="${2:-60}"
passed=0
failed=0
for i in $(seq 951 1150); do
  script="stress_50_suite/StressTester_${i}.py"
  if python3 "$script" --bin "$BIN" --timeout "$TIMEOUT"; then
    passed=$((passed + 1))
  else
    failed=$((failed + 1))
  fi
done
echo "BAD 1200-LINE 951-1150 SUMMARY: ${passed}/200 passed, ${failed} failed"
exit $((failed > 0 ? 1 : 0))
