# Regional Insurance Database — Thiết kế và kế hoạch triển khai

CS5104 Advanced Database Systems · đồ án nhóm cuối kỳ · Đề 5 (Bảo hiểm ba văn phòng vùng)

English version: [DESIGN_AND_PLAN.md](DESIGN_AND_PLAN.md)

## Về tài liệu này

**Mục tiêu.** Lấy một schema bảo hiểm tập trung và phân tán nó trên **ba station PostgreSQL 18**
(`north`, `central`, `south`) chạy trên **ít nhất hai machine trong một mạng LAN**. Hệ thống phải
trả lời năm query cố định với kết quả giống hệt một reference database tập trung, nhận dữ liệu mới
qua entry UI, hiển thị trạng thái trên một dashboard trực tiếp, và được đo cả khi có lẫn khi không
có độ trễ mạng 30 ms. Một file config mô tả các machine, và một script build toàn bộ hệ thống từ
file đó cho số machine bất kỳ k ≥ 2.

**Tài liệu này là gì.** Bản mô tả duy nhất về những gì nhóm build và lý do: các yêu cầu phải đáp
ứng (mục 0), thiết kế phân tán (mục 1), cách deploy và vận hành (mục 2–7), và thứ tự hiện thực
cùng kiểm thử (mục 8). Có thể đọc tài liệu này mà không cần file nào khác. "Đề bài" luôn có nghĩa
là các yêu cầu của môn học được tóm tắt ở mục 0.

**Cách đọc.**

| Nếu bạn muốn… | Đọc |
|---|---|
| Hiểu đề bài và những gì được chấm điểm | Mục 0 |
| Bảo vệ thiết kế phân tán trong phần vấn đáp | Mục 1, sau đó mục 9 |
| Deploy trên machine của riêng bạn | Mục 2 và 7 (và `README.md` cho các lệnh) |
| Biết các bước check và phép đo chứng minh điều gì | Mục 4 và 6 |
| Xem những gì được build, theo thứ tự nào, và mỗi bước được nghiệm thu ra sao | Mục 8 |
| Xem những gì còn chưa được chứng minh | Mục 10 |

**Thuật ngữ.** Một *station* là một instance PostgreSQL giữ dữ liệu của một vùng. Một *machine* là
một host vật lý; một machine có thể chạy nhiều station. *Coordinator* là station `central`, đồng
thời trả lời các query toàn cục thông qua `postgres_fdw`. *Reference* là một bản sao riêng, không
fragment, của dữ liệu, chỉ dùng để verify kết quả. Một *fragment* là phần của một bảng được lưu
trên một station. *Control device* là nơi chạy `build.sh`.

**Trạng thái.** Được cập nhật khi một phase vượt qua bước kiểm tra chất lượng độc lập của nó.

| Phase (mục 8) | Trạng thái |
|---|---|
| 0 — Config, build, transport | Xong. Đã verify trên hai machine thật (k = 2) |
| 1 — Schema, load, check | Xong. Đã verify trên hai machine thật (k = 2), mini và lab |
| 2 — Query, delay, bench | Xong. Đã verify trên hai machine thật (k = 2) |
| 3 — Entry UI, dashboard | Xong. Đã verify trên hai machine thật (k = 2) |
| 4 — Sẵn sàng bảo vệ | Xong trên hai machine thật (k = 2): `make all` từ volume trống, runbook, các lần rehearsal có bấm giờ, README. Nhóm còn phải làm: report, slide, tag `final` |

Chưa có lần chạy thật nào trên ba machine (k = 3); mới chỉ test phần resolve config cho trường hợp này.

---

## 0. Đề bài

### 0.1 Bối cảnh và dữ liệu

Một công ty bảo hiểm hoạt động ở ba vùng, mỗi vùng có các văn phòng (`office`) riêng. Một hợp đồng
(`policy`) được lưu tại văn phòng vùng đã phát hành nó. Một người được bảo hiểm (`policyholder`)
có thể nộp hồ sơ bồi thường (`claim`) tại văn phòng ở vùng khác; khoảng 5–10% claim được nộp theo
cách đó.

| Vùng / station | Tỷ lệ người được bảo hiểm |
|---|---:|
| `north` | 40% |
| `central` (coordinator) | 17% |
| `south` | 43% |

Dữ liệu chỉ đến từ generator của giảng viên, `datagen/de05_insurance/generate.py`, với seed cố
định **846051**. Không được sửa file này. Size `mini` gồm vài chục dòng để xem xét bằng mắt. Size
`lab` dùng để đo: 20.000 người được bảo hiểm, 40.000 hợp đồng, 60.000 hồ sơ bồi thường, 30 văn
phòng, 25 gói bảo hiểm (`plan`). Generator ghi một file CSV cho mỗi bảng và một file `summary.json`
chứa số dòng theo bảng, theo vùng, số dòng cross-region, và theo loại claim.

### 0.2 Schema tập trung

Không được thêm, xóa hay đổi tên bảng và cột. Được phép thêm index, `CHECK` constraint và view.

