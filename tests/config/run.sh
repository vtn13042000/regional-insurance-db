# tests/config/run.sh [python]: resolve every config here (bad_* must fail, ok_* must pass)
cd "$(dirname "$0")/../.."
PYB=${1:-python3}
echo "### $($PYB --version 2>&1)"
for f in tests/config/*.toml; do
  out=$($PYB ridb/config.py --deploy "$PWD/$f" describe 2>&1); rc=$?
  echo "--- $(basename $f)  exit=$rc"; echo "$out" | sed 's/^/    /'
done
