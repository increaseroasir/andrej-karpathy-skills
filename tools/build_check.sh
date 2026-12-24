#!/usr/bin/env bash
# Read-only check of a machine before a container image build. Installs nothing, pulls nothing, keeps nothing.
#   Here:       build_check.sh --image python:3.12 --need git
#   On server:  ssh HOST 'bash -s' -- --engine podman --need catatonit < build_check.sh
# Exit: 0 all passed, 1 something failed, 2 nothing failed but something could not be checked, 64 bad option.
#
# The container internet test starts one small throwaway container from an image already on the machine
# (never a download) and removes it. Skip it with --no-container.
set -u

ENGINE="" IMAGES=() NEED=() MIN_RAM=2 MIN_DISK=10 CONTAINER=1
URL="http://deb.debian.org/debian/dists/stable/InRelease"
FAILED=0 UNKNOWN=0 NAME="build-check-$$"

pass() { printf 'PASS         %s\n' "$*"; }
fail() { printf 'FAIL         %s\n' "$*"; FAILED=1; }
cant() { printf "CAN'T CHECK  %s\n" "$*"; UNKNOWN=1; }

# Every outside command gets a time limit, and no stdin so it cannot eat a script piped over ssh.
# It kills the command and its children outright: docker and podman are Go programs, which ignore a plain alarm signal. Exit 124 = timed out.
limit() {
  perl -e '$t = shift; $p = fork; if (!$p) { setpgrp; exec @ARGV; exit 127 }
    $SIG{ALRM} = sub { kill 9, -$p; waitpid $p, 0; exit 124 }; alarm $t; waitpid $p, 0;
    exit(($? & 127) ? 128 + ($? & 127) : $? >> 8)' "$@" </dev/null
}

engine_answers() { limit 15 "$1" info >/dev/null 2>&1; }

check_engine() {
  local candidate
  for candidate in ${ENGINE:-docker podman}; do
    command -v "$candidate" >/dev/null 2>&1 || continue
    if engine_answers "$candidate"; then ENGINE=$candidate; pass "container engine: $candidate answers"; return 0; fi
    fail "container engine: $candidate is installed but does not answer"; ENGINE=""; return 1
  done
  fail "container engine: ${ENGINE:-docker or podman} not found"; ENGINE=""; return 1
}

check_programs() {
  local program dir found
  for program in ${NEED[@]+"${NEED[@]}"}; do
    found=$(command -v "$program" 2>/dev/null)
    # Podman keeps helpers such as catatonit outside PATH.
    for dir in /usr/libexec/podman /usr/local/libexec/podman /usr/lib/podman /usr/local/lib/podman; do
      [ -z "$found" ] && [ -x "$dir/$program" ] && found="$dir/$program"
    done
    if [ -n "$found" ]; then pass "program: $program ($found)"; else fail "program: $program is missing"; fi
  done
}

# Asks the registry for the image details. Does not download the image.
check_image() {
  local image=$1 output
  if command -v skopeo >/dev/null 2>&1; then output=$(limit 30 skopeo inspect --raw "docker://$image" 2>&1)
  elif [ "$ENGINE" = podman ]; then output=$(limit 30 podman manifest inspect "$image" 2>&1)
  else output=$(limit 30 "$ENGINE" manifest inspect "$image" 2>&1); fi
  if [ $? -eq 0 ]; then pass "image pull: registry offers $image (not downloaded)"
  else fail "image pull: cannot reach $image: $(printf '%s' "$output" | tail -1 | cut -c1-160)"; fi
}

# Exit 90 = no download tool in the image, 91 = the download failed.
PROBE='echo started; if command -v curl >/dev/null 2>&1; then curl -fsS -m 15 -o /dev/null "$1" || exit 91
elif command -v wget >/dev/null 2>&1; then wget -q -T 15 -O /dev/null "$1" || exit 91
elif command -v python3 >/dev/null 2>&1; then python3 -c "import sys,urllib.request as u;u.urlopen(sys.argv[1],timeout=15).read(1)" "$1" 2>/dev/null || exit 91
else exit 90; fi'

# A firewall that drops container traffic (ufw does by default) leaves the host's own network working.
suggest_host_network() {
  limit 25 "$ENGINE" rm -f "$NAME" >/dev/null 2>&1
  limit 25 "$ENGINE" run --rm --pull=never --name "$NAME" --network=host --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --entrypoint sh "$1" -c "$PROBE" sh "$URL" >/dev/null 2>&1 &&
    echo "  FIX        it works with --network=host: add that to the build command (only for build files you trust)"
}