| Bảng | Cột | Khóa |
|---|---|---|
| `plan` | `plan_code text`, `name text`, `line text` (motor, health, property) | PK `plan_code` |
| `office` | `office_id integer`, `name text`, `region text` | PK `office_id` |
| `policyholder` | `holder_id integer`, `full_name text`, `birth_year smallint`, `home_region text` | PK `holder_id` |
| `policy` | `policy_id integer`, `holder_id integer`, `plan_code text`, `start_date date`, `end_date date`, `premium numeric` | PK `policy_id`; FK `holder_id → policyholder`, `plan_code → plan` |
| `claim` | `claim_id integer`, `policy_id integer`, `office_id integer`, `claim_date date`, `claim_type text` (motor, health, property), `amount numeric`, `status text` (pending, approved, rejected), `detail jsonb` | PK `claim_id`; FK `policy_id → policy`, `office_id → office` |
| `claim_motor` | `claim_id integer`, `plate text`, `damage_level text` (light, medium, heavy), `garage text` | PK `claim_id`; FK `claim_id → claim` |
| `claim_motor_part` | `claim_id integer`, `part text` | PK `(claim_id, part)`; FK `claim_id → claim_motor` |
| `claim_health` | `claim_id integer`, `hospital text`, `days_inpatient smallint` | PK `claim_id`; FK `claim_id → claim` |
| `claim_health_item` | `claim_id integer`, `code text`, `cost numeric` | PK `(claim_id, code)`; FK `claim_id → claim_health` |
| `claim_property` | `claim_id integer`, `damaged_area_m2 numeric`, `cause text`, `photos_count smallint` | PK `claim_id`; FK `claim_id → claim` |

`claim.detail` chứa cùng thông tin với các dòng chi tiết dạng quan hệ của claim. Hình dạng của nó
phụ thuộc vào `claim_type`:

| Loại | JSON | Dạng quan hệ tương đương |
|---|---|---|
| `motor` | `plate`, `damage_level`, `garage`: string. `parts`: array các string | `claim_motor`; một dòng `claim_motor_part` cho mỗi phần tử của `parts` |
| `health` | `hospital`: string. `days_inpatient`: number. `items`: array các `{code: string, cost: number}` | `claim_health`; một dòng `claim_health_item` cho mỗi phần tử của `items` |
| `property` | `damaged_area_m2`, `photos_count`: number. `cause`: string | `claim_property` |

### 0.3 Năm query

| | Query |
|---|---|
| Q1 | Tổng premium theo từng gói bảo hiểm (plan) của người được bảo hiểm miền Bắc, năm 2025 |
| Q2 | Tỷ lệ bồi thường theo vùng, năm 2025, trên cả ba station: `amount` đã approved chia cho tổng premium |
| Q3 | Các claim nộp tại một văn phòng miền Nam trong một tháng, bao gồm cả người được bảo hiểm từ vùng khác |
| Q4 | Các claim health có `days_inpatient ≥ 5` và tổng cost của các item > 20 triệu VND, lấy từ cột `jsonb` |
| Q5 | Giống Q4, lấy từ `claim_health` và `claim_health_item` |

### 0.4 Ràng buộc cứng

1. Mỗi station giữ dữ liệu của vùng mình. Không được gom dữ liệu về một station.
2. Mọi bảng được fragment phải đầy đủ (complete), tái dựng được (reconstructible) và tách rời
   (disjoint).
3. Q1 chạy hoàn toàn trên một station; `EXPLAIN` của nó không có `Foreign Scan`.
4. Coordinator trả lời Q1–Q5 với kết quả giống hệt reference tập trung.
5. Mọi primary key và foreign key hoặc được enforce, hoặc check được bằng một query.
6. Schema không bị thay đổi (xem 0.2).

Deploy: machine A chạy coordinator, entry UI và dashboard; machine B chạy ít nhất một station. File
`deploy.toml` ghi lại station → machine, địa chỉ và port. Các port PostgreSQL được publish trên
LAN, các query cross-station dùng `postgres_fdw`, và coordinator có một view `all_<table>` cho mỗi
bảng được fragment. Các make target bắt buộc: `up MACHINE=A|B`, `data`, `load`, `link`, `check`,
`bench`, `delay-on`, `delay-off`, `entry`, `dash`, `all`, `down`.

Entry UI: thêm một đối tượng chính và một dòng phụ thuộc, kể cả dòng cross-region; hiển thị đúng
các field cho loại `jsonb` được chọn; write trực tiếp vào đúng station, `jsonb` và các dòng quan hệ
trong cùng một transaction; cho biết đã write vào station và machine nào; khi station không kết
nối được thì báo lỗi và không bao giờ write sang nơi khác; có chức năng "thêm N dòng ngẫu nhiên".

Dashboard: mỗi station một tile gồm machine, địa chỉ, trạng thái xanh/đỏ và số dòng theo từng
bảng, đọc trực tiếp từ từng station (không qua `postgres_fdw`); một bảng tổng hợp so với
reference; một event log (dòng mới, mất kết nối, kết nối lại); refresh trong vòng 2 giây.

### 0.5 Những gì phải demo và giải thích

| Demo | Thao tác | Phải cho thấy |
|---|---|---|
| D1 | `make all` trên ≥ 2 machine | 3 station đang chạy, số dòng của các fragment đúng như kỳ vọng, 3 tile xanh |
| D2 | `make check` | Ba quy tắc fragmentation được thỏa; PK và FK đúng trên toàn hệ thống |
| D3 | Q1, Q2 | Kết quả giống reference; Q1 không có `Foreign Scan` |
| D4 | Q3 | Kết quả đúng; nó chạm đến những station nào và vì sao |
| D5 | Q4, Q5 | Phiên bản `jsonb` và phiên bản quan hệ khớp nhau |
| D6 | Bật/tắt delay, chạy lại Q1–Q3 | Q1 gần như không đổi; Q2, Q3 chậm hơn; giải thích mức tăng |
| D7 | Insert một dòng trên station của machine B, một dòng cross-region, 100 dòng ngẫu nhiên | Đúng tile thay đổi trong vòng 2 s; Q3 thấy dòng mới; D2 vẫn pass |
| D8 | Stop một station trên machine B, rồi start lại | Tile đỏ rồi xanh; entry báo lỗi trong lúc station down; Q1 vẫn chạy; Q2 fail, rồi chạy lại được |

