# Demo note: D1–D8

Chạy mọi lệnh từ repo root (thư mục có `.git`, `build.sh`, `Makefile`).

## D0 Check kết nối (trước khi build)
```sh
make describe DEPLOY=deploy.toml
DEPLOY=deploy.toml scripts/ridb.sh preflight A
DEPLOY=deploy.toml scripts/ridb.sh preflight B
```
- Không bắt buộc: `make all` tự chạy đúng preflight này ở stage 2. Chạy trước để cho thấy cả hai machine đều trả lời.
- → `make describe`: `k = 2 machines`, mỗi machine một dòng gồm địa chỉ, các station và port, rồi SSH login và key
  của machine B. Lệnh này chỉ đọc `deploy.toml`.
- → `preflight A` (machine này): các dòng `ok` cho docker, Compose, make, Python và từng port.
- → `preflight B`: cũng các dòng đó, lấy qua SSH. Nếu chúng in ra thì SSH tới machine B chạy được với login và key
  trong `deploy.toml`.
- Port: `ok    port … free` trước khi build; `ok    port … in use by this project` khi hệ thống đã chạy sẵn.
- Chạy được khi chưa có gì đang chạy. Nó không start và không thay đổi gì.

## D1 Build trên hai machine
```sh
make all DEPLOY=deploy.toml
make ps DEPLOY=deploy.toml
```
- → `make all` (~30 s) kết thúc bằng `check OK: 127 passed, 0 failed`, bản đồ station, `entry UI : http://<A>:8001/`,
  `dashboard: http://<A>:8002/`.
- → `make ps`: `ridb-a-central-1`, `-north-1`, `-reference-1`, `-entry-1`, `-dash-1` trên machine A, `ridb-b-south-1`
  trên machine B; các station `Up … (healthy)`.
- Browser, `http://<A>:8002/` (Monitoring): 4 tile xanh; `policyholder` north 7934, central 3389, south 8677.
- `deploy.toml` liệt kê các machine (địa chỉ, SSH login, key), station nào chạy ở đâu, và các port.
  Bố trí khác = file khác: `make all DEPLOY=<file>`.
- `make all` là lệnh đề bài yêu cầu: chạy toàn bộ từ máy sạch, không thao tác tay. Nó chính là
  `./build.sh deploy.toml` và tự làm sáu stage:
  1. resolve `deploy.toml` và in bản đồ station
  2. preflight từng machine: SSH, Docker, Compose, make, python3, port
  3. sync code sang machine còn lại (tar qua SSH)
  4. start các station: `make up MACHINE=A`, `make up MACHINE=B`, chờ `SELECT 1` trên từng station
  5. `make data`, `make load`, `make link`, `make check`
  6. `make entry`, `make dash`, in các URL
- Dữ liệu đã load sẵn: stage 5 in `make data, make load: SKIPPED, data kept`, rồi vẫn link và check.
- Sau `make down DEPLOY=deploy.toml` (service dừng, dữ liệu còn): vẫn lệnh `make all` đó dựng lại mọi thứ.
- Từ trống: `./build.sh deploy.toml --reset` là cùng lần build đó, nhưng xóa các data volume trước, nên stage 5
  generate và load luôn (~45 s). Sau nó không cần chạy thêm gì: nó kết thúc bằng check và các URL. Dùng trước
  buổi demo, hoặc dùng làm chính D1 khi muốn cho xem build từ trống.
- Nếu bị hỏi "build làm những gì?": sáu stage trên; stage 4–6 chính là các make target của đề bài, theo thứ tự.
- Nếu bị hỏi "vì sao có build.sh?": `make all` phải tác động lên hai machine. `build.sh` là thứ nó gọi: script này
  chạy từng target trên đúng machine qua SSH, từ một file config duy nhất.

## D2 Quy tắc fragmentation và key
```sh
make check DEPLOY=deploy.toml
```
- → 12 group (`== Reachability` … `== Queries`), 127 dòng `PASS`, dòng cuối `check OK: 127 passed, 0 failed`.