check_container_internet() {
  local image output status tried=0
  [ "$CONTAINER" = 1 ] || { cant "internet inside a container: skipped with --no-container"; return; }
  trap 'limit 15 "$ENGINE" rm -f "$NAME" >/dev/null 2>&1' EXIT
  while read -r image; do
    [ "$tried" -lt 5 ] || break
    tried=$((tried + 1))
    output=$(limit 40 "$ENGINE" run --rm --pull=never --name "$NAME" --read-only --cap-drop=ALL \
      --security-opt=no-new-privileges --entrypoint sh "$image" -c "$PROBE" sh "$URL" 2>/dev/null)
    status=$?
    case $status in
      0) pass "internet inside a container"; return ;;
      91) fail "internet inside a container: cannot reach $URL"; suggest_host_network "$image"; return ;;
      124) if [[ $output = started* ]]; then
             fail "internet inside a container: started, but no answer in 40 seconds"; suggest_host_network "$image"
           else cant "internet inside a container: the test container did not start in 40 seconds"; fi; return ;;
    esac
    limit 15 "$ENGINE" rm -f "$NAME" >/dev/null 2>&1
  done < <(limit 15 "$ENGINE" images --filter dangling=false --format '{{.Repository}}:{{.Tag}}' 2>/dev/null)
  cant "internet inside a container: no image on this machine can run the test ($tried tried)"
}

check_memory() {
  local mb=""
  if [ -r /proc/meminfo ]; then mb=$(awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo)
  elif command -v vm_stat >/dev/null 2>&1; then
    mb=$(vm_stat | awk '/page size of/ {size = $8} /^Pages (free|inactive|speculative):/ {pages += $NF} END {print int(pages * size / 1048576)}')
  fi
  [ -n "$mb" ] || { cant "free memory"; return; }
  if [ "$mb" -ge $((MIN_RAM * 1024)) ]; then pass "free memory: $mb MB (need $MIN_RAM GB)"
  else fail "free memory: $mb MB (need $MIN_RAM GB)"; fi
}

check_disk() {
  local root="" gb
  [ "$ENGINE" = docker ] && root=$(limit 15 docker info -f '{{.DockerRootDir}}' 2>/dev/null)
  [ "$ENGINE" = podman ] && root=$(limit 15 podman info -f '{{.Store.GraphRoot}}' 2>/dev/null)
  [ -n "$root" ] && [ -d "$root" ] || root=/
  gb=$(df -Pk "$root" 2>/dev/null | awk 'NR == 2 {print int($4 / 1048576)}')
  [ -n "$gb" ] || { cant "free disk at $root"; return; }
  if [ "$gb" -ge "$MIN_DISK" ]; then pass "free disk at $root: $gb GB (need $MIN_DISK GB)"
  else fail "free disk at $root: $gb GB (need $MIN_DISK GB)"; fi
}

main() {
  local image
  while [ $# -gt 0 ]; do
    case $1 in
      --no-container) CONTAINER=0; shift; continue ;;
      --engine|--image|--need|--min-ram-gb|--min-disk-gb|--url) [ $# -ge 2 ] || { echo "$1 needs a value" >&2; exit 64; } ;;
      *) echo "unknown option: $1" >&2; exit 64 ;;
    esac
    case $1 in
      --engine) case $2 in docker|podman) ENGINE=$2 ;; *) echo "--engine must be docker or podman" >&2; exit 64 ;; esac ;;
      --image) IMAGES+=("$2") ;;
      --need) NEED+=("$2") ;;
      --url) URL=$2 ;;
      *) case $2 in ''|*[!0-9]*) echo "$1 needs a whole number" >&2; exit 64 ;; esac
         [ "$1" = --min-ram-gb ] && MIN_RAM=$2 || MIN_DISK=$2 ;;
    esac
    shift 2
  done
  command -v perl >/dev/null 2>&1 || { fail "program: perl is missing (this check needs it for time limits)"; exit 1; }

  echo "Build check on $(hostname)"
  [ ${#IMAGES[@]} -gt 0 ] || IMAGES=(docker.io/library/alpine:latest)
  if check_engine; then
    for image in "${IMAGES[@]}"; do check_image "$image"; done
    check_container_internet
  else
    cant "image pull: no working container engine"
    cant "internet inside a container: no working container engine"
  fi
  check_programs
  check_memory
  check_disk

  [ "$FAILED" = 1 ] && { echo "RESULT: do not build here yet"; exit 1; }
  [ "$UNKNOWN" = 1 ] && { echo "RESULT: nothing failed, but not everything was checked"; exit 2; }
  echo "RESULT: ready to build"
}

main "$@"