| Số liệu | Cần giải thích |
|---|---|
| N1 | Số dòng mỗi fragment: vì sao có các tỷ lệ đó, và tổng khớp với reference |
| N2 | Các station mà mỗi query chạm đến, lấy từ `EXPLAIN (VERBOSE)`: các node `Foreign Scan` và những điều kiện nào được pushdown |
| N3 | Thời gian Q1–Q3 khi có và không có delay 30 ms, giải thích bằng số round trip và các station ở xa, cùng machine so với khác machine |
| N4 | Tỷ lệ dòng cross-region; vì sao chúng buộc Q3 phải đi qua mạng; dự đoán cho mức 30% |
| N5 | Kích thước của `jsonb` so với dạng quan hệ, khi có và không có GIN index |

Phương pháp đo: mỗi query chạy 5 lần, bỏ lần đầu, lấy median. Lưu `results/results.csv` và output
`EXPLAIN` của Q1–Q5.

Sản phẩm nộp: một báo cáo (PDF, A4, tối đa 10 trang), repository GitHub gắn tag `final` với
`README.md` hướng dẫn cách build lại hệ thống và công khai việc dùng AI hỗ trợ, slide, và một buổi
bảo vệ trực tiếp 25 phút (12 phút demo D1–D8). Thang điểm: thiết kế 1,5, hệ thống chạy được 3,5,
số liệu và báo cáo 2,5, vấn đáp 2,5. Chỉ chạy trên một machine thì điểm hệ thống bị giới hạn còn
một nửa.

---

## 1. Thiết kế phân tán

### 1.1 Fragmentation và allocation

Hệ thống luôn có ba station, `north`, `central` và `south`, vì đề bài cố định chúng. Chỉ có số
machine là thay đổi.

| Bảng | Fragmentation | Predicate hoặc bảng cha | Được enforce bởi |
|---|---|---|---|
| `policyholder` | Primary horizontal | `home_region = '<station>'` | `CHECK (home_region IS NOT NULL AND home_region = '<station>')` |
| `policy` | Derived horizontal | theo `policyholder` qua `holder_id` | FK local, `CHECK (holder_id IS NOT NULL)` |
| `claim` | Derived horizontal | theo `policy` qua `policy_id` | FK local, `CHECK (policy_id IS NOT NULL)`, `CHECK` cho JSONB |
| `claim_motor`, `claim_health`, `claim_property` | Derived horizontal | theo `claim` | FK local từ schema |
| `claim_motor_part`, `claim_health_item` | Derived horizontal | theo bảng subtype của chúng | FK local từ schema |
| `plan`, `office` | Replicated đến mọi station | bản sao đầy đủ | load từ cùng một CSV, được `make check` so sánh |

**Năm lựa chọn, và nhóm dùng những lựa chọn nào.** Đề bài đưa ra năm lựa chọn cho mỗi bảng. Nhóm
dùng ba: một primary horizontal fragmentation (`policyholder`), bảy derived horizontal
fragmentation, và hai bảng replicated (`plan`, `office`). Hai lựa chọn còn lại không được dùng:

- **Vertical fragmentation** (và hybrid): không query nào chỉ cần một số cột của một bảng ở một
  nơi khác với các cột còn lại, nên cắt theo cột sẽ thêm một phép join để ghép lại từng dòng mà
  không được gì. Cột `jsonb` và các bảng `claim_*` giữ cùng một thông tin ở hai dạng trên cùng một
  station; đó không phải là vertical fragmentation.
- **Giữ ở một station:** không có bảng nào chỉ được dùng bởi một nơi. Mỗi bảng hoặc được mọi
  station cần đến (nên được copy), hoặc thuộc về các vùng (nên được split). Cụ thể, không có gì chỉ
  được lưu trên `central`: với vai trò station, nó chỉ giữ fragment của vùng mình; với vai trò
  coordinator, các foreign table và view `all_<table>` của nó không chứa dòng nào. Reference
  database có giữ toàn bộ dữ liệu chưa split, nhưng đó là công cụ để verify, nằm ngoài thiết kế
  phân tán.

Một claim được lưu cùng với policy của nó, không phải tại văn phòng nơi nó được nộp.
`claim.office_id` ghi lại văn phòng nộp hồ sơ. Do đó một claim cross-region là một dòng có
`office.region` khác với station đang lưu nó. Đó chính là dòng buộc Q3 phải đi qua mạng.

Vì sao ba quy tắc đúng đắn được thỏa:

- **Complete.** Mỗi holder có đúng một trong ba vùng, và mỗi dòng phụ thuộc có đúng một chuỗi bảng
  cha kết thúc ở một holder. Loader sẽ fail khi gặp vùng không xác định hoặc thiếu dòng cha.
- **Disjoint.** Ba predicate trên `home_region` loại trừ lẫn nhau, và các fragment derived thừa
  hưởng tính chất đó qua một FK đơn trị.
