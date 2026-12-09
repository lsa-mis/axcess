#!/usr/bin/env bash
# Play a round's step files, one after another, with the words kept for each.
#
#   scripts/screen_reader/round.sh before-1 1            every steps/1-*.txt
#   scripts/screen_reader/round.sh after-1 1 reports     only steps/1-reports.txt
#   START=electron:long scripts/screen_reader/round.sh d-1 d issues
#                                    the desktop app's window, on the set "long"
#
# The first word names the recording (build/screen_reader/<name>-<part>/), so
# the same keys can be played before and after a fix. It starts a fresh hidden
# desktop for every part: the side menu and the Reports view remember their
# last state, and a part must not depend on the one before it.
set -u
cd "$(dirname "$0")/../.."
name=$1; round=$2; shift 2
py=.venv/bin/python; tool=scripts/screen_reader/listen.py; out=build/screen_reader
log=$out/$name.log; : > "$log"
if [ $# -eq 0 ]; then
  for f in scripts/screen_reader/steps/"$round"-*.txt; do f=${f##*/"$round"-}; set -- "$@" "${f%.txt}"; done
fi
for part in "$@"; do
  [ -f $out/desktop.json ] && $py $tool stop >/dev/null 2>&1
  nohup $py $tool start "${START:-reports}" > $out/start.log 2>&1 &
  for _ in $(seq 400); do sleep 1; [ -f $out/desktop.json ] && break; done
  { echo hush; cat "scripts/screen_reader/steps/$round-$part.txt"; } \
    | $py $tool play "$name-$part" > "$out/$name-$part.out" 2>&1 \
    && ended=finished || ended="FAILED, see $name-$part.out"
  echo "$part: $(grep -m1 Stopped "$out/$name-$part.out" || echo "$ended")" >> "$log"
  grep "NEVER REACHED" "$out/$name-$part/record.md" >> "$log"
done
$py $tool stop >/dev/null 2>&1
echo ALL >> "$log"
