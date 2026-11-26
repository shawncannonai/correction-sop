#!/bin/sh
# Walk one correction through the SOP in a scratch directory. Run from the repo root: sh examples/demo.sh
set -u
REPO=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
cd "$WORK" || exit 1
export PYTHONPATH="$REPO"
export CORRECTION_STORE="$WORK/state/corrections.jsonl"
CS="python3 -m correction_sop"
PROOF="python3 -c 'from correction_sop import env_is_configured as c; raise SystemExit(0 if c(\"app.env\",\"API_TOKEN\") else 1)'"

printf 'API_TOKEN=\n' > app.env                 # the line exists, the value does not
$CS open --claim "the API token is configured" --truth "the line exists, the value is empty" \
         --cause weak_check --where app.env --id corr-demo1

echo "--- close while the proof still fails: refused"
$CS close corr-demo1 --class-fix "deploy checks call env_is_configured(), never grep -c" --proof "$PROOF"

printf 'API_TOKEN=test-token\n' > app.env       # step 4: fix the instance
echo "--- close with a class fix and a passing proof"
$CS close corr-demo1 --class-fix "deploy checks call env_is_configured(), never grep -c" --proof "$PROOF"
$CS verify

printf 'API_TOKEN=\n' > app.env                 # the error comes back
echo "--- verify catches the regression"
$CS verify
echo "verify exit: $?"
rm -rf "$WORK"