- **Reconstructible.** `all_<table>` là `UNION ALL` của ba fragment. `make check` so sánh nó với
  reference dưới dạng multiset các dòng đầy đủ, không phải chỉ so số dòng.

### 1.2 Khóa

- Các ID do generator sinh ra được giữ nguyên.
- Các giá trị `holder_id`, `policy_id` và `claim_id` mới lấy từ một sequence cho mỗi bảng trên mỗi
  station, với `INCREMENT 3`. Giá trị bắt đầu là giá trị đầu tiên lớn hơn giá trị lớn nhất đã sinh
  mà thỏa `id mod 3 = offset`, trong đó offset là 0 cho north, 1 cho central và 2 cho south.
- Sequence không phải là bảng hay cột, nên quy tắc về schema được tôn trọng. Ứng dụng entry gọi
  `nextval` một cách tường minh.
- Các bảng chi tiết thừa hưởng `claim_id` vốn đã duy nhất toàn cục.

### 1.3 Foreign key

| FK | Cha và con trên cùng một station? | Cách xử lý |
|---|---|---|
| `policy.holder_id → policyholder` | Có, do derivation | FK thật trên mỗi station |
| `policy.plan_code → plan` | Có, `plan` được replicate | FK thật trên mỗi station |
| `claim.policy_id → policy` | Có, do derivation | FK thật trên mỗi station |
| `claim.office_id → office` | Có, `office` được replicate | FK thật trên mỗi station |
| Năm FK của các bảng chi tiết | Có | FK thật trên mỗi station |

Không có FK nào vượt qua ranh giới station. Điều kiện toàn vẹn cross-station duy nhất là các bản
replica của catalog phải giống hệt nhau, và `make check` verify điều đó bằng query.

### 1.4 Constraint cho JSONB

Một `CHECK` trên `claim`, được chọn theo `claim_type`, bọc trong `COALESCE(..., false)` để một key
bị thiếu sẽ fail thay vì pass dưới dạng SQL NULL:

- `motor`: `plate`, `damage_level`, `garage` là string, `damage_level` là một trong
  light/medium/heavy, `parts` là một array mà mọi phần tử đều là string.
- `health`: `hospital` là string, `days_inpatient` là number, `items` là một array các object, mỗi
  object có `code` kiểu string và `cost` kiểu số.
- `property`: `damaged_area_m2` và `photos_count` là number, `cause` là string.

Các phần tử của array được validate bằng `jsonb_path_exists`, là hàm immutable và được phép dùng
trong `CHECK`. Sự khớp nhau giữa `detail` và các dòng quan hệ không thể là một `CHECK` vì nó trải
trên nhiều bảng. Ứng dụng entry write cả hai từ một input đã validate trong một transaction, và
`make check` verify sự khớp nhau đó.

### 1.5 Quy ước cho query

Đề bài không định nghĩa "năm 2025" đối với một policy hay một claim. Nhóm cố định nó một lần, dùng
cùng một định nghĩa cho phiên bản reference và phiên bản phân tán, và ghi rõ trong báo cáo đó là
quy ước của nhóm.

| Query | Định nghĩa | Chạy trên |
|---|---|---|
| Q1 | Tổng `premium` theo plan cho các holder `north`, các policy có `start_date` trong [2025-01-01, 2026-01-01) | Trực tiếp trên `north`. Có một phiên bản trên coordinator chỉ để so sánh. |
| Q2 | Theo vùng của holder: tổng `amount` đã approved có `claim_date` trong 2025, chia cho tổng `premium` có `start_date` trong 2025. Hai tổng được tính riêng rồi mới join. NULL khi mẫu số bằng không. | `central` thông qua các view `all_*` |
| Q3 | Các claim có `office_id` miền Nam cho trước và `claim_date` trong một tháng cho trước, kèm `home_region` của holder | `central` |
| Q4 | Các claim health có `detail->>'days_inpatient' >= 5` và tổng `items[].cost` > 20.000.000, lấy từ JSONB | `central` |
| Q5 | Cùng kết quả, lấy từ `claim_health` và `claim_health_item` | `central` |

Tham số của Q3 được chọn theo một quy tắc cố định từ dữ liệu lab: văn phòng miền Nam và tháng có
nhiều claim cross-region nhất, nếu bằng nhau thì lấy office ID nhỏ nhất rồi đến tháng sớm nhất.
Các giá trị được chọn sẽ được in ra và ghi lại trong `results/`. Có thể override chúng cho buổi demo.

Mỗi query là một template SQL. Cùng một file được render với tên bảng thường cho reference và cho
Q1 local, và với `all_<table>` cho coordinator. Cách này loại bỏ rủi ro hai phiên bản viết tay bị
lệch nhau dần.

---

## 2. Deploy cho k ≥ 2 machine

### 2.1 File config

`deploy.toml` là nguồn duy nhất cho host, placement và port. Đây là file mà đề bài yêu cầu, và
cũng là tham số của `build.sh`.

```toml
[project]
size = "lab"            # mini | lab
delay_ms = 30
fdw_fetch_size = 1000

[machines.A]
host          = "192.168.10.234"   # địa chỉ mà control device VÀ các machine khác đều kết nối được
ssh           = "local"            # machine mà build.sh chạy trên đó
dir           = "~/regional-insurance-db"

[machines.B]
host          = "192.168.10.235"
ssh           = "asus@192.168.10.235"   # user@address thật (hoặc chỉ address), không bao giờ là ssh alias
identity_file = "~/.ssh/ttu-server"     # tùy chọn: private key trên device chạy build.sh
ssh_port      = 22                      # tùy chọn
dir           = "~/regional-insurance-db"

# [placement]  override tùy chọn: central / north / south / reference = "<machine>"
# [ports]      override tùy chọn: central north south reference entry dash
```

