#!/usr/bin/env bash
# Negative tests for the fragment constraints and `make check` (T2 gate 3). bash >= 3.2.
# Run on central's machine after `make load link`:   bash tests/t2_negative.sh
#
# Part 1: statements that a station must REJECT. Each runs in BEGIN ... ROLLBACK, so even a
#         wrongly accepted row is not kept. A valid row is also tried as a positive control.
# Part 2: tampering that the constraints cannot see but `make check` must report. Each change
#         is made, `make check` must exit nonzero, then the change is undone.
# Part 3: `make check` must pass again. Exit status: 0 only if every expectation held.
set -u
cd "$(dirname "$0")/.."
SQL="scripts/ridb.sh sql"
FAILS=0

q() { $SQL "$1" -tA -c "$2"; }        # q STATION QUERY -> single value

NORTH_HOLDER=$(q north "SELECT min(holder_id) FROM policyholder")
SOUTH_HOLDER=$(q south "SELECT min(holder_id) FROM policyholder")
NORTH_POLICY=$(q north "SELECT min(policy_id) FROM policy")
OFFICE=$(q north "SELECT min(office_id) FROM office")
MOTOR_CLAIM=$(q north "SELECT min(claim_id) FROM claim_motor")
echo "using: north holder $NORTH_HOLDER, south holder $SOUTH_HOLDER, north policy $NORTH_POLICY, office $OFFICE, north motor claim $MOTOR_CLAIM"
[ -n "$NORTH_HOLDER" ] && [ -n "$SOUTH_HOLDER" ] && [ -n "$NORTH_POLICY" ] || { echo "stations are empty: run make load link"; exit 2; }

# expect_reject NAME STATION CONSTRAINT SQL : must fail with "violates ... constraint "CONSTRAINT""
# (any other error, e.g. a syntax error or a PK clash, does not count as the intended rejection)
expect_reject() {
  local out rc
  out=$(printf 'BEGIN;\n%s;\nROLLBACK;\n' "$4" | $SQL "$2" 2>&1); rc=$?
  if [ $rc -ne 0 ] && echo "$out" | grep -q "ERROR: .*violates [a-z ]*constraint \"$3\""; then
    echo "  REJECTED  $1  (by $3)"
    echo "$out" | grep -E 'ERROR|DETAIL' | sed 's/^/              /'
  else
    echo "  NOT REJECTED BY $3 (WRONG)  $1"; echo "$out" | sed 's/^/              /'; FAILS=$((FAILS+1))
  fi
}

# expect_accept NAME STATION SQL  (positive control, rolled back)
expect_accept() {
  local out rc
  out=$(printf 'BEGIN;\n%s;\nROLLBACK;\n' "$3" | $SQL "$2" 2>&1); rc=$?
  if [ $rc -eq 0 ]; then echo "  ACCEPTED  $1 (rolled back)"
  else echo "  REJECTED (WRONG)  $1"; echo "$out" | sed 's/^/              /'; FAILS=$((FAILS+1)); fi
}

claim() {  # claim TYPE DETAIL_JSON -> INSERT statement for a claim on north
  echo "INSERT INTO claim VALUES (999001, $NORTH_POLICY, $OFFICE, '2025-05-01', '$1', 1000000, 'pending', '$2')"
}

echo "== Part 1: rows a station must reject"
expect_reject "holder with home_region south inserted on north" north policyholder_region_ck \
  "INSERT INTO policyholder VALUES (999001, 'Wrong Region', 1990, 'south')"
expect_reject "holder with NULL home_region on north" north policyholder_region_ck \
  "INSERT INTO policyholder VALUES (999001, 'No Region', 1990, NULL)"
expect_reject "policy on north whose holder ($SOUTH_HOLDER) lives on south" north policy_holder_id_fkey \
  "INSERT INTO policy VALUES (999001, $SOUTH_HOLDER, 'PL01', '2025-01-01', '2026-01-01', 1000000)"
expect_reject "policy on north with NULL holder_id" north policy_holder_nn_ck \
  "INSERT INTO policy VALUES (999001, NULL, 'PL01', '2025-01-01', '2026-01-01', 1000000)"
