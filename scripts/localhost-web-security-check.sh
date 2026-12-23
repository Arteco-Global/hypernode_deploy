#!/usr/bin/env bash
# Active but non-destructive HTTP(S) checks. The target is deliberately fixed
# to https://localhost: no scanning, fuzzing, authentication attempts, writes,
# or requests to any remote address are performed.

# `sudo sh script` ignores the shebang. Re-exec under Bash before parsing the
# Bash-only syntax used for bounded status aggregation below.
if [ -z "${BASH_VERSION:-}" ]; then
  exec /usr/bin/env bash "$0" "$@"
fi

set -uo pipefail

readonly BASE_URL='https://localhost'
readonly CONNECT_TIMEOUT=3
readonly MAX_TIME=10
readonly MAX_BURST_REQUESTS=20
readonly ACTIVE_RATE_REQUESTS=60
readonly ACTIVE_RATE_CONCURRENCY=5
readonly LOGIN_RATE_REQUESTS=8
failures=0
warnings=0
active_rate_test=false
login_rate_test=true

for option in "$@"; do
  case "$option" in
    --rate-burst) active_rate_test=true ;;
    --login-rate-test) login_rate_test=true ;;
    --skip-login-rate-test) login_rate_test=false ;;
    *)
      printf 'Usage: %s [--rate-burst] [--skip-login-rate-test]\n' "$0" >&2
      exit 2
      ;;
  esac
done

for dependency in curl mktemp; do
  command -v "$dependency" >/dev/null 2>&1 || {
    printf 'ERROR: %s is required.\n' "$dependency" >&2
    exit 2
  }
done

headers_file="$(mktemp)"
body_file="$(mktemp)"
trap 'rm -f "$headers_file" "$body_file"' EXIT

report() {
  local severity="$1"
  local rule="$2"
  local message="$3"
  case "$severity" in
    FAIL) ((failures += 1)) ;;
    WARN) ((warnings += 1)) ;;
  esac
  printf '%s [%s] %s\n' "$severity" "$rule" "$message"
}

request() {
  local method="$1"
  local path="$2"
  shift 2
  : >"$headers_file"
  : >"$body_file"
  curl --silent --show-error --insecure --request "$method" \
    --connect-timeout "$CONNECT_TIMEOUT" --max-time "$MAX_TIME" \
    --dump-header "$headers_file" --output "$body_file" \
    --write-out '%{http_code}' "$@" "${BASE_URL}${path}"
}

rate_request() {
  curl --silent --insecure --request GET \
    --connect-timeout "$CONNECT_TIMEOUT" --max-time "$MAX_TIME" \
    --output /dev/null --write-out '%{http_code}' \
    "${BASE_URL}/api/v2/capabilities"
}

header_value() {
  local name="$1"
  awk -v name="$name" 'BEGIN { IGNORECASE=1 } $0 ~ "^" name ":" { sub("^[^:]*:[[:space:]]*", ""); sub("\\r$", ""); print; exit }' "$headers_file"
}

status_matches() {
  local status="$1"
  local expected="$2"
  local code
  IFS=';' read -r -a expected_codes <<<"$expected"
  for code in "${expected_codes[@]}"; do
    [[ "$status" == "$code" ]] && return 0
  done
  return 1
}

check_safe_get() {
  local route="$1"
  local expected="$2"
  local classification="$3"
  local actual

  actual="$(request GET "$route" 2>/dev/null || true)"
  actual="${actual:-connection-error}"
  if status_matches "$actual" "$expected"; then
    printf 'PASS %-38s HTTP %-4s (%s)\n' "$route" "$actual" "$classification"
  else
    report WARN ROUTE-001 "$route returned HTTP $actual; expected $expected without authentication ($classification)."
  fi
}

printf 'Hypernode active web security check\nTarget: %s (hard-coded)\n\n' "$BASE_URL"

if ! status="$(request GET /)"; then
  report FAIL HTTP-001 'Cannot establish HTTPS connection to localhost.'
  exit 1
fi

printf 'GET /: HTTP %s\n' "$status"
if [[ "$status" == 502 || "$status" == 503 || "$status" == 504 ]]; then
  report FAIL HTTP-002 'The reverse proxy is reachable but its upstream is unavailable; route-level results may be inconclusive.'
elif [[ ! "$status" =~ ^2|^3|^4 ]]; then
  report FAIL HTTP-002 'Unexpected HTTP status from the reverse proxy.'
fi

for required_header in strict-transport-security x-content-type-options; do
  value="$(header_value "$required_header")"
  [[ -n "$value" ]] || report WARN HEADER-001 "Missing security header: $required_header"
done

value="$(header_value content-security-policy)"
[[ -n "$value" ]] || report WARN HEADER-002 'Missing Content-Security-Policy header; review whether the UI can support one.'

if trace_status="$(request TRACE /)"; then
  printf 'TRACE /: HTTP %s\n' "$trace_status"
  [[ "$trace_status" != 200 && "$trace_status" != 204 ]] || report FAIL METHOD-001 'TRACE is accepted by the reverse proxy.'
fi

if options_status="$(request OPTIONS /api/v2/get-recording-records)"; then
  allow_origin="$(header_value access-control-allow-origin)"
  printf 'OPTIONS recording route: HTTP %s%s\n' "$options_status" "${allow_origin:+, ACAO: $allow_origin}"
  [[ "$allow_origin" != '*' ]] || report WARN CORS-001 'Wildcard CORS is enabled on a recording route; verify that no authenticated browser response is exposed cross-origin.'
fi