Quyền truy cập SSH được mô tả đầy đủ trong config, nên một bản clone mới trên bất kỳ device nào
cũng chạy được mà không cần alias trong `~/.ssh/config`. Mọi lời gọi SSH (preflight, sync bằng
tar, các make target được forward) đều đi qua một helper, helper này thêm `-o BatchMode=yes`, một
connect timeout và keepalive, cộng với `-i <identity_file> -o IdentitiesOnly=yes` và
`-p <ssh_port>` khi chúng được đặt. `identity_file` chỉ được expand và check trên device thực sự
mở kết nối SSH. Vì vậy một machine ở xa nhận config đã sync không cần có key đó. Nó chỉ fail với
một thông báo rõ ràng nếu chính nó phải forward một lệnh qua SSH. Một giá trị `ssh` không có
`user@` mà cũng không phải là địa chỉ sẽ sinh ra cảnh báo, vì nhiều khả năng đó là một alias.

Số bảng `[machines.*]` chính là k. Placement được suy ra từ k, theo thứ tự trong file:

| k | Machine 1 | Machine 2 | Machine 3 | Machine 4 |
|---|---|---|---|---|
| 2 | central, north, reference, entry UI, dashboard | south | | |
| 3 | central, reference, entry UI, dashboard | north | south | |
| ≥ 4 | central, entry UI, dashboard | north | south | reference |

Các quy tắc mà resolver enforce:

- k ≥ 2, và ba station trải trên ít nhất hai machine.
- `host` không bao giờ là loopback, và không có hai machine nào dùng chung một host.
- Entry UI và dashboard luôn chạy trên machine của central, đúng như đề bài yêu cầu.
- Machine thứ năm trở đi không host gì cả, vì chỉ tồn tại ba station và một reference. Resolver in
  ra một cảnh báo thay vì bịa ra một vai trò cho nó.

Với k = 2, Q1 vẫn chạy khi machine B bị stop, vì `north` nằm trên A. Với k = 3, `north` nằm trên
machine riêng, nên "stop một station trên machine B" trong D8 phải nhắm vào `south` nếu muốn Q1
tiếp tục chạy. Runbook nêu rõ cần stop station nào ứng với mỗi k.

### 2.2 `build.sh`

```
./build.sh <config.toml> [--size mini|lab] [--skip-sync] [--reset]
```

Chạy trên bất kỳ device nào kết nối được đến mọi `host` bằng SSH. Device đó có thể chính là
machine A hoặc một laptop riêng. Các bước:

1. Resolve và in ra placement. Fail khi có lỗi config trước khi chạm đến bất kỳ machine nào.
2. Preflight từng machine: SSH kết nối được, có `docker compose`, các port trong config còn trống
   hoặc đang thuộc về project này.
3. Sync bản checkout đến từng machine ở xa bằng `tar` qua SSH, ghi config ở đó thành
   `deploy.toml`, và ghi tên của chính machine đó vào `.deploy/self`.
4. Trên mỗi machine chạy `make up MACHINE=<name>`. Chờ một lệnh `SELECT 1` thật trên mọi station.
5. Trên machine của central chạy `make data load link check`.
6. Start entry UI và dashboard, sau đó in ra các URL của chúng và bản đồ station.

`make all` gọi `./build.sh $(DEPLOY)`, nên yêu cầu "từ một machine sạch, không có bước thủ công"
của đề bài đi qua đúng cùng một code path với build script. Quyền truy cập bằng SSH key đến các
machine khác là điều kiện tiên quyết duy nhất, và preflight báo rõ nếu thiếu.

### 2.3 Bố cục runtime

- Mọi thứ chạy trong Docker Compose. Các host chỉ cần Docker, `make`, `bash`, `ssh` và một bản
  Python 3 bất kỳ cho config resolver. Generator yêu cầu Python ≥ 3.11 mà server của lab có bản
  3.10, nên generator và toàn bộ Python của project chạy trong một tools container `python:3.12`.
- Một file compose phục vụ mọi machine. Với mỗi machine, resolver ghi `.deploy/<machine>.env` chứa
  các port và tên project `ridb-<machine>`, và chỉ những service được đặt trên machine đó mới được
  start.
- Image của station: `postgres:18` cộng với `iproute2` cho delay. Database `insurance` trên mọi
  station. Reference là một instance PostgreSQL thứ tư, tách biệt.
- **Mọi kết nối database đều dùng địa chỉ LAN của machine và port đã publish**, kể cả từ central
  đến một station trên cùng machine. Nhờ đó placement có thể thay đổi mà không phải đổi code kết
  nối nào, và không có container alias hay đường loopback nào che giấu được một sự cố LAN.
- Password nằm trong `.env`, file này không được commit. `.env.example` thì có.

### 2.4 Các object của coordinator (`make link`)

Trên `central`, với mỗi station trong hai station còn lại:

- Một server `postgres_fdw` với `connect_timeout`, `tcp_user_timeout` và `fetch_size`, cộng với
  một user mapping.
- Một schema đặt tên theo station, được nạp bằng `IMPORT FOREIGN SCHEMA` giới hạn trong tám bảng
  được fragment.