## D3 Q1 và Q2
```sh
make query Q=1 EXPLAIN=1 DEPLOY=deploy.toml
make query Q=2 DEPLOY=deploy.toml
```
- → Q1 (trên north): chỉ có `Seq Scan on public.…`, `stations touched: north; Foreign Scan nodes: 0`, 25 dòng,
  `reference: IDENTICAL (25 rows, …)`.
- → Q2 (trên central): 3 dòng, central 10.179222, north 9.652535, south 9.806620; `reference: IDENTICAL (3 rows, …)`.
- Trang Queries: "Q1 on north", "Q2 on central". Raw SQL: mục "Raw SQL (tùy chọn)", khối D3.

## D4 Q3 cross-region
```sh
make query Q=3 EXPLAIN=1 DEPLOY=deploy.toml
make query Q=3 ON=south DEPLOY=deploy.toml
```
- → `parameters: office 27 (…), month 2025-01: 135 claims, 14 cross-region [rule]`; 6 `Foreign Scan`;
  `stations touched: central, north, south`; `135 rows`; `rows by storing station: north 9, central 5, south 121`;
  `reference: IDENTICAL`.
- → chỉ trên south: `121 rows`, `reference: DIFFERENT: … missing 14`, `query FAILED`, make exit 2 (đúng chủ ý).
- Trang Queries: "Q3 on central + ANALYZE", "Q3 on south". Raw SQL: khối D4.

## D5 Q4 = Q5
```sh
make query Q=4,5 DEPLOY=deploy.toml 2>&1 | grep -E "rows in|reference|Q4 claim"
```
- → hai lần `3690 rows in … ms` và `reference: IDENTICAL`, rồi `Q4 claim IDs = Q5 claim IDs: YES (3690 vs 3690)`.
- Trang Queries: "Q4 on central", "Q5 on central", "Q4 = Q5?". Raw SQL: khối D5.

## D6 Delay 30 ms
```sh
make delay-on DEPLOY=deploy.toml
for q in 1 2 3; do make query Q=$q DEPLOY=deploy.toml 2>&1 | grep "rows in"; done
make delay-off DEPLOY=deploy.toml
make delay-status DEPLOY=deploy.toml 2>&1 | head -n 1
```
- → `delay ON: 30 ms on packets from the central container (eth0) to <B>`.
- → Q1 ~18 ms (như khi không delay), Q2 ~3.2 s (không delay: ~0.7 s), Q3 ~1.6 s (không delay: ~0.19 s).
- → `delay OFF: removed the 30 ms qdisc from the central container (eth0)`, rồi
  `delay: off (configured delay_ms = 30; …)`.
- Bật/tắt delay chỉ làm được trên terminal. Khi delay đang bật, trang Queries cũng chậm đi như vậy. Raw SQL: khối D6.

## D7 Insert (các lệnh này ghi dòng mới)
```sh
DEPLOY=deploy.toml python3 scripts/demo.py d7
make query Q=3 DEPLOY=deploy.toml 2>&1 | grep -E "rows in|reference"
make check DEPLOY=deploy.toml 2>&1 | tail -n 1
```
- → `[1]` holder trên south (machine B), `[2]` policy trên south, `[3]` claim `stored on north … flagged cross-region`,
  `[4]` `100 written`; mọi tile `PASS … <= 2.0 s`; `demo d7: OK`; dòng `RESULT` cho biết `holder=`, `cross_claim=`.
- → `136 rows` (135 + claim mới), `reference: IDENTICAL`; `check OK: 127 passed, 0 failed`.
- Trang New contract làm cùng việc đó bằng tay. Raw SQL, một dòng được lưu ở đâu: khối D7.

