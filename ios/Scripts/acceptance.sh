# Shared EXIT handler for apple.sh and previous.sh. Report fixed stages only.
# Commands, clipboard contents and simulator paths are not public diagnostics.
udid=
timings=false

finish_acceptance() {
  local result=$? cleanup=0
  if (( result != 0 )); then
    printf '::error title=iOS acceptance failed::%s (exit %d)\n' "$phase" "$result" >&2
  fi
  if [[ -n "$udid" ]]; then
    if [[ "$timings" == true ]]; then
      xcrun simctl spawn "$udid" log show --style compact --last 80m \
        --predicate '(subsystem == "io.github.violet2726.papers" AND category == "timing") OR
        (process == "Papers" AND eventMessage == "Invalid frame dimension (negative or non-finite).")' || true
    fi
    xcrun simctl delete "$udid" || cleanup=$?
    if (( cleanup != 0 )); then
      printf '::error title=iOS acceptance failed::Simulator cleanup (exit %d)\n' "$cleanup" >&2
      if (( result == 0 )); then result=$cleanup; fi
    fi
  fi
  exit "$result"
}
trap finish_acceptance EXIT