- Một `CHECK (home_region = '<station>')` khai báo trên foreign table `policyholder`, để planner
  có thể prune các fragment không thể khớp với một bộ lọc theo vùng.

Sau đó là tám view, `all_<table>`, mỗi view là `UNION ALL` của bảng local và hai foreign table.
`plan` và `office` được đọc từ bản sao local của central và không bao giờ được union. `make link`
là idempotent: nó drop các foreign server với `CASCADE` rồi build lại.

### 2.5 Delay 30 ms

`make delay-on` thêm một qdisc `tc netem` bên trong **container của central**, với một filter chỉ
khớp địa chỉ của các machine khác với machine của central. Hệ quả:

- Chỉ traffic từ coordinator đến station ở xa bị delay. Mạng của laptop, SSH và dashboard không bị
  ảnh hưởng.
- Một station trên machine của central không bị delay, tạo ra sự tương phản cùng machine so với
  khác machine mà N3 yêu cầu.
- Q1 chạy trực tiếp trên `north` và không bao giờ đi qua đường link bị delay.
- Delay là một chiều, trên các packet rời khỏi central, nên mỗi round trip request/response tăng
  thêm khoảng 30 ms. Bench ghi lại một FDW probe đơn giản cho mỗi server ở xa ở cả hai chế độ để
  làm bằng chứng.

`make delay-off` xóa qdisc. `make down` cũng xóa nó.

---

## 3. Data pipeline

| Target | Nó làm gì |
|---|---|
| `make data` | Chạy `generate.py` của giảng viên, không sửa đổi (seed 846051), trong tools container, output ra `data/<size>/`. SHA-256 của file được check so với bản vendored. |
| `make load` | Load reference từ các CSV gốc bằng `COPY ... WITH (FORMAT csv, HEADER true)`. Split các CSV theo chuỗi bảng cha vào `data/<size>/fragments/<station>/`, rồi load từng station: schema, constraint của station, catalog, fragment, sequence, `ANALYZE`. |

`schema_central.sql` chứa đúng mười bảng của Hình 5.1 cùng các PK và FK của chúng. Các station áp
dụng cùng file đó, rồi đến `station_constraints.sql` với vùng đã được thay vào.

`make load` build lại từ trạng thái rỗng mỗi lần: nó drop và tạo lại mười bảng (`CASCADE`) trên
từng đích, nên lần chạy thứ hai không thể append thêm dòng trùng. Nó in số dòng của các fragment
bên cạnh `summary.json` và fail khi có bất kỳ sai lệch nào. Mỗi database được đánh dấu (stamp) bằng
size và id của lần load. `build.sh` (và do đó `make all`) bỏ qua `make data` và `make load` khi cả
bốn database đã mang cùng một lần load đầy đủ với size được yêu cầu, nên chạy lại vẫn giữ các dòng
đã thêm sau đó; `--reset` xoá volume rồi load lại.

---

## 4. Verification (`make check`)

Thoát với mã khác không nếu có bất kỳ check nào fail hoặc có station nào không kết nối được.

| Nhóm | Check |
|---|---|
| Completeness và reconstruction | Với mỗi bảng trong 8 bảng được fragment, `all_<table>` bằng bảng reference dưới dạng multiset các dòng đầy đủ |
| Disjointness | Không có giá trị PK nào xuất hiện ở nhiều hơn một fragment |
| Placement | Mỗi holder nằm trên station của vùng mình. Mỗi dòng policy, claim và chi tiết đều có dòng cha trên cùng station |
| PK và FK toàn cục | PK duy nhất trên toàn hệ thống. Mọi FK đều resolve được khi check qua `all_*` và các catalog |
| Replica của catalog | `plan` và `office` trên mỗi station bằng reference |
| Tính nhất quán JSONB | Tồn tại đúng một dòng subtype khớp với `claim_type`. Các field vô hướng khớp nhau. `parts[]` bằng `claim_motor_part`. `items[]` bằng `claim_health_item` |
| Số dòng baseline | Các dòng có ID từ generator khớp với `summary.json`, bao gồm số dòng theo vùng và cross-region |
| Query | Q1 trên north = Q1 trên reference. Plan của Q1 trên north không có `Foreign Scan`. Q2–Q5 trên central = reference. ID của Q4 = ID của Q5 |

Để D2 vẫn pass sau các lệnh insert của D7, ứng dụng entry replay mỗi write đã commit vào reference
database. Khi đó phép so sánh vẫn chính xác tuyệt đối. Check về số dòng theo summary chỉ giới hạn
ở các ID từ generator, nên nó vẫn có ý nghĩa sau khi insert.

---

## 5. Các ứng dụng trên machine của central

### 5.1 Entry UI (`make entry`)

- Form: policyholder mới, policy mới cho một holder, claim mới cho một policy. Chọn một loại claim
  sẽ hiển thị các field của loại đó.
- Routing: một holder đi đến station của `home_region` của nó. Một policy hoặc claim đi đến
  station đang giữ dòng cha, tìm bằng cách hỏi trực tiếp từng station. Nếu không tìm thấy dòng cha
  và có một station không kết nối được, lệnh write bị từ chối, vì dòng cha có thể nằm ở đó.
- Một claim, `detail` của nó, dòng subtype và các dòng con của nó được write trong một transaction
  trên station sở hữu.