## D8 Station bị down
```sh
make stop STATION=south DEPLOY=deploy.toml
make query Q=1 DEPLOY=deploy.toml 2>&1 | tail -n 3
make query Q=2 DEPLOY=deploy.toml 2>&1 | tail -n 4
curl -s -w '\nHTTP %{http_code}\n' -X POST -H 'Content-Type: application/json' \
  -d '{"full_name":"Demo Down","birth_year":1980,"home_region":"south"}' \
  "$(python3 ridb/config.py --deploy deploy.toml app-url entry)api/holder"
make start STATION=south DEPLOY=deploy.toml
make query Q=2 DEPLOY=deploy.toml 2>&1 | tail -n 4
```
- → `ridb: south stopped on machine B`; trang Monitoring: tile south chuyển đỏ.
- → Q1 vẫn chạy: `25 rows in … ms`, `reference: IDENTICAL` (north nằm trên machine A).
- → Q2 fail sau ~4 s: `query FAILED: Q2 failed: could not connect to server "south" … Connection timed out`.
- → lệnh `curl` yêu cầu entry service (URL lấy từ `deploy.toml`) insert một holder cho south: `HTTP 503`,
  `south (machine B, …) is unreachable … Nothing was written; the write is not redirected to another station.`
  Chỉ chạy nó khi south đang stop: nếu south đang chạy thì nó insert một holder.
- → `ridb: south ready: SELECT 1 on <B>:5435`; tile chuyển xanh; Q2 lại trả về 3 dòng, `reference: IDENTICAL`.
- Tất cả trong một lệnh (có ghi dòng mới): `DEPLOY=deploy.toml python3 scripts/demo.py d8 --station south` →
  `south tile red`, các write `HTTP 503`, `failures only for south`, `south tile green`, `demo d8: OK`.

## Raw SQL (tùy chọn)
- Chỉ dùng khi muốn gõ raw SQL ở D3–D7; các lệnh `make query` ở trên không cần phần này. Paste một lần cho mỗi terminal:
```sh
sql() { DEPLOY=deploy.toml scripts/ridb.sh sql "$@"; }
each() { for s in north central south; do echo "-- $s"; sql $s -c "$1"; done; }
read -r -d '' Q1 <<'SQL'
SELECT p.plan_code, pl.name AS plan_name, pl.line, count(*) AS policies, sum(p.premium) AS total_premium
FROM policy p JOIN policyholder h ON h.holder_id = p.holder_id JOIN plan pl ON pl.plan_code = p.plan_code
WHERE h.home_region = 'north' AND p.start_date >= DATE '2025-01-01' AND p.start_date < DATE '2026-01-01'
GROUP BY p.plan_code, pl.name, pl.line ORDER BY p.plan_code
SQL
read -r -d '' Q2 <<'SQL'
WITH premium AS (
    SELECT h.home_region AS region, sum(p.premium) AS total_premium
    FROM all_policy p JOIN all_policyholder h ON h.holder_id = p.holder_id
    WHERE p.start_date >= DATE '2025-01-01' AND p.start_date < DATE '2026-01-01' GROUP BY h.home_region
), approved AS (
    SELECT h.home_region AS region, sum(c.amount) AS approved_amount
    FROM all_claim c JOIN all_policy p ON p.policy_id = c.policy_id
    JOIN all_policyholder h ON h.holder_id = p.holder_id
    WHERE c.status = 'approved' AND c.claim_date >= DATE '2025-01-01' AND c.claim_date < DATE '2026-01-01'
    GROUP BY h.home_region
)
SELECT coalesce(pr.region, a.region) AS region, coalesce(a.approved_amount, 0) AS approved_amount,
       coalesce(pr.total_premium, 0) AS total_premium,
       round(coalesce(a.approved_amount, 0) / nullif(pr.total_premium, 0), 6) AS claim_ratio
FROM premium pr FULL JOIN approved a ON a.region = pr.region ORDER BY region
SQL
read -r -d '' Q3 <<'SQL'
SELECT c.claim_id, c.claim_date, c.claim_type, c.amount, c.status, c.policy_id, h.holder_id, h.home_region,
       o.region AS office_region, (h.home_region <> o.region) AS cross_region
FROM all_claim c JOIN office o ON o.office_id = c.office_id
JOIN all_policy p ON p.policy_id = c.policy_id JOIN all_policyholder h ON h.holder_id = p.holder_id
WHERE c.office_id = 27 AND o.region = 'south'
  AND c.claim_date >= DATE '2025-01-01' AND c.claim_date < (DATE '2025-01-01' + INTERVAL '1 month')::date
ORDER BY c.claim_id
SQL
read -r -d '' Q4 <<'SQL'
SELECT c.claim_id, (c.detail ->> 'days_inpatient')::integer AS days_inpatient, t.total_cost
FROM all_claim c CROSS JOIN LATERAL (
    SELECT sum((i.item ->> 'cost')::numeric) AS total_cost
    FROM jsonb_array_elements(c.detail -> 'items') AS i(item)
) t
WHERE c.claim_type = 'health' AND c.detail @@ '$.days_inpatient >= 5' AND t.total_cost > 20000000
ORDER BY c.claim_id
SQL
read -r -d '' Q5 <<'SQL'
SELECT ch.claim_id, ch.days_inpatient::integer AS days_inpatient, sum(i.cost) AS total_cost
FROM all_claim_health ch JOIN all_claim_health_item i ON i.claim_id = ch.claim_id
WHERE ch.days_inpatient >= 5
GROUP BY ch.claim_id, ch.days_inpatient HAVING sum(i.cost) > 20000000 ORDER BY ch.claim_id
SQL
echo "${#Q1} ${#Q2} ${#Q3} ${#Q4} ${#Q5}"
```
- → `375 935 517 372 293`: đã nạp đủ năm query. Đây đúng là text hệ thống chạy (`sql/queries/q*.sql`;
  Q3 với mặc định office 27, tháng 2025-01). `all_<table>` là view của central gộp ba station.
