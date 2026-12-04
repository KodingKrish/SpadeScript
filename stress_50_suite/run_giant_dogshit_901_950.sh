#!/usr/bin/env bash
set -euo pipefail
cd /home/root1/SpadeScript
BIN="${1:-/home/root1/SpadeScript/target/release/spadescript}"
TIMEOUT="${2:-120}"
passed=0
failed=0
for i in $(seq 901 950); do
  script="stress_50_suite/StressTester_${i}.py"
  start_s=$(date +%s)
  if python3 "$script" --bin "$BIN" --timeout "$TIMEOUT"; then
    passed=$((passed + 1))
  else
    failed=$((failed + 1))
  fi
  end_s=$(date +%s)
  echo "  -> elapsed: $((end_s - start_s))s"
done
echo "GIANT DOGSHIT 901-950 SUMMARY: ${passed}/50 passed, ${failed} failed"
exit $((failed > 0 ? 1 : 0))