- Thông báo kết quả nêu tên station, machine và địa chỉ, và đánh dấu claim cross-region.
- Nếu đích không kết nối được, lệnh write fail kèm lỗi. Nó không bao giờ bị chuyển hướng.
- Nếu kết nối bị rớt trong lúc commit, UI báo kết quả không xác định và check key sau khi kết nối
  lại. Nó không retry một cách mù quáng.
- "Thêm N dòng ngẫu nhiên" tạo N claim ngẫu nhiên trên các policy ngẫu nhiên đang có, khoảng 7%
  trong số đó là cross-region. Các dòng nhắm đến một station không kết nối được sẽ được báo là
  fail.

### 5.2 Dashboard (`make dash`)

- Một poller thread cho mỗi station và một cho reference, mỗi thread có kết nối trực tiếp riêng,
  connect timeout 1 s và một statement timeout. Một station chết không thể làm treo các station khác.
- Mỗi station một tile: machine, địa chỉ, xanh hoặc đỏ, và số dòng của cả mười bảng.
- Bảng tổng hợp: theo từng bảng, tổng các fragment so với reference. Nếu một station down thì tổng
  được hiển thị là chưa đầy đủ, không phải là một con số.
- Event log: dòng mới (từ thay đổi số dòng), mất kết nối, kết nối lại.
- Trang refresh mỗi giây.

---

## 6. Đo lường (`make bench`)

Trình tự: tắt delay, đo; bật delay, đo; tắt delay. Mỗi query chạy 5 lần trên một kết nối đang mở,
lần chạy đầu bị bỏ, và median của bốn lần còn lại được báo cáo.

| Output | Nội dung |
|---|---|
| `results/results.csv` | Query, station client, dataset, chế độ delay, năm thời gian đo thô, median, số dòng, tham số |
| `results/explain/` | `EXPLAIN (VERBOSE)` cho Q1 trên north, và Q1–Q5 trên central |
| `results/metrics.json` | N1 số dòng các fragment, N2 các station được chạm đến và remote SQL của mỗi query, N4 tỷ lệ cross-region, N5 các kích thước |

Phương pháp cho N5: trên reference, so sánh dung lượng lưu trữ của `(claim_id, detail)` với năm
bảng chi tiết, báo cáo riêng heap cộng TOAST và index, sau đó là kích thước của một GIN index trên
`detail`. Phép so sánh dùng các bản sao tạm nên schema không bị thay đổi.

Phần giải thích N3 dùng round trip: số dòng được fetch chia cho `fdw_fetch_size`, theo từng
foreign scan, theo từng server bị delay. `fdw_fetch_size` là một giá trị config để nhóm có thể cho
thấy ảnh hưởng của nó.

---

## 7. Make target

| Target | Chạy ở đâu | Hành động |
|---|---|---|
| `make up MACHINE=X` | trên machine X | Start các service được đặt trên X, chờ SQL sẵn sàng |
| `make data`, `load`, `link`, `check`, `bench` | machine của central | Mục 3, 2.4, 4, 6 |
| `make delay-on`, `delay-off` | machine của central | Mục 2.5 |
| `make entry`, `make dash` | machine của central | Start các container UI |
| `make all` | control device | `./build.sh $(DEPLOY)` |
| `make down` | control device | Stop các service của mọi machine. `MACHINE=X` giới hạn trong một machine |
| `make stop STATION=s`, `make start STATION=s` | bất kỳ đâu | Dùng cho D8. Dispatch đến machine của station |

Một target được gọi trên sai machine sẽ tự forward qua SSH đến đúng machine, dựa vào config.
`DEPLOY=<file>` chọn một config khác với `deploy.toml`.

---

## 8. Các phase hiện thực

Mỗi phase kết thúc bằng một gate. Không bắt đầu phase tiếp theo cho đến khi gate pass.

### Phase 0 — Config, build và transport

Build: config resolver, file compose, các image, `build.sh` đến hết bước 4, `make up/down/stop/start`,
một `make link` tối thiểu với một bảng probe.

Gate:
- `build.sh` với một config k = 2 và một config k = 3 start đúng station trên đúng machine.
- Từ central, một query qua FDW trả về một dòng từ một station trên machine khác.
- Stop station đó: cùng query đó trên cùng session đang mở fail trong vòng vài giây. Start nó lại:
  query chạy thành công trở lại mà không cần chạy lại `make link`.

### Phase 1 — Schema, load, check trên `mini`

Build: `schema_central.sql`, constraint của station, `make data`, `make load`, `make link` đầy đủ,
`make check` chưa có nhóm query.

Gate:
- `mini` load từ trạng thái rỗng và pass mọi check. Chạy `make load` lần thứ hai cho ra cùng trạng thái.
- Các negative test đều bị từ chối: holder sai vùng, policy mồ côi, từng kiểu JSONB không hợp lệ,
  một key trùng giữa các station.

### Phase 2 — Query, delay, bench

Build: các template Q1–Q5, nhóm query trong `make check`, `make delay-on/off`, `make bench`.

Gate:
- Q1–Q5 khớp với reference trên `mini` và trên `lab`. Q1 trên north không có `Foreign Scan`.
- Khi bật delay, FDW probe đến một machine ở xa chậm đi khoảng một round trip và Q1 trên north
  không thay đổi.
- Khi một station ở xa bị stop, Q1 trên north vẫn chạy và Q2 báo lỗi. Sau khi restart, Q2 chạy được.

### Phase 3 — Entry UI và dashboard

Build: mục 5.