expect_reject "motor claim, detail missing key garage" north claim_detail_ck \
  "$(claim motor '{"plate":"29A-123.45","damage_level":"light","parts":["door"]}')"
expect_reject "health claim, days_inpatient is a JSON string (wrong type)" north claim_detail_ck \
  "$(claim health '{"hospital":"BV Chợ Rẫy","days_inpatient":"5","items":[{"code":"BED","cost":1000000}]}')"
expect_reject "motor claim, parts is a string, not an array (wrong type)" north claim_detail_ck \
  "$(claim motor '{"plate":"29A-123.45","damage_level":"light","parts":"door","garage":"Gara X"}')"
expect_reject "motor claim, non-string 5 in parts" north claim_detail_ck \
  "$(claim motor '{"plate":"29A-123.45","damage_level":"light","parts":["door",5],"garage":"Gara X"}')"
expect_reject "motor claim, nested array [\"door\"] in parts" north claim_detail_ck \
  "$(claim motor '{"plate":"29A-123.45","damage_level":"light","parts":[["door"]],"garage":"Gara X"}')"
expect_reject "motor claim, damage_level not light/medium/heavy" north claim_detail_ck \
  "$(claim motor '{"plate":"29A-123.45","damage_level":"total","parts":["door"],"garage":"Gara X"}')"
expect_reject "health claim, item without cost" north claim_detail_ck \
  "$(claim health '{"hospital":"BV Chợ Rẫy","days_inpatient":5,"items":[{"code":"BED","cost":1000000},{"code":"DRUG"}]}')"
expect_reject "health claim, item without code" north claim_detail_ck \
  "$(claim health '{"hospital":"BV Chợ Rẫy","days_inpatient":5,"items":[{"cost":1000000}]}')"
expect_reject "health claim, item cost is a string" north claim_detail_ck \
  "$(claim health '{"hospital":"BV Chợ Rẫy","days_inpatient":5,"items":[{"code":"BED","cost":"1000000"}]}')"
expect_reject "health claim, item is a number, not an object" north claim_detail_ck \
  "$(claim health '{"hospital":"BV Chợ Rẫy","days_inpatient":5,"items":[7]}')"
expect_reject "property claim, photos_count is a string" north claim_detail_ck \
  "$(claim property '{"damaged_area_m2":35.5,"cause":"flood","photos_count":"12"}')"
expect_reject "type/detail mismatch: claim_type property with a motor detail" north claim_detail_ck \
  "$(claim property '{"plate":"29A-123.45","damage_level":"light","parts":["door"],"garage":"Gara X"}')"
expect_reject "type/detail mismatch: claim_type health with a property detail" north claim_detail_ck \
  "$(claim health '{"damaged_area_m2":35.5,"cause":"flood","photos_count":12}')"
expect_reject "unknown claim_type" north claim_detail_ck \
  "$(claim boat '{"plate":"29A-123.45"}')"
expect_reject "claim with NULL detail" north claim_detail_ck \
  "INSERT INTO claim VALUES (999001, $NORTH_POLICY, $OFFICE, '2025-05-01', 'motor', 1000000, 'pending', NULL)"
expect_reject "claim on north whose policy is not on north" north claim_policy_id_fkey \
  "INSERT INTO claim VALUES (999001, 999999, $OFFICE, '2025-05-01', 'property', 1000000, 'pending', '{\"damaged_area_m2\":35.5,\"cause\":\"flood\",\"photos_count\":12}')"
expect_accept "positive control: valid motor claim" north \
  "$(claim motor '{"plate":"29A-123.45","damage_level":"light","parts":["door","hood"],"garage":"Gara X"}')"
expect_accept "positive control: valid health claim" north \
  "$(claim health '{"hospital":"BV Chợ Rẫy","days_inpatient":5,"items":[{"code":"BED","cost":1000000}]}')"
expect_accept "positive control: valid property claim" north \
  "$(claim property '{"damaged_area_m2":35.5,"cause":"flood","photos_count":12}')"