- `sql <station> -c "<SQL>"` chạy psql tới station đó, theo địa chỉ ghi trong `deploy.toml`; station = `north`,
  `central`, `south`, `reference`. `each "<SQL>"` hỏi lần lượt north, central và south.
- Chỉ một station, hoặc reference: `"${Q3//all_/}"`. Xem plan thay vì các dòng: `"EXPLAIN (VERBOSE) $Q3"`.
- Khối D3:
```sh
sql north -c "$Q1" | tail -n 2
sql north -c "EXPLAIN (VERBOSE) $Q1" | grep "Scan on"
sql central -c "$Q2"
sql reference -c "${Q2//all_/}"
```
- → `(25 rows)`; 3 dòng plan, đều là `Seq Scan on public.…`; cùng 3 dòng từ central và từ reference.
- Khối D4:
```sh
sql central -c "$Q3" | tail -n 2
sql central -c "EXPLAIN (VERBOSE) $Q3" | grep -E "Foreign Scan on|Remote SQL.*WHERE"
each "${Q3//all_/}" | grep -E "^-- |rows\)"
```
- → `(135 rows)`; 6 `Foreign Scan on north.…`/`south.…`, hai scan trên claim có
  `WHERE ((claim_date >= '2025-01-01')) AND ((claim_date < '2025-02-01')) AND ((office_id = 27))`;
  từng station riêng lẻ: north `(9 rows)`, central `(5 rows)`, south `(121 rows)`.
- Khối D5:
```sh
sql central -c "$Q4" | tail -n 2
sql central -c "$Q4" | cksum; sql central -c "$Q5" | cksum
```
- → `(3690 rows)`; hai dòng bằng nhau `828124503 147695`: bản jsonb và bản quan hệ cho cùng output.
- Khối D6, khi delay đang bật:
```sh
sql central -c '\timing on' -c "$Q2" | tail -n 1
```
- → `Time: ~3100 ms` (không delay: ~640 ms).
- Khối D7. Dùng các id trong dòng `RESULT` của `demo.py d7`; hai id dưới đây là dòng có sẵn của lần load mới:
```sh
ID=306
H=1
each "SELECT claim_id, policy_id, office_id, claim_date, claim_type FROM claim WHERE claim_id = $ID"
sql central -c "SELECT claim_id, policy_id, office_id, claim_type FROM all_claim WHERE claim_id = $ID"
each "SELECT holder_id, full_name, home_region FROM policyholder WHERE holder_id = $H"
sql north -c "SELECT claim_type, jsonb_pretty(detail) FROM claim WHERE claim_id = $ID"
sql north -c "SELECT * FROM claim_health WHERE claim_id = $ID"
sql north -c "SELECT * FROM claim_health_item WHERE claim_id = $ID"
```
- → claim 306: north `(1 row)` (`306 | 23169 | 27 | 2025-01-13 | health`), central `(0 rows)`, south `(0 rows)`;
  qua view `all_claim` của central: `(1 row)`.
