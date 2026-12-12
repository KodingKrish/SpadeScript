#!/usr/bin/env bash
# Usage: SS_BIN=/path/to/spadescript ./run_suite.sh
# Env:   TIMEOUT=60  MODES="check run vm aot"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SS="${SS_BIN:-spadescript}"
TMO="${TIMEOUT:-60}"
MODES="${MODES:-check run vm aot}"
OUT="$HERE/results"
rm -rf "$OUT"; mkdir -p "$OUT"

if ! command -v "$SS" >/dev/null 2>&1; then
  echo "spadescript not found. Run: SS_BIN=/path/to/spadescript $0"; exit 2
fi

strip() { sed -e 's/\x1b\[[0-9;]*m//g' -e 's/\r$//' -e 's/[[:space:]]*$//'; }
core_pass=0; core_fail=0; core_skip=0; probe_pass=0; probe_fail=0; probe_skip=0

tally() { # tier result(1|0|S) name
  case "$2" in
    1) if [ "$1" = core ]; then core_pass=$((core_pass+1)); else probe_pass=$((probe_pass+1)); fi ;;
    S) if [ "$1" = core ]; then core_skip=$((core_skip+1)); else probe_skip=$((probe_skip+1)); fi ;;
    *) if [ "$1" = core ]; then core_fail=$((core_fail+1)); else probe_fail=$((probe_fail+1)); fi
       echo "FAIL [$1] $3" ;;
  esac
}

expected_of() { grep -E '^// EXPECT: ' "$1" | sed -E 's#^// EXPECT: ##' | strip; }

run_case() { # tier file mode
  local tier=$1 f=$2 mode=$3 base name ok=0 rc=0 act exp want_fail=0 chk_fail=0
  base=$(basename "$f" .ss); name="$tier/$base:$mode"
  grep -q '^// EXPECT_RUN_FAIL'   "$f" && want_fail=1
  grep -q '^// EXPECT_CHECK_FAIL' "$f" && chk_fail=1
  exp=$(expected_of "$f")

  if [ "$mode" = check ]; then
    timeout "$TMO" "$SS" check "$f" --json >"$OUT/$base.check.log" 2>&1; rc=$?
    if [ $chk_fail = 1 ]; then [ $rc -ne 0 ] && ok=1; else [ $rc -eq 0 ] && ok=1; fi
    tally "$tier" $ok "$name"; return 0
  fi

  [ $chk_fail = 1 ] && return 0

  case "$mode" in
    run) act=$(timeout "$TMO" "$SS" run "$f" 2>"$OUT/$base.$mode.err"); rc=$? ;;
    vm)  act=$(timeout "$TMO" "$SS" run "$f" --vm 2>"$OUT/$base.$mode.err"); rc=$? ;;
    aot)
      if timeout "$TMO" "$SS" build "$f" -o "$OUT/$base.exe" >"$OUT/$base.build.log" 2>&1; then
        act=$(timeout "$TMO" "$OUT/$base.exe" 2>"$OUT/$base.$mode.err"); rc=$?
      elif grep -qE 'not yet support|Unsupported .* in Native AOT|does not yet support' "$OUT/$base.build.log"; then
        tally "$tier" S "$name (known AOT limitation)"; return 0
      else
        tally "$tier" 0 "$name (native build failed: see results/$base.build.log)"; return 0
      fi ;;
  esac
  act=$(printf '%s' "$act" | strip)

  if [ $want_fail = 1 ]; then
    [ $rc -ne 0 ] && ok=1
  else
    [ $rc -eq 0 ] && [ "$act" = "$exp" ] && ok=1
  fi
  if [ $ok = 0 ]; then
    { echo "--- expected"; echo "$exp"; echo "--- actual (rc=$rc)"; echo "$act"; } >"$OUT/$base.$mode.diff"
  fi
  tally "$tier" $ok "$name"
}

start=$(date +%s.%N)
for tier in core probe; do
  for f in "$HERE/$tier"/*.ss; do
    [ -e "$f" ] || continue
    for m in $MODES; do run_case "$tier" "$f" "$m"; done
  done
done
end=$(date +%s.%N)
el=$(awk -v s="$start" -v e="$end" 'BEGIN{printf "%.2f", e-s}')

total=$((core_pass+core_fail))
echo "SUMMARY: $core_pass/$total passed, $core_fail failed, $core_skip skipped (known AOT limits) in ${el}s"
echo "PROBE (informational): $probe_pass passed, $probe_fail failed, $probe_skip skipped"
[ $((core_fail+probe_fail)) -gt 0 ] && echo "Details: $OUT/*.diff and $OUT/*.build.log"
[ $core_fail -eq 0 ]
