#!/usr/bin/env bash
set -euo pipefail
cd /home/root1/SpadeScript
BIN="${1:-/home/root1/SpadeScript/target/release/spadescript}"
passed=0
failed=0
for i in $(seq 101 150); do
  script="stress_50_suite/StressTester_${i}.py"
  if python3 "$script" --bin "$BIN"; then
    passed=$((passed + 1))
  else
    failed=$((failed + 1))
  fi
done
echo "EXTRA 101-150 SUMMARY: ${passed}/50 passed, ${failed} failed"
exit $((failed > 0 ? 1 : 0))