Gate:
- D7: một holder và policy trên một station ở xa, một claim cross-region, rồi 100 dòng ngẫu nhiên.
  Đúng tile thay đổi trong vòng 2 s, Q3 trả về claim cross-region, `make check` pass.
- D8: tile chuyển đỏ, một lệnh write đến station đã stop báo lỗi và không write gì sang nơi khác,
  sau đó mọi thứ phục hồi.
- Một lỗi cố ý ở dòng chi tiết không để lại claim header nào.

### Phase 4 — Sẵn sàng bảo vệ

- `make all` từ các volume sạch trên các machine thật, với giá trị k mà nhóm sẽ trình bày.
- Runbook với chính xác các lệnh D1–D8, output kỳ vọng, và các bước phục hồi, bao gồm cả việc đổi
  địa chỉ của một machine khi dùng hotspot dự phòng.
- Hai buổi diễn tập có bấm giờ theo khung 12 phút.
- README với các bước build lại và phần công khai việc dùng AI hỗ trợ. Tag `final`.
- Báo cáo (10 trang, A4) và slide, viết từ `results/` đã đo được.

---

## 9. Bản ghi các quyết định

Các lựa chọn dưới đây vượt ra ngoài những gì đề bài quy định. Mỗi lựa chọn đều có khả năng là một
câu hỏi vấn đáp.

| Quyết định | Phương án thay thế đã cân nhắc | Vì sao chọn phương án này |
|---|---|---|
| Một claim được lưu cùng với policy của nó; `office_id` chỉ ghi lại nơi nó được nộp | Lưu claim tại văn phòng nộp hồ sơ | Mọi FK đều nằm trên một station, và claim, `jsonb` cùng các dòng chi tiết được write trong một transaction local. Cái giá phải trả là một báo cáo theo văn phòng (Q3) phải đọc mọi station, điều mà đề bài vốn đã kỳ vọng. Lưu theo văn phòng nộp sẽ khiến 5–10% claim trỏ đến một policy trên station khác. |
| `plan` và `office` được copy đến mọi station | Chỉ giữ chúng trên coordinator | Chúng nhỏ và tĩnh, và các bản sao làm cho hai FK đến catalog trở thành local. Các query toàn cục đọc một bản sao và không bao giờ union các bản sao. |
| Placement được suy ra từ k machine liệt kê trong `deploy.toml` | Một bố cục hai machine cố định | Cùng một bản build chạy được cho k = 2 và k = 3 mà không phải đổi code. |
| SSH target, file key và port là các giá trị config | Dựa vào các SSH alias của người vận hành | Một bản clone mới trên bất kỳ device nào cũng chạy được ngay khi config đã được viết. |
| `make all` chính là `build.sh <config>` | Orchestration riêng cho make target | Một code path duy nhất, nên cái được diễn tập chính là cái được demo. |
| Mọi kết nối database dùng địa chỉ LAN và port đã publish, kể cả trên cùng machine | Tên container hoặc loopback cho các station cùng machine | Placement có thể thay đổi mà không phải đổi code kết nối, và một sự cố LAN không thể bị che giấu. |
| Delay là `tc netem` bên trong container của coordinator, filter theo địa chỉ machine ở xa | Delay trên interface của host, hoặc một proxy | Không cần quyền đặc biệt trên host, không thể ảnh hưởng đến SSH hay dashboard, và để các station cùng machine không bị delay, chính là sự tương phản mà N3 yêu cầu. |
| Entry UI replay mỗi write đã commit vào reference | Build lại reference sau buổi demo | Phép so sánh chính xác theo dòng đầy đủ trong `make check` vẫn hợp lệ sau D7 mà không cần bước thủ công nào. |
| Toàn bộ Python của project chạy trong container | Python trên host | Generator cần Python ≥ 3.11; các host chỉ cần Docker, make, bash, ssh và một bản Python 3 bất kỳ. |
| Các foreign table `policyholder` mang một `CHECK` theo vùng được khai báo | Không có constraint trên foreign table | Planner có thể bỏ qua các fragment không thể khớp với một bộ lọc theo vùng, giúp N2 dễ trình bày hơn. |
| "Năm 2025" nghĩa là `start_date` của policy và `claim_date` của claim nằm trong 2025 | Policy có hiệu lực tại bất kỳ thời điểm nào trong 2025 | Đề bài không định nghĩa. Một quy tắc đơn giản, áp dụng giống hệt nhau cho reference và các query phân tán, và được ghi rõ là quy ước của nhóm. |

---

## 10. Các vấn đề còn mở

- **Ba machine.** k = 3 mới chỉ được test ở mức config. Một lần chạy thật cần có host thứ ba.
- **Quy ước về năm cho Q1/Q2.** Mục 1.5 là lựa chọn của nhóm. Xác nhận với giảng viên nếu có thể.
- **Một control device mới.** Kết nối SSH đầu tiên đến mỗi machine phải được thực hiện một lần
  bằng tay để chấp nhận host key của nó. Preflight báo trường hợp này.
- **Laptop macOS hoặc Windows.** Kế hoạch giả định các host Linux có Docker. Docker Desktop hẳn sẽ
  chạy được cho các station, nhưng delay bằng netem bên trong VM của nó cần được test trước khi
  dựa vào.
- **bash 3.2** (mặc định trên macOS) là phiên bản mà các script trên host nhắm tới, nhưng chưa được
  chạy thử.
- **Firewall và Wi-Fi client isolation** trên mạng của buổi bảo vệ, và phương án dự phòng bằng hotspot.