# expect_check_fail NAME STATIONS CHANGE_SQL UNDO_SQL   (STATIONS: one name or "a,b")
expect_check_fail() {
  local out rc s
  echo "  -- $1"
  echo "     change on $2: $3"
  for s in $(echo "$2" | tr ',' ' '); do
    $SQL "$s" -c "$3" >/dev/null || { echo "     could not apply the change on $s"; FAILS=$((FAILS+1)); return; }
  done
  out=$(make --no-print-directory check 2>&1); rc=$?
  if [ $rc -ne 0 ]; then
    echo "     make check exit=$rc (failed as expected); its FAIL lines:"
    echo "$out" | grep -E '^  FAIL \[' | sed 's/^  /       /'
  else
    echo "     make check exit=0: NOT DETECTED (WRONG)"; FAILS=$((FAILS+1))
  fi
  for s in $(echo "$2" | tr ',' ' '); do
    $SQL "$s" -c "$4" >/dev/null || { echo "     UNDO FAILED on $s: $4"; FAILS=$((FAILS+1)); }
  done
  echo "     undone: $4"
}

echo
echo "== Part 2: tampering that make check must report"
expect_check_fail "holder_id $NORTH_HOLDER (a north holder) also inserted on central" central \
  "INSERT INTO policyholder VALUES ($NORTH_HOLDER, 'DUP TEST', 1990, 'central')" \
  "DELETE FROM policyholder WHERE holder_id = $NORTH_HOLDER AND full_name = 'DUP TEST'"
expect_check_fail "catalog row plan PL01 renamed on south only" south \
  "UPDATE plan SET name = name || ' [changed]' WHERE plan_code = 'PL01'" \
  "UPDATE plan SET name = replace(name, ' [changed]', '') WHERE plan_code = 'PL01'"
expect_check_fail "catalog row office $OFFICE region changed on north only" north \
  "UPDATE office SET region = region || '-x' WHERE office_id = $OFFICE" \
  "UPDATE office SET region = replace(region, '-x', '') WHERE office_id = $OFFICE"
expect_check_fail "JSONB/relational mismatch: claim_motor.garage of claim $MOTOR_CLAIM changed on north" north \
  "UPDATE claim_motor SET garage = 'TAMPERED' WHERE claim_id = $MOTOR_CLAIM" \
  "UPDATE claim_motor m SET garage = c.detail->>'garage' FROM claim c WHERE c.claim_id = m.claim_id AND m.garage = 'TAMPERED'"
expect_check_fail "JSONB/relational mismatch: one claim_motor_part row of claim $MOTOR_CLAIM deleted on north" north \
  "DELETE FROM claim_motor_part WHERE (claim_id, part) = (SELECT claim_id, part FROM claim_motor_part WHERE claim_id = $MOTOR_CLAIM ORDER BY part LIMIT 1)" \
  "INSERT INTO claim_motor_part SELECT c.claim_id, e FROM claim c, jsonb_array_elements_text(c.detail->'parts') e WHERE c.claim_id = $MOTOR_CLAIM ON CONFLICT DO NOTHING"
expect_check_fail "JSONB/relational mismatch only: detail.garage of claim $MOTOR_CLAIM changed identically on north AND the reference (reconstruction still equal)" north,reference \
  "UPDATE claim SET detail = jsonb_set(detail, '{garage}', '\"Gara TAMPERED\"') WHERE claim_id = $MOTOR_CLAIM" \
  "UPDATE claim c SET detail = jsonb_set(c.detail, '{garage}', to_jsonb(m.garage)) FROM claim_motor m WHERE m.claim_id = c.claim_id AND c.claim_id = $MOTOR_CLAIM"
expect_check_fail "holder inserted on north with key 3000001 from central's residue class (mod 3 = 1)" north \
  "INSERT INTO policyholder VALUES (3000001, 'RESIDUE TEST', 1990, 'north')" \
  "DELETE FROM policyholder WHERE holder_id = 3000001 AND full_name = 'RESIDUE TEST'"

echo
echo "== Part 3: make check after cleanup"
out=$(make --no-print-directory check 2>&1); rc=$?
echo "$out" | tail -n 1
if [ $rc -ne 0 ]; then echo "$out" | grep -E '^  FAIL'; FAILS=$((FAILS+1)); fi

echo
if [ $FAILS -eq 0 ]; then echo "NEGATIVE TESTS PASSED"; exit 0; fi
echo "NEGATIVE TESTS: $FAILS expectation(s) not met"; exit 1