- → holder 1: north `(0 rows)`, central `(0 rows)`, south `(1 row)` (`1 | Lê Ngọc Hương | south`).
- → jsonb: `hospital` BV Bạch Mai, `days_inpatient` 2, item DRUG 11800000 và BED 2600000; bản quan hệ: cùng nội
  dung trong `claim_health` (1 dòng) và `claim_health_item` (2 dòng). Loại khác: `claim_motor`, `claim_motor_part`,
  `claim_property`.
- Cách tương đương, psql ngay trong container của station. Các lệnh này không đọc config; tên lấy từ `make ps`:
```sh
docker exec ridb-a-north-1 psql -U postgres -d insurance -c "SELECT count(*) FROM claim"
docker exec ridb-a-central-1 psql -U postgres -d insurance -c "SELECT count(*) FROM all_claim"
DEPLOY=deploy.toml scripts/ridb.sh on B \
  docker exec ridb-b-south-1 psql -U postgres -d insurance -c "SELECT count(*) FROM claim"
```
- → `23796`, `60000`, `25893`.
- Paste: mọi khối ở đây paste nguyên cả khối được. Dòng lệnh tự thêm có `docker exec -i`, `docker run -i` hoặc `ssh`
  thì cần `</dev/null` ở cuối: với bash 5.0 trở xuống, nếu không nó nuốt mất các dòng paste phía sau.

## Trước buổi demo, recovery
- Từ trống (xóa mọi dòng đã insert sau lần load, ~45 s, xem D1): `./build.sh deploy.toml --reset`
- Quên tắt delay: `make delay-off DEPLOY=deploy.toml`
- Một station chưa chạy lại: `make start STATION=south DEPLOY=deploy.toml`
- Cả một machine chưa chạy lại: `make up MACHINE=B DEPLOY=deploy.toml`
- Web app hoặc entry service không trả lời: `make dash DEPLOY=deploy.toml`, `make entry DEPLOY=deploy.toml`
- Trường hợp khác: [RUNBOOK.md](RUNBOOK.md), mục Recovery.

## Environment (tùy chọn)
- Control device cần: `bash`, `python3` ≥ 3.8, `make`, `tar`, `ssh`. Docker chạy trên các machine.
- Nếu thích dùng conda: `bash scripts/setup_conda_env.sh`, rồi `conda activate ridb` (python 3.10 + make;
  Docker, ssh và tar chỉ được check).

## Các thứ nằm ở đâu
- `<A>`, `<B>`: `host` của từng machine trong `deploy.toml`. `make describe DEPLOY=deploy.toml` in ra bản đồ.
- File config: `make … DEPLOY=<file>`; `./build.sh <file>`; `DEPLOY=<file> scripts/ridb.sh …` và
  `DEPLOY=<file> python3 scripts/demo.py …` (biến môi trường); `python3 ridb/config.py --deploy <file> …`.
  Nếu bỏ qua, mỗi lệnh đều đọc `deploy.toml`.
- Web app `http://<A>:8002/`: Monitoring `/`, New contract `/entry`, Records `/records`, Queries `/query`,
  Figures `/figures`. Entry service: `http://<A>:8001/`.
- Các giá trị sau dấu → lấy từ một lần load `lab` mới trên hai machine. Runbook đầy đủ: [RUNBOOK.md](RUNBOOK.md).
  English: [DEMO_NOTE.md](DEMO_NOTE.md).
