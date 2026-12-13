#!/usr/bin/env bash
# Start from robotscope with the environment in docs/v3_tests.md.
set -eu
ROS_BUILD=${ROS_BUILD:-$AU/ros}

: "${AU:?Choose a private scratch directory}"
: "${ROBOTSCOPE_BIN:?Set the freshly built CTest directory}"
export ROS_LOCALHOST_ONLY=1 PYTHONDONTWRITEBYTECODE=1
mkdir -p "$AU/tests"
for db in data/v3-acceptance-20261213/*.sqlite data/{field,selfcheck}.sqlite; do
  if ! test -f "$AU/tests/${db##*/}"; then cp "$db" "$AU/tests/"; fi
done
report=docs/v3.1/tests.txt
printf '%s\n' 'V3.1 工作树基于 1fcf564，退出码 0 表示命令完成，历史库全部在副本上测试。' > "$report"
run_audit_case() {
    local label="$1"
    shift
    local rc=0
    "$@" >"$AU/$label.log" 2>&1 || rc=$?
    printf '%s\t%s\n' "$label" "$rc" >> "$report"
    grep -E 'tests passed,|^Ran [0-9]+ tests|^PASS [0-9]+ vision|^Total Test time|^OK$|^FAILED' "$AU/$label.log" >> "$report" || true
}
run_audit_case robotscope ctest --test-dir "$ROBOTSCOPE_BIN" --output-on-failure
(run_audit_vision() { (cd .. && .venv/bin/python -m unittest tests.test_vision tests.test_patrol tests.test_semantic_camera); }
run_audit_case vision-business run_audit_vision)
if test -f "$ROS_BUILD/CTestTestfile.cmake"; then
  AMENT_PREFIX_PATH="$ROS_BUILD/../install:$AMENT_PREFIX_PATH" run_audit_case ros-core ctest --test-dir "$ROS_BUILD" --output-on-failure
fi
for part in zh stats trend waterfall diagnosis correlation control budget empty; do
  db=vision
  case "$part" in control|budget) db=motion ;; empty) db=field ;; esac
  run_audit_case "browser-$part" python3 tests/dashboard_latency.py "$AU/tests/$db.sqlite" --case "$part" --out "$AU/$part.png"
done
run_audit_case jitter python3 tests/dashboard_jitter.py "$AU/tests/motion.sqlite"
run_audit_case v3 python3 tests/dashboard_v3.py "$AU/tests/vision.sqlite"
for part in context profile_live alert; do run_audit_case "$part" python3 "tests/dashboard_$part.py"; done
run_audit_case frame python3 tests/test_frame.py "$AU/tests/vision-long.sqlite"
run_audit_case replay python3 showcase/check.py "file://$AU/branch.html" --db "$AU/tests/vision.sqlite"
awk -F '\t' 'NF==2 && $2!=0 {bad=1} END {exit bad}' "$report"
