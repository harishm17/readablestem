#!/usr/bin/env bash
# What ImageMagick loaded (`identify -list policy`, file $1) holds every rule the policy file
# ($2, src/readablestem/source/imagemagick-policy.xml) denies, with the coder default deny before
# the coders it lets through (a later rule wins), and the memory cap. Run by CI's docker job on
# the built image.
set -euo pipefail
policy="$(cat "$1")"; xml="$2"
while IFS='|' read -r domain pattern; do
  awk -v d="$domain" -v p="$pattern" '
    /^ *Policy: /{dom=tolower($2)} /^ *rights:/{r=$2} /^ *pattern:/{ if (dom==d && $2==p) print r }' <<<"$policy" \
    | grep -qx None || { echo "$domain $pattern is not denied"; exit 1; }
done < <(sed -n 's/.*domain="\([a-z]*\)" rights="none" pattern="\([^"]*\)".*/\1|\2/p' "$xml")
awk '/^ *Policy: /{dom=$2} /^ *pattern:/{ if (dom=="Coder" && $2=="*") deny=NR; if (dom=="Coder" && $2 ~ /PNG/) allow=NR }
     END { exit !(deny && allow && deny < allow) }' <<<"$policy" || { echo "the coder default deny is not first"; exit 1; }
grep -A1 'name: memory' <<<"$policy" | grep -q 'value: 256MiB' || { echo "no memory cap"; exit 1; }
echo policy-ok