printf '\nConfigured HTTP routes (anonymous, read-only GET):\n'
check_safe_get /health '200' 'public health endpoint'
check_safe_get / '200;301;302' 'configurator frontend'
check_safe_get /.well-known/security.txt '200;404' 'optional security contact file'
check_safe_get /api/v1/ '200' 'public capabilities compatibility route'
check_safe_get /api/v2/capabilities '200' 'public capabilities route'
check_safe_get /api/v2/services-capabilities '200' 'public service capabilities route'
check_safe_get /api/v2/mapping '200' 'public services mapping route'
check_safe_get /api/v2/altcha-challenge '200;400;404;405' 'public challenge or method-specific route'

printf '\nProtected or method-specific routes (a 2xx without credentials is unexpected):\n'
for route in \
  /api/v2/login \
  /api/v2/login-interactive \
  /api/v2/backups \
  /api/v2/events \
  /api/v2/sessions-events \
  /api/v2/event \
  /api/v2/static-maps \
  /api/v2/metaonvif-rec \
  /api/v2/get-image \
  /api/v2/get-snapshot-records \
  /api/v2/get-snapshot-latest-records \
  /api/v2/get-event-image \
  /api/v2/get-recording \
  /api/v2/get-recording-records \
  /api/v2/get-recording-playlist.m3u8 \
  /api/v2/play-rec \
  /api/v2/get-recording-latest-records \
  /api/v2/get-edge-recording \
  /api/v2/seek-edge-recording; do
  check_safe_get "$route" '400;401;403;404;405' 'protected, missing parameters, or method-specific'
done

printf '\nRoutes intentionally not invoked (could change state or require a WebSocket handshake):\n'
printf 'SKIP /api/v2/export, /api/v2/import, /api/v2/reset, /api/v2/stop-edge-playback (potentially state-changing)\n'
printf 'SKIP /~ws~, /stream/, /live2/ … /live11/, /edgeReplay/, /export-sse/api/sse (WebSocket/SSE; expected protocol handshake, not a plain GET)\n'
printf 'SKIP /export/ (export-service flow; do not initiate without an explicit test fixture)\n'

printf '\nBounded rate-limit probe (%d anonymous GETs per route, sequential):\n' "$MAX_BURST_REQUESTS"
rate_limited=0
for route in /health /api/v2/capabilities /api/v2/get-recording-records; do
  first_status=''
  first_status_count=0
  different_status_count=0
  for ((attempt = 1; attempt <= MAX_BURST_REQUESTS; attempt += 1)); do
    rate_status="$(request GET "$route" 2>/dev/null || true)"
    rate_status="${rate_status:-connection-error}"
    if [[ -z "$first_status" ]]; then
      first_status="$rate_status"
      first_status_count=1
    elif [[ "$rate_status" == "$first_status" ]]; then
      ((first_status_count += 1))
    else
      ((different_status_count += 1))
    fi
    [[ "$rate_status" == 429 ]] && rate_limited=1
  done
  summary="${first_status}=${first_status_count}"
  ((different_status_count == 0)) || summary+=", other=${different_status_count}"
  printf '%-38s %s\n' "$route" "$summary"
done
if ((rate_limited)); then
  printf 'HTTP 429 observed: a rate-control response is active for at least one tested route.\n'
else
  report WARN RATE-001 'No HTTP 429 observed. This only covers 20 sequential anonymous requests per tested route; it is not credential brute forcing or a load test.'
fi

if [[ "$active_rate_test" == true ]]; then
  rate_dir="$(mktemp -d)"
  trap 'rm -f "$headers_file" "$body_file"; rm -rf "$rate_dir"' EXIT
  printf '\nActive rate-limit burst (%d GETs, maximum %d concurrent, capabilities only):\n' "$ACTIVE_RATE_REQUESTS" "$ACTIVE_RATE_CONCURRENCY"
  for ((attempt = 1; attempt <= ACTIVE_RATE_REQUESTS; attempt += 1)); do
    rate_request >"$rate_dir/$attempt" 2>/dev/null &
    if ((attempt % ACTIVE_RATE_CONCURRENCY == 0)); then
      wait
    fi
  done
  wait
  burst_summary="$(sort "$rate_dir"/* | uniq -c | awk '{printf "%s%s=%s", (NR == 1 ? "" : ", "), $2, $1}')"
  burst_429="$(grep -cx '429' "$rate_dir"/* 2>/dev/null | awk -F: '{total += $2} END {print total + 0}')"
  printf 'Responses: %s\n' "$burst_summary"
  if ((burst_429 > 0)); then
    printf 'PASS [RATE-002] HTTP 429 observed (%d response(s)).\n' "$burst_429"
  else
    report WARN RATE-002 'No HTTP 429 was observed in the bounded burst. Confirm the expected rate-limit policy for this route.'
  fi
fi

if [[ "$login_rate_test" == true ]]; then
  printf '\nLogin rate-limit probe (%d credential-free OPTIONS requests):\n' "$LOGIN_RATE_REQUESTS"
  login_429=0
  login_statuses=''
  for ((attempt = 1; attempt <= LOGIN_RATE_REQUESTS; attempt += 1)); do
    login_status="$(request OPTIONS /api/v2/login 2>/dev/null || true)"
    login_status="${login_status:-connection-error}"
    login_statuses+="${login_statuses:+, }${login_status}"
    [[ "$login_status" == 429 ]] && ((login_429 += 1))
  done
  printf 'Responses: %s\n' "$login_statuses"
  if ((login_429 > 0)); then
    printf 'PASS [RATE-003] Login limiter returned HTTP 429 (%d response(s)).\n' "$login_429"
  else
    report WARN RATE-003 'No HTTP 429 from the login limiter. Verify the deployed Nginx configuration and that requests reach the login location.'
  fi
fi

printf '\nSummary: %d failure(s), %d warning(s)\n' "$failures" "$warnings"
((failures == 0))
