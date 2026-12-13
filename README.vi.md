# Regional Insurance Database

Một database PostgreSQL 18 phân tán cho một công ty bảo hiểm có ba văn phòng vùng.
CS5104 Advanced Database Systems, đồ án nhóm cuối kỳ, Đề 5 (Bảo hiểm ba văn phòng vùng).

English: [README.md](README.md)

Hệ thống lấy schema bảo hiểm tập trung của giảng viên và chia nó ra ba station PostgreSQL,
`north`, `central` và `south`, chạy trên k ≥ 2 machine trong một mạng LAN. Mỗi station chỉ giữ
dữ liệu của vùng mình. `central` đồng thời là coordinator: nó trả lời các query toàn cục thông qua
`postgres_fdw`. Một instance PostgreSQL thứ tư, không fragment (gọi là *reference*), giữ cùng dữ
liệu đó ở một chỗ và chỉ dùng để verify kết quả. Một file config, `deploy.toml`, mô tả các
machine; một script, `build.sh`, build toàn bộ hệ thống từ file đó. Một entry UI và một dashboard
trực tiếp chạy cạnh coordinator. Thiết kế và lập luận nằm trong
[docs/DESIGN_AND_PLAN.vi.md](docs/DESIGN_AND_PLAN.vi.md)
([English](docs/DESIGN_AND_PLAN.md)).

## Trạng thái

| Phase (mục 8 của plan) | Phạm vi | Trạng thái |
|---|---|---|
| 0 | Config resolver, Docker image, `build.sh` (phần khởi động), `make up/down/stop/start`, SSH transport, FDW probe | **Xong.** Đã verify trên hai machine thật (k = 2) bởi một lần QC độc lập |
| 1 | Schema, `make data`, `make load`, `make link`, `make check` | Xong, đã verify với k = 2. Các mục bên dưới vẫn ghi "planned" cho đến lần cập nhật README cuối |
| 2 | Query Q1–Q5, `make delay-on/off`, `make bench` | Xong, đã verify với k = 2. Các mục bên dưới vẫn ghi "planned" cho đến lần cập nhật README cuối |
| 3 | Entry UI (`make entry`), dashboard (`make dash`) | Xong, đã verify với k = 2. Các mục bên dưới vẫn ghi "planned" cho đến lần cập nhật README cuối |
| 4 | Rebuild từ machine sạch, runbook, báo cáo, tag `final` | Planned |

Trong README này, **available** nghĩa là lệnh đã có trong code đã commit và đã được chạy trên bộ
test hai machine. **Planned** nghĩa là thiết kế đã được chốt trong plan nhưng code chưa được
commit. Chưa có lần chạy thật nào trên ba machine (k = 3); mới chỉ test phần resolve config.

| Available ngay bây giờ | Planned |
|---|---|
| `./build.sh` bước 1–4: resolve config, preflight, sync, start các station, kiểm tra transport | `build.sh` bước 5–6: data, load, link, check, entry UI, dashboard |
| `make all up down reset stop start ps ping probe describe sync help` | `make data load link check bench delay-on delay-off entry dash` |
| Các lệnh helper của `scripts/ridb.sh`, `scripts/outage_test.sh` | Một lệnh để chạy một query và in kết quả (tên chưa chốt) |
| Test validate config: `bash tests/config/run.sh` | Output `results/` của `make bench` |

---

## Mục lục

1. [Kiến trúc tổng quan](#1-kiến-trúc-tổng-quan)
2. [Yêu cầu trước khi cài](#2-yêu-cầu-trước-khi-cài)
3. [Bắt đầu nhanh](#3-bắt-đầu-nhanh)
4. [Tham chiếu config (`deploy.toml`)](#4-tham-chiếu-config-deploytoml)
5. [Tham chiếu lệnh](#5-tham-chiếu-lệnh)
6. [Dữ liệu](#6-dữ-liệu)
7. [Query Q1–Q5](#7-query-q1q5)
8. [Verify, đo, entry UI và dashboard](#8-verify-đo-entry-ui-và-dashboard)
9. [Bản đồ demo D1–D8](#9-bản-đồ-demo-d1d8)
10. [Cấu trúc repository](#10-cấu-trúc-repository)
11. [Xử lý sự cố](#11-xử-lý-sự-cố)
12. [Giới hạn và các mục chưa verify](#12-giới-hạn-và-các-mục-chưa-verify)
13. [Sử dụng AI](#13-sử-dụng-ai)
14. [Thành viên và phân công](#14-thành-viên-và-phân-công)

---

## 1. Kiến trúc tổng quan

| Thành phần | Là gì | Chạy ở đâu |
|---|---|---|
| `north`, `central`, `south` | Mỗi vùng một instance PostgreSQL 18, database `insurance` | Theo placement trong `deploy.toml` (xem 4.3) |
| Coordinator | Station `central`. Có link `postgres_fdw` tới hai station còn lại và một view `all_<table>` cho mỗi bảng được fragment (planned, phase 1) | Cùng chỗ với `central` |
| Reference | Instance PostgreSQL thứ tư, chứa toàn bộ dữ liệu, không fragment. Được `make check`, `make bench` và bảng tổng hợp của dashboard dùng, đồng thời là đích replay của entry UI: mọi lần ghi đã commit được copy vào đây (tất cả đều planned) | Machine 1 khi k ≤ 3, machine 4 khi k ≥ 4 |
| Entry UI | Form web, ghi dòng mới thẳng vào đúng station (planned, phase 3) | Luôn trên machine của central |
| Dashboard | Trang web có một tile cho mỗi station, đọc trực tiếp từ từng station (planned, phase 3) | Luôn trên machine của central |
| Tools container | Image `python:3.12` chạy toàn bộ Python của project (generator, loader, check, UI) | Được build và dùng trên machine của central |

Mọi kết nối database đều đi tới **địa chỉ LAN và port đã publish** của machine, kể cả giữa hai
service trên cùng một machine. Nhờ vậy placement có thể đổi mà không phải sửa code, và một lỗi
mạng LAN không thể bị che đi bởi alias của container.

### k = 2 (bộ đã test)

```mermaid
flowchart LR
  subgraph MA["Machine A · 192.168.1.10"]
    C[("central :5433<br/>coordinator")]
    N[("north :5434")]
    R[("reference :5436")]
    E["entry UI :8001"]
    D["dashboard :8002"]
  end
  subgraph MB["Machine B · 192.168.1.11"]
    S[("south :5435")]
  end
  C -- "postgres_fdw, cùng machine, không bao giờ bị delay" --> N
  C -- "postgres_fdw qua LAN, 30 ms khi bật delay" --> S
  E -- "ghi trực tiếp" --> C
  E --> N
  E --> S
  D -. "đọc trực tiếp" .-> C
  D -.-> N
  D -.-> S
  D -.-> R
  E -. "replay" .-> R
```

### k = 3 (đã test resolve config, chưa chạy thật)

```mermaid
flowchart LR
  subgraph MA["Machine A · 192.168.1.10"]
    C[("central :5433<br/>coordinator")]
    R[("reference :5436")]
    E["entry UI :8001"]
    D["dashboard :8002"]
  end
  subgraph MB["Machine B · 192.168.1.11"]
    N[("north :5434")]
  end
  subgraph MC["Machine C · 192.168.1.12"]
    S[("south :5435")]
  end
  C -- "postgres_fdw qua LAN" --> N
  C -- "postgres_fdw qua LAN" --> S
  E --> C
  E --> N
  E --> S
  D -.-> C
  D -.-> N
  D -.-> S
  D -.-> R
  E -. "replay" .-> R
```

Với k = 3, `north` có machine riêng, nên Q1 không còn chạy trên machine của central. Ở demo D8
(stop một station trên machine khác, Q1 phải vẫn chạy được) hãy stop `south` ở cả hai layout.

### Fragmentation

| Bảng | Cách chia | Nằm ở đâu | Được đảm bảo bởi |
|---|---|---|---|
| `policyholder` | Primary horizontal, `home_region = '<station>'` | Station của vùng người được bảo hiểm | `CHECK (home_region IS NOT NULL AND home_region = '<station>')` trên mỗi station |
| `policy` | Derived horizontal, theo `policyholder` qua `holder_id` | Cùng chỗ với holder | Foreign key cục bộ, `CHECK (holder_id IS NOT NULL)` |
| `claim` | Derived horizontal, theo `policy` qua `policy_id` | Cùng chỗ với policy, không phải ở văn phòng nộp hồ sơ | Foreign key cục bộ, `CHECK (policy_id IS NOT NULL)`, một JSONB `CHECK` trên `detail` theo `claim_type` |
| `claim_motor`, `claim_health`, `claim_property` | Derived horizontal, theo `claim` | Cùng chỗ với claim | Foreign key cục bộ có sẵn trong schema |
| `claim_motor_part`, `claim_health_item` | Derived horizontal, theo bảng subtype của nó | Cùng chỗ với dòng cha | Foreign key cục bộ có sẵn trong schema |
| `plan`, `office` | Replicate | Bản sao đầy đủ trên mọi station | Load từ cùng một file CSV; `make check` so mọi bản sao với reference |

Hệ quả:

- Không có foreign key nào đi qua station khác. Mọi foreign key đều là FK thật trên từng station.
- Một claim nộp ở văn phòng vùng khác (khoảng 7% số claim trong dữ liệu sinh ra) được lưu cùng
  policy của nó. `claim.office_id` ghi lại văn phòng nhận hồ sơ. Chính những dòng này buộc Q3 phải
  đọc mọi station.
- Key mới: mỗi bảng trên mỗi station có một sequence, `INCREMENT 3`, offset 0 cho north, 1 cho
  central, 2 cho south, bắt đầu trên giá trị lớn nhất của dữ liệu sinh ra. Hai station không thể
  cấp trùng `holder_id`, `policy_id` hay `claim_id`.
- `claim.detail` (`jsonb`) và các dòng detail dạng quan hệ chứa cùng một thông tin. Một `CHECK`
  validate cấu trúc JSON. Sự khớp nhau giữa hai dạng trải qua nhiều bảng, nên `make check` sẽ
  verify nó, và entry UI ghi cả hai trong một transaction.

Toàn bộ phần này là việc của phase 1 và được mô tả theo plan. Lý do và các phương án khác:
[docs/DESIGN_AND_PLAN.vi.md](docs/DESIGN_AND_PLAN.vi.md), mục 1 và 9.

---

## 2. Yêu cầu trước khi cài

### Trên mỗi machine chạy station

| Cần | Vì sao | Preflight có check không |
|---|---|---|
| Linux có Docker Engine, user chạy được `docker` mà không cần `sudo` | Mọi service chạy trong container | Chỉ check lệnh `docker` |
| Docker Compose v2 plugin (`docker compose`, không phải `docker-compose`) | Một file compose dùng cho mọi machine | Có |
| `make`, `bash`, `tar` | Make target, script, sync | `make` và `tar` có |
| `python3` ≥ 3.8 (chỉ thư viện chuẩn) | Config resolver `ridb/config.py` | Có |
| Các port trong config còn trống, hoặc đang được container của chính project này publish | Station publish port ra LAN | Có |
| Có internet ở lần build đầu | Pull `postgres:18`, `python:3.12-slim`, gói Debian `iproute2`, và `psycopg`, `flask` từ PyPI | Không |

Phiên bản đã test: Python 3.10, Docker 29, Compose v5 (machine A); Python 3.8.10, Docker 28,
Compose v2.35 (machine B). Docker và Compose cũ hơn chưa được test.

### Trên control device (nơi chạy `build.sh`)

Control device có thể chính là machine 1 (đã test) hoặc một máy khác trong LAN (code đã có, chưa
chạy).

| Cần | Vì sao |
|---|---|
| `bash`, `python3` ≥ 3.8, `make`, `tar` | Chạy `build.sh` và resolver, tạo archive để sync |
| OpenSSH client và đăng nhập bằng key tới mọi machine khác | Preflight, sync, forward lệnh. Mọi lệnh gọi đều dùng `BatchMode=yes`, nên không bao giờ hỏi password; thiếu key thì fail kèm thông báo |
| Một bản clone của repository này | `build.sh` copy nó sang các machine khác |

**Bước SSH làm một lần.** Một device chưa từng kết nối tới một machine thì chưa có host key của
machine đó, và SSH ở batch mode sẽ fail. Hãy đăng nhập bằng tay một lần để chấp nhận key, ví dụ
`ssh -i ~/.ssh/id_ed25519 user@192.168.1.11 true`. Preflight nhận ra lỗi "Host key verification
failed" và nhắc bạn làm bước này. Nếu chưa có đăng nhập bằng key, hãy copy public key trước
(`ssh-copy-id -i ~/.ssh/id_ed25519.pub user@192.168.1.11`).

### Mạng

| Từ | Tới | Port (mặc định) | Dùng cho |
|---|---|---|---|
| Control device | Từng machine khác | `ssh_port` (22) | Preflight, sync, forward các `make` target |
| Machine của central (host và các container trên đó) | Mọi station và reference | 5433–5436, theo `[ports]` | `postgres_fdw`, ping, probe; sau này là load, check, entry UI, dashboard |
| Mỗi machine | Địa chỉ LAN của chính nó | Port các station của nó | Kiểm tra sẵn sàng (`SELECT 1` từ host network) |
| Trình duyệt trong LAN | Machine của central | 8001, 8002 | Entry UI và dashboard (planned) |

Trong bộ test, machine A chạy `ufw` với INPUT policy là DROP, và các port station đã publish vẫn
truy cập được từ machine B. Mạng Wi-Fi có client isolation chặn traffic giữa các máy và sẽ không
chạy được.

---

## 3. Bắt đầu nhanh

```sh
# 1. Trên control device (ở đây: machine A)
git clone <repository-url> regional-insurance-db
cd regional-insurance-db

# 2. Mô tả các machine. Bắt đầu từ một file ví dụ rồi sửa host, ssh, identity_file.
cp config/deploy.k2.example.toml deploy.toml     # hoặc config/deploy.k3.example.toml
$EDITOR deploy.toml
make describe                                    # resolve và in placement; không có tác dụng phụ

# 3. Password database (tuỳ chọn: build.sh copy .env.example thành .env nếu chưa có .env)
cp .env.example .env
$EDITOR .env                                     # đặt PGPASSWORD trước lần build đầu tiên

# 4. Build
./build.sh deploy.toml                           # tương đương: make all
```

`deploy.toml` trong repository là config test của nhóm. Hãy thay bằng config của bạn.

`build.sh` in ra sáu bước. Output rút gọn của một lần chạy k = 2 ở phase 0 (địa chỉ đã thay bằng
placeholder; lần chạy thật mất 12–14 s khi image đã được build sẵn):

```
=== [0s] 1/6 resolve /home/user/regional-insurance-db/deploy.toml
k = 2 machines, dataset = lab
  machine A    192.168.1.10     north:5434  central:5433  reference:5436  entry:8001  dash:8002
  machine B    192.168.1.11     south:5435
ssh access:
  machine A    local  (dir ~/regional-insurance-db)
  machine B    user@192.168.1.11 key ~/.ssh/id_ed25519  (dir ~/regional-insurance-db)
dataset size: lab
control device: machine A

=== [1s] 2/6 preflight
preflight A: ok    port 5434 free
...
=== [2s] 3/6 sync
ridb: sync -> machine B (user@192.168.1.11:~/regional-insurance-db)

=== [3s] 4/6 start stations
ridb: north ready: SELECT 1 on 192.168.1.10:5434 (1s)
ridb: central ready: SELECT 1 on 192.168.1.10:5433 (0s)
ridb: reference ready: SELECT 1 on 192.168.1.10:5436 (0s)
ridb: machine B is remote: forwarding 'make up MACHINE=B' over SSH
ridb: south ready: SELECT 1 on 192.168.1.11:5435 (1s)
station    machine address               from-host  from-central   from-tools
central    A       192.168.1.10:5433     OK(1)      self(n/a)      OK(1)
north      A       192.168.1.10:5434     OK(1)      OK(1)          OK(1)
south      B       192.168.1.11:5435     OK(1)      OK(1)          OK(1)
reference  A       192.168.1.10:5436     OK(1)      OK(1)          OK(1)
...
=== [..s] 5/6 data, load, link, check
--- make data: not implemented yet, skipped
...
skipped (not implemented yet): data load link check entry dash
```

Sau đó bạn sẽ thấy:

- `make ps` liệt kê `ridb-a-central-1`, `ridb-a-north-1`, `ridb-a-reference-1` trên A và
  `ridb-b-south-1` trên B, tất cả `Up (healthy)` với image `ridb-station:18`.
- `make ping` in bảng như trên với mọi ô là `OK(1)`. `self(n/a)` ở dòng central là bình thường:
  một container không truy cập được port đã publish của chính nó (xem Xử lý sự cố).
- `make probe` trả về một dòng từ `north` (machine A) và một dòng từ `south` (machine B), đọc trên
  central thông qua `postgres_fdw`.

Khi các phase sau hoàn thành, bước 5 và 6 sẽ chạy thay vì bị bỏ qua, dòng skipped biến mất, và
`build.sh` in ra URL của entry UI và dashboard, `http://<central host>:8001/` và
`http://<central host>:8002/`.

**Chạy lại và dữ liệu.**

| Thao tác | Ảnh hưởng tới dữ liệu | Trạng thái |
|---|---|---|
| Chạy lại `./build.sh deploy.toml` hoặc `make all` | Giữ nguyên volume của các station cùng dữ liệu trong đó | Available (phase 0) |
| Như trên, khi đã có data và load | Giữ dữ liệu: nếu hệ thống đã có một lần load đầy đủ với đúng size được yêu cầu thì `make data` và `make load` được bỏ qua; `make link` và `make check` vẫn chạy và các UI được start | Planned (phase 4) |
| `./build.sh deploy.toml --reset` | Xoá data volume của mọi station rồi start lại từ đầu (và, khi đã có load, load lại) | Available; phần load lại planned |
| Chạy `make load` bằng tay | Luôn load lại cả bốn database từ rỗng | Planned (phase 1) |

---

## 4. Tham chiếu config (`deploy.toml`)

Resolver là `ridb/config.py` (Python ≥ 3.8, chỉ thư viện chuẩn; dùng `tomllib` trên Python ≥ 3.11,
nếu không thì dùng một parser TOML rút gọn có sẵn trong file). Mọi lỗi đều dừng `build.sh` ở bước
1, trước khi đụng tới bất kỳ machine nào, với exit code 2 và một thông báo một dòng
`config error: …`. Section lạ và key lạ đều bị từ chối, nên gõ sai sẽ fail chứ không bị bỏ qua.

### 4.1 `[project]` (tuỳ chọn)

| Key | Kiểu | Mặc định | Ý nghĩa và quy tắc |
|---|---|---|---|
| `name` | string | `"ridb"` | Tiền tố của Docker Compose project, `<name>-<tên machine viết thường>`. Container khi đó có tên như `ridb-a-central-1` và volume như `ridb-a_central-data`. Chữ thường, chữ số, `-`, `_`; bắt đầu bằng chữ cái |
| `size` | string | `"lab"` | Bộ dữ liệu: `"mini"` hoặc `"lab"`. `build.sh --size` ghi đè cho một lần chạy |
| `delay_ms` | integer | `30` | Độ trễ mà `make delay-on` thêm vào (planned). 0–10000 |
| `fdw_fetch_size` | integer | `1000` | `fetch_size` của `postgres_fdw`: số dòng mỗi round trip. Hiện `make probe` dùng, sau này `make link` dùng. 1–1000000 |

### 4.2 `[machines.<name>]` (ít nhất hai)

Số bảng `[machines.*]` chính là k. **Thứ tự của chúng trong file có ý nghĩa**: nó quyết định
placement. Tên machine gồm chữ cái, chữ số, `-`, `_`, và hai tên không được chỉ khác nhau ở chữ
hoa/thường.

| Key | Kiểu | Mặc định | Ý nghĩa và quy tắc |
|---|---|---|---|
| `host` | string | bắt buộc | Địa chỉ LAN mà control device và các machine khác dùng để tới machine này. Không bao giờ là loopback: `127.x`, `::1`, `0.0.0.0`, `localhost` và hostname resolve ra loopback đều bị từ chối. Hai machine không được dùng chung host, kể cả qua hai tên resolve ra cùng một địa chỉ |
| `ssh` | string | `""` | Cách control device đăng nhập. `"local"`: đây là machine chạy `build.sh` (tối đa một machine). `"user@address"`: trường hợp thông thường. Chỉ có địa chỉ: SSH với user name mặc định của ssh. `""`: local nếu `host` là một địa chỉ của device này, nếu không thì SSH tới `host`. Khoảng trắng, ký tự shell, dấu `-` ở đầu và user hoặc host rỗng đều bị từ chối. Một target không phải địa chỉ IP và cũng không phải tên có dấu chấm sẽ cho ra **warning**, vì nhiều khả năng đó là alias trong `~/.ssh/config`, và alias không chạy được trên device khác |
| `identity_file` | string | không có | Private key **trên control device**, cho phép `~`. Thêm `-i <file> -o IdentitiesOnly=yes`. Chỉ check file có tồn tại hay không khi thật sự SSH tới machine này, nên bản config đã sync vẫn load được trên machine không có key đó. Bị bỏ qua, kèm warning, khi `ssh = "local"`. Không có key này thì ssh dùng key mặc định và agent của bạn |
| `ssh_port` | integer | mặc định của ssh (22) | 1–65535. Thêm `-p <port>` |
| `dir` | string | `"~/regional-insurance-db"` | Đường dẫn checkout trên machine đó; `build.sh` tự tạo. Không chứa khoảng trắng hay ký tự shell |

Mọi lệnh SSH đều đi qua một helper duy nhất (`ssh_to` trong `scripts/ridb.sh`) với
`-o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=10 -o ServerAliveCountMax=3`, cộng
thêm key và port ở trên. Không có gì phụ thuộc vào `~/.ssh/config`. Đặt `RIDB_SSH_NO_CONFIG=1` sẽ
thêm `-F /dev/null` để chứng minh điều đó.

**`ssh = "local"` nghĩa là gì.** Nó đánh dấu machine mà bạn chạy `build.sh`: lệnh cho machine
này chạy trực tiếp, không qua SSH. Trên một machine remote đọc bản config đã sync, `"local"` quay
về dùng địa chỉ `host` trần. Vì vậy `make stop STATION=north` gõ trên machine B (north nằm trên A)
sẽ thử SSH tới A bằng key của chính B, và thường fail kèm thông báo rõ ràng. Hãy chạy lệnh cho
station từ control device hoặc trên chính machine của station đó.

### 4.3 Placement

Placement được suy ra từ k, theo thứ tự trong file, trừ khi `[placement]` ghi đè:

| k | Machine 1 | Machine 2 | Machine 3 | Machine 4 |
|---|---|---|---|---|
| 2 | `central`, `north`, `reference`, entry UI, dashboard | `south` | | |
| 3 | `central`, `reference`, entry UI, dashboard | `north` | `south` | |
| ≥ 4 | `central`, entry UI, dashboard | `north` | `south` | `reference` |

Machine thứ năm trở đi không chạy gì; `make describe` cảnh báo `machine E hosts nothing`.

`[placement]` (tuỳ chọn) có các key `central`, `north`, `south`, `reference`, mỗi key nhận một tên
machine. Quy tắc: ba station phải nằm trên ít nhất hai machine; entry UI và dashboard luôn chạy
trên machine của central.

### 4.4 `[ports]` (tuỳ chọn)

Port trên host mà mỗi service publish trên machine của nó. Bên trong container, PostgreSQL lắng
nghe ở 5432.

| Key | Mặc định |
|---|---|
| `central` | 5433 |
| `north` | 5434 |
| `south` | 5435 |
| `reference` | 5436 |
| `entry` | 8001 |
| `dash` | 8002 |

Số nguyên 1024–65535. Hai service trên cùng một machine không được dùng chung port (entry UI và
dashboard được tính là nằm trên machine của central). Cùng một port trên các machine khác nhau thì
không sao. Nếu port đã bị chương trình khác dùng, preflight sẽ báo; hãy đổi port ở đây.

### 4.5 Ví dụ: k = 2

```toml
[project]
size = "lab"            # mini | lab
delay_ms = 30
fdw_fetch_size = 1000

[machines.A]            # central, north, reference, entry UI, dashboard
host = "192.168.1.10"
ssh  = "local"          # build.sh runs here
dir  = "~/regional-insurance-db"

[machines.B]            # south
host          = "192.168.1.11"
ssh           = "user@192.168.1.11"
identity_file = "~/.ssh/id_ed25519"
ssh_port      = 22
dir           = "~/regional-insurance-db"
```

### 4.6 Ví dụ: k = 3

```toml
[project]
size = "lab"

[machines.A]            # central, reference, entry UI, dashboard
host = "192.168.1.10"
ssh  = "local"

[machines.B]            # north
host          = "192.168.1.11"
ssh           = "user@192.168.1.11"
identity_file = "~/.ssh/id_ed25519"

[machines.C]            # south
host          = "192.168.1.12"
ssh           = "user@192.168.1.12"
identity_file = "~/.ssh/id_ed25519"
```

Các section tuỳ chọn, dùng được cho cả hai layout:

```toml
[placement]
reference = "B"         # move the reference to machine B

[ports]
central = 15433         # if 5433 is taken on machine A
```

### 4.7 File và biến khác

| Tên | Ý nghĩa |
|---|---|
| `.env` | `PGPASSWORD=…`, cùng một password cho mọi station. Không commit; `build.sh` tạo nó từ `.env.example` nếu chưa có và sync nó sang các machine khác. PostgreSQL chỉ áp dụng password khi data volume được tạo lần đầu, nên hãy đổi password trước lần build đầu tiên, hoặc rebuild với `--reset` |
| `DEPLOY=<file>` | Config mà mọi make target dùng (mặc định `deploy.toml`) |
| `PGPASSWORD` | Ghi đè `.env` cho `scripts/ridb.sh`, `ridb/config.py` và tools container. Nó cũng là password được ghi vào môi trường Compose, nên container mới sẽ nhận password này. `scripts/outage_test.sh` chỉ đọc `.env` |
| `.deploy/` | Sinh ra theo từng machine: `<machine>.env` cho Compose và `self` (tên machine của checkout này, do sync ghi). Không commit |

---

## 5. Tham chiếu lệnh

Cột "Chạy ở đâu" cho biết công việc thật sự diễn ra ở đâu. Một target gõ trên sai machine sẽ tự
forward qua SSH tới đúng machine, dựa vào config.

### 5.1 `build.sh`

```
./build.sh <config.toml> [--size mini|lab] [--skip-sync] [--reset]
```

| Tham số | Tác dụng |
|---|---|
| `<config.toml>` | Bắt buộc. Được copy sang mọi machine khác dưới tên `deploy.toml` |
| `--size mini\|lab` | Bộ dữ liệu cho lần chạy này; ghi đè `project.size` (có tác dụng khi đã có `make data`/`load`) |
| `--skip-sync` | Bỏ qua bước 3; các machine khác giữ bản copy hiện tại |
| `--reset` | Xoá container và data volume của mọi station trước khi start, nên dữ liệu sẽ được load lại khi đã có `make load`. Không hỏi lại |

| Bước | Làm gì | Trạng thái |
|---|---|---|
| 1/6 resolve | Validate config, in placement và SSH access. Exit 2 nếu có lỗi | Available |
| 2/6 preflight | Với từng machine: SSH ở batch mode, `docker`, `docker compose`, `make`, `python3` ≥ 3.8, `tar`, port còn trống hoặc thuộc container `ridb-*` | Available |
| 3/6 sync | `tar` qua SSH tới mọi machine không phải device này; ghi config thành `deploy.toml` và tên machine vào `.deploy/self` | Available |
| 4/6 start | `make up MACHINE=<m>` trên từng machine, chờ một `SELECT 1` thật trên địa chỉ LAN của từng station (tối đa 120 s), rồi chạy `make ping` và `make probe` | Available |
| 5/6 data, load, link, check | Chạy từng target trên machine của central nếu đã có, nếu chưa thì in `not implemented yet, skipped`. Khi chạy lại, data và load sẽ được bỏ qua nếu đã có một lần load đầy đủ cùng size | Target còn planned; phần bỏ qua planned (phase 4) |
| 6/6 entry UI and dashboard | Tương tự, cho `entry` và `dash`, rồi in URL | Target còn planned |

Exit code 0 khi thành công, 2 khi tham số sai hoặc lỗi config, khác 0 khi preflight hoặc bước
start fail.

### 5.2 Make target

Dùng `DEPLOY=<file>` với bất kỳ target nào để chọn config khác. `make help` in danh sách target.

| Target | Làm gì | Chạy ở đâu | Thay đổi dữ liệu | Trạng thái |
|---|---|---|---|---|
| `make all` | `./build.sh $(DEPLOY)` | Control device | Giữ dữ liệu. Việc bỏ qua data/load khi đã có một lần load đầy đủ cùng size là planned (phase 4) | Available |
| `make up [MACHINE=X]` | Build image (có cache sau lần đầu), start các service đặt trên X, chờ `SELECT 1`. Không có `MACHINE`: machine của device này | Machine X | Không | Available |
| `make down [MACHINE=X]` | Stop và xoá container, giữ volume. Không có `MACHINE`: mọi machine | Từng machine | Không | Available |
| `make reset [MACHINE=X]` | Như `down`, và **xoá data volume** | Từng machine | **Có, xoá toàn bộ dữ liệu** | Available |
| `make stop STATION=s` | Stop một station (`central`, `north`, `south`, `reference`); dùng cho D8 | Machine của station | Không | Available |
| `make start STATION=s` | Start lại mà không tạo lại container, chờ `SELECT 1` | Machine của station | Không | Available |
| `make ps [MACHINE=X]` | `docker compose ps` cho từng machine | Từng machine | Không | Available |
| `make ping` | `SELECT 1` tới địa chỉ LAN của mọi station từ host của central, từ bên trong central, và từ tools container. Exit khác 0 nếu có lỗi | Machine của central | Không | Available |
| `make probe` | FDW link tối thiểu: bảng `ridb_probe.whoami` trên north và south, server `probe_north`/`probe_south` trên central, rồi đọc một dòng từ mỗi bên qua FDW | Machine của central | Chỉ tạo lại các object chẩn đoán `ridb_probe` và server `probe_*` | Available |
| `make describe` | Resolve và in placement cùng SSH access | Tại chỗ | Không | Available |
| `make sync MACHINE=X` | Copy checkout này và config sang X | Control device | Ghi đè code và `deploy.toml` trên X; giữ `data/` và `results/` của X | Available |
| `make help` | In danh sách target | Tại chỗ | Không | Available |
| `make data` | Chạy generator của giảng viên, không sửa, trong tools container; output ở `data/<size>/` | Machine của central | Ghi file CSV | Planned (phase 1) |
| `make load` | Load reference, chia CSV thành các fragment, load từng station từ trạng thái rỗng | Machine của central | **Có, luôn build lại mọi database từ rỗng** | Planned (phase 1) |
| `make link` | Build FDW server, foreign table và view `all_<table>` trên central. Idempotent | Machine của central | Tạo lại các object của coordinator | Planned (phase 1) |
| `make check` | Verify fragmentation, key, replica, JSONB, số dòng và query. Exit khác 0 nếu có lỗi | Machine của central | Không | Planned (phase 1–2) |
| `make delay-on` / `make delay-off` | Thêm hoặc gỡ delay `tc netem` bên trong container central | Machine của central | Không | Planned (phase 2) |
| `make bench` | Đo Q1–Q3 có và không có delay, ghi vào `results/` | Machine của central | Ghi `results/` | Planned (phase 2) |
| `make entry` / `make dash` | Start container của entry UI / dashboard | Machine của central | Entry UI ghi dòng mới | Planned (phase 3) |

`make implemented T=<target>` được `build.sh` dùng nội bộ: exit 0 nếu target đã được hiện thực.

### 5.3 Helper cấp thấp (available)

| Lệnh | Mục đích |
|---|---|
| `scripts/ridb.sh help` | Liệt kê mọi lệnh helper |
| `scripts/ridb.sh sql <station> [psql args]` | `psql` tới địa chỉ LAN của một station, ví dụ `scripts/ridb.sh sql central -c "SELECT 1"` |
| `scripts/ridb.sh tools <cmd…>` | Chạy một lệnh trong tools container Python 3.12 trên machine này |
| `scripts/ridb.sh on <machine> <cmd…>`, `on-central <cmd…>` | Chạy một lệnh trong checkout của một machine, tại chỗ hoặc qua SSH |
| `scripts/ridb.sh preflight <machine>` | Chỉ chạy các bước preflight |
| `scripts/outage_test.sh [north\|south]` | Trên machine của central, sau `make probe`: giữ một session mở, query qua FDW, stop station, query lại (phải fail), start nó, query lại (phải thành công mà không cần link lại) |
| `bash tests/config/run.sh [python]` | Resolve mọi config trong `tests/config/` và in exit code cùng thông báo của từng file. Kết quả đúng là `exit=2` cho mọi `bad_*` và `exit=0` cho mọi `ok_*`. Bản thân script luôn exit 0, nên hãy đọc output |

---

## 6. Dữ liệu

- **Generator.** `datagen/de05_insurance/generate.py`, file của giảng viên, được commit nguyên
  vẹn. SHA-256 `88e5aa32fba2d9a0a09d0b8f059d59ff9d8962fc56ef04e222c9675363c1fd77`. Không bao giờ
  được sửa. Seed **846051** được cố định bên trong, nên mọi machine sinh ra cùng một dữ liệu.
- Generator cần Python ≥ 3.11, nên project chạy nó trong tools container `python:3.12` (planned
  `make data`). Chạy bằng tay: `python3 generate.py --size mini` trong `datagen/de05_insurance/`
  sẽ ghi vào `output/mini/` ở đó (xem [datagen/README.md](datagen/README.md)).
- **Output.** Mỗi bảng một file CSV có dòng tiêu đề, và `summary.json` với số dòng theo bảng, theo
  vùng, liên vùng và theo loại claim.

| Size | `plan` | `office` | `policyholder` | `policy` | `claim` | Dùng cho |
|---|---:|---:|---:|---:|---:|---|
| `mini` | 6 | 6 | 12 | 24 | 36 | Xem bằng mắt, test nhanh |
| `lab` | 25 | 30 | 20,000 | 40,000 | 60,000 | Đo và demo |

Tham số của generator: holder theo vùng north 40%, central 17%, south 43%; loại claim motor 45%,
health 35%, property 20%; 7% claim nộp ở văn phòng vùng khác; `claim_date` từ 2025-01-01 đến 2026-06-30; `start_date` của
policy từ 2024-01-01 đến 2026-03-31 (vì vậy Q1 và Q2 phải lọc bỏ các policy bắt đầu trong 2024
hoặc 2026).

**Load và chia dữ liệu (planned, phase 1; mục 3 của plan).** `make load` load reference từ các
file CSV gốc bằng `COPY … WITH (FORMAT csv, HEADER true)`. Sau đó nó chia các CSV theo chuỗi cha
(holder → policy → claim → các dòng detail) vào `data/<size>/fragments/<station>/` và load từng
station: schema, constraint của station, catalog, fragment, sequence, `ANALYZE`. Mỗi lần chạy đều
bắt đầu từ rỗng, nên chạy lần hai cho ra cùng một trạng thái. Nó in số dòng của từng fragment cạnh
`summary.json` và fail khi có chênh lệch, khi gặp vùng lạ hoặc thiếu dòng cha.

---

## 7. Query Q1–Q5

Planned, phase 2 (mục 1.5 của plan). Đề bài không định nghĩa "năm 2025" cho một policy hay một
claim. **Quy ước của nhóm:** một policy thuộc năm 2025 nếu `start_date` nằm trong
[2025-01-01, 2026-01-01); một claim thì xét `claim_date`. Cùng một định nghĩa được dùng cho
reference và cho các query phân tán.

| Query | Định nghĩa | Chạy ở đâu |
|---|---|---|
| Q1 | Tổng `premium` theo plan cho holder `north`, các policy bắt đầu trong 2025 | Trực tiếp trên `north`, không có `Foreign Scan`. Một phiên bản chạy trên coordinator chỉ để so sánh |
| Q2 | Theo vùng của holder: tổng `amount` của claim approved trong 2025 chia cho tổng `premium` của các policy bắt đầu trong 2025. Hai tổng được tính riêng rồi mới join. NULL khi tổng premium bằng 0 | `central`, qua các view `all_*` (chạm cả ba station) |
| Q3 | Các claim nộp tại một văn phòng miền nam trong một tháng, kèm `home_region` của holder | `central` (chạm cả ba station, vì claim liên vùng được lưu cùng policy của nó) |
| Q4 | Claim health có `detail->>'days_inpatient' >= 5` và tổng `items[].cost` lớn hơn 20,000,000 VND, từ `jsonb` | `central` |
| Q5 | Cùng kết quả đó, từ `claim_health` và `claim_health_item` | `central` |

Tham số của Q3 theo một quy tắc cố định trên dữ liệu `lab`: văn phòng miền nam và tháng có nhiều
claim liên vùng nhất, hoà thì lấy `office_id` nhỏ nhất, rồi tháng sớm nhất. Chúng được in ra, lưu
trong `results/`, và có thể ghi đè cho demo (`Q3_OFFICE`, `Q3_MONTH`).

Mỗi query là một SQL template, được render với tên bảng thường (reference, Q1 trên north) và với
`all_<table>` (coordinator), nên hai phiên bản không thể lệch nhau.

---

## 8. Verify, đo, entry UI và dashboard

Tất cả đều planned. Chi tiết nằm ở các mục của plan ghi trong từng tiêu đề.

### 8.1 `make check` (phase 1–2, mục 4 của plan)

Exit khác 0 nếu có bất kỳ check nào fail hoặc có station không truy cập được.

| Nhóm | Chứng minh điều gì |
|---|---|
| Completeness và reconstruction | Với mỗi bảng trong 8 bảng được fragment, `all_<table>` bằng bảng của reference, so như một multiset các dòng đầy đủ |
| Disjointness | Không có giá trị primary key nào nằm ở hơn một fragment |
| Placement | Mọi holder nằm ở station của vùng mình; mọi policy, claim và dòng detail có dòng cha trên cùng station |
| Key toàn cục | Primary key là duy nhất trên toàn hệ thống; mọi foreign key đều resolve được qua `all_*` và các catalog |
| Replica của catalog | `plan` và `office` trên từng station bằng reference |
| Nhất quán JSONB | Tồn tại đúng dòng subtype khớp với `claim_type`; các trường scalar khớp nhau; `parts[]` bằng `claim_motor_part`; `items[]` bằng `claim_health_item` |
| Số dòng gốc | Các dòng có ID của generator khớp `summary.json`, theo bảng, theo vùng và liên vùng |
| Query | Q1 trên north bằng Q1 trên reference, plan của nó không có `Foreign Scan`; Q2–Q5 trên central bằng reference; Q4 và Q5 trả về cùng tập claim ID |

Entry UI replay từng lần ghi đã commit vào reference, nên `make check` vẫn chính xác sau khi thêm
dòng mới.

### 8.2 `make bench` (phase 2, mục 6 của plan)

- Thứ tự: tắt delay, đo; bật delay, đo; tắt delay.
- Mỗi query chạy 5 lần trên cùng một connection đang mở. Bỏ lần đầu; báo cáo median của bốn lần
  còn lại.
- Output:

| File | Nội dung |
|---|---|
| `results/results.csv` | Query, station của client, bộ dữ liệu, chế độ delay, năm thời gian đo thô, median, số dòng, tham số |
| `results/explain/` | `EXPLAIN (VERBOSE)` của Q1 trên north và Q1–Q5 trên central |
| `results/metrics.json` | N1 số dòng mỗi fragment, N2 các station bị chạm và SQL remote của từng query, N4 tỉ lệ liên vùng, N5 kích thước `jsonb` so với dạng quan hệ, có và không có GIN index |

### 8.3 Delay 30 ms (phase 2, mục 2.5 của plan)

- `make delay-on` thêm một qdisc `tc netem` `delay_ms` (mặc định 30) **bên trong container
  central**, với một filter chỉ khớp địa chỉ của các machine khác. Image station có sẵn
  `iproute2`, và các container có `NET_ADMIN` cho việc này.
- Bị delay: traffic từ coordinator tới các station trên machine khác. Không bị delay: các station
  trên chính machine của central, SSH, dashboard, và Q1, vì Q1 chạy trực tiếp trên `north`.
- Delay áp lên các packet rời khỏi central, nên mỗi round trip request/response tăng khoảng 30 ms.
  Bench ghi lại một FDW probe cho mỗi remote server ở cả hai chế độ làm bằng chứng.
- `make delay-off` gỡ qdisc. `make down` cũng xoá nó, vì container bị xoá.

### 8.4 Entry UI (phase 3, mục 5.1 của plan)

- Form cho policyholder, policy và claim mới; chọn loại claim sẽ hiện các trường của loại đó.
- Một holder được ghi vào station của `home_region`; một policy hoặc claim được ghi vào station
  đang giữ dòng cha của nó, tìm bằng cách hỏi trực tiếp từng station.
- Một claim, `detail` của nó, dòng subtype và các dòng con được ghi trong một transaction trên
  station sở hữu. Kết quả ghi rõ station, machine và địa chỉ, và đánh dấu claim liên vùng.
- Target không truy cập được thì báo lỗi. Một lần ghi không bao giờ bị chuyển sang station khác.
  Nếu một station có thể đang giữ dòng cha bị down, lần ghi bị từ chối.
- "Add N random rows" tạo claim trên các policy ngẫu nhiên đã có, khoảng 7% là liên vùng; các
  dòng dành cho station không truy cập được được báo là failed.

### 8.5 Dashboard (phase 3, mục 5.2 của plan)

- Mỗi station một tile: machine, địa chỉ, xanh hoặc đỏ, số dòng của cả mười bảng. Mỗi tile được
  một poller riêng đọc bằng connection trực tiếp (không qua `postgres_fdw`), connect timeout 1 s
  và có statement timeout, nên một station chết không làm treo các station khác.
- Bảng tổng hợp: theo từng bảng, tổng các fragment so với reference; hiển thị là chưa đầy đủ, chứ
  không phải một con số, khi có station bị down.
- Event log: dòng mới, mất kết nối, kết nối lại. Trang refresh mỗi giây.

---

## 9. Bản đồ demo D1–D8

Lệnh cho k = 2. Runbook đầy đủ kèm output mong đợi là planned (phase 4).

| Demo | Lệnh | Chạy được ngay bây giờ |
|---|---|---|
| D1 Build trên ≥ 2 machine | `make all` (hoặc `./build.sh deploy.toml --reset` để bắt đầu sạch), rồi `make ps` và dashboard | Một phần: bốn instance PostgreSQL start trên hai machine và `make ping`/`make probe` pass. Load, số dòng và tile còn planned |
| D2 Fragmentation và key | `make check` | Chưa (phase 1) |
| D3 Q1, Q2 so với reference, Q1 không có `Foreign Scan` | Lệnh query và `make check` | Chưa (phase 2) |
| D4 Q3 và các station nó chạm tới | Lệnh query với `EXPLAIN (VERBOSE)` | Chưa (phase 2) |
| D5 Q4 bằng Q5 | Lệnh query, `make check` | Chưa (phase 2) |
| D6 Delay | `make delay-on`, chạy lại Q1–Q3, `make delay-off`; `make bench` để lấy số liệu | Chưa (phase 2) |
| D7 Insert | Entry UI ở `http://<central host>:8001/`, dashboard ở `:8002/` | Chưa (phase 3) |
| D8 Station bị down | `make stop STATION=south`, quan sát, `make start STATION=south` | Một phần: stop và start chạy được từ control device, và `scripts/outage_test.sh south` cho thấy một FDW query fail sau khoảng 5 s rồi hồi phục trên cùng session. Tile, lỗi của entry UI và hành vi của Q1/Q2 còn planned |

Với k = 3, D8 cũng stop `south` (machine C), để Q1 trên `north` vẫn chạy được.

---

## 10. Cấu trúc repository

Các file đã commit, cộng với cặp README này.

| Đường dẫn | Nội dung |
|---|---|
| `README.md`, `README.vi.md` | File này, bản tiếng Anh và tiếng Việt |
| `docs/DESIGN_AND_PLAN.md`, `docs/DESIGN_AND_PLAN.vi.md` | Thiết kế và kế hoạch triển khai (tài liệu gốc) |
| `build.sh` | Build bằng một lệnh từ một config (mục 5.1) |
| `Makefile` | Các make target (mục 5.2) |
| `deploy.toml` | Config test của nhóm (k = 2). Hãy thay bằng config của bạn |
| `config/deploy.k2.example.toml` | Config ví dụ, hai machine |
| `config/deploy.k3.example.toml` | Config ví dụ, ba machine |
| `.env.example` | Mẫu cho `.env` (password database) |
| `.gitignore` | Bỏ qua `.env`, `.deploy/`, `data/`, output của generator, cache |
| `docker-compose.yml` | Một file compose cho mọi machine; mỗi service một bridge network |
| `docker/station.Dockerfile` | `ridb-station:18`: `postgres:18` cộng `iproute2` |
| `docker/tools.Dockerfile` | `ridb-tools:1`: `python:3.12-slim` cộng `psycopg` 3.2 và `flask` 3.1 |
| `ridb/config.py` | Config resolver và validator (trên host và trong container) |
| `ridb/ping.py` | `SELECT 1` tới mọi station từ tools container |
| `ridb/__init__.py` | Đánh dấu package |
| `scripts/ridb.sh` | Dispatcher phía host: local hay SSH, compose, kiểm tra sẵn sàng, ping, probe, sync, preflight |
| `scripts/preflight.sh` | Check từng machine; chạy local hoặc qua SSH mà không cần checkout |
| `scripts/outage_test.sh` | Test stop/start trên một FDW session đang mở |
| `datagen/README.md` | Ghi chú của giảng viên về các generator (tiếng Việt) |
| `datagen/de05_insurance/generate.py` | Generator của giảng viên cho Đề 5. Không bao giờ sửa |
| `tests/config/*.toml` | Config để test resolver: `bad_*` (phải bị từ chối), `ok_*` (phải resolve được) |
| `tests/config/run.sh` | Chạy resolver trên mọi config test |

Planned, do các phase sau tạo ra: các file SQL schema (`schema_central.sql`,
`station_constraints.sql`), các module Python cho load, check, query, bench, entry UI
(`ridb.entry_app`) và dashboard (`ridb.dash_app`), `data/<size>/` (sinh ra, không commit),
`results/`, và `docs/RUNBOOK.md`.

---

## 11. Xử lý sự cố

Các vấn đề đã gặp khi build và test phase 0, kèm cách xử lý.

| Triệu chứng | Nguyên nhân | Cách xử lý |
|---|---|---|
| `config error: …`, exit 2 ở bước 1 | Config không hợp lệ: host loopback, host trùng, key lạ, trùng port, các station nằm trên một machine, k < 2 … | Đọc thông báo một dòng; nó nêu tên machine, key hoặc port |
| `cannot SSH to 'user@…' … in batch mode` | Chưa đăng nhập bằng key, sai key, sai user hoặc sai `ssh_port` | Kiểm tra `ssh`, `identity_file`, `ssh_port`; đưa public key vào `~/.ssh/authorized_keys` trên remote. Sai port thì fail sau khoảng 8–10 s (`ConnectTimeout=8`) |
| `identity_file … does not exist on this device` | Đường dẫn key sai trên control device, hoặc một machine remote cố forward lệnh tới machine thứ ba | Sửa đường dẫn, hoặc chạy lệnh từ control device |
| `the host key of … is not in ~/.ssh/known_hosts` | Lần kết nối đầu tiên từ device này | Đăng nhập bằng tay một lần để chấp nhận key, rồi chạy lại |
| `warning: machine B: ssh = '…' has no user@ and is not an address` | `ssh` nhiều khả năng là alias trong `~/.ssh/config` | Dùng `ssh = "user@address"` và `identity_file`; alias không chạy được trên device khác |
| `port N is already in use by another program` (hoặc `by container X (not ours)`) | Một service khác đang dùng port đó trên machine | Chọn port khác trong `[ports]` |
| `from-central` hiện `self(n/a)` cho central; một kết nối từ trong central tới chính địa chỉ LAN và port của nó bị timeout | Mỗi service có Docker network riêng (cần thiết vì firewall của host drop traffic cùng network tới port đã publish). Một container không truy cập được port đã publish của chính nó | Bình thường. Central đọc trực tiếp các bảng local; dùng tools container cho các kết nối tới central |
| Một station bị stop làm FDW query fail sau khoảng 5 s, chứ không fail ngay | Host remote drop packet tới port đã đóng; thời gian fail bị giới hạn bởi `tcp_user_timeout` (5000 ms trong probe), không phải `connect_timeout` | Bình thường. Session hồi phục sau `make start` mà không cần link lại |
| `make stop STATION=north` chạy trên machine B fail với `could not SSH from this device to machine A` | Chỉ control device có SSH key tới các machine khác | Chạy nó từ control device, hoặc trên chính machine của station |
| `make ps` hiện image ID (`sha256:…`) thay vì `ridb-station:18` | Cùng các image đó đã được build dưới một compose project name khác trên machine này, làm tag bị chuyển | Chạy `make up MACHINE=<m>`; tag sẽ quay về. Container có thể bị tạo lại một lần; volume vẫn giữ dữ liệu |
| Một file đã xoá hoặc đổi tên ở local vẫn còn trên machine remote | Sync là overlay: nó thêm và ghi đè, không bao giờ xoá | Xoá file cũ trong checkout trên remote bằng tay |
| `<station> did not answer SELECT 1 on <host>:<port> within 120s` | Container không start được, hoặc từ machine đó không tới được địa chỉ LAN hay port | `make ps MACHINE=<m>`, `docker logs <container>`; kiểm tra `host` và firewall |
| Compose in một số dòng tiến trình hai lần | Output của Compose v5 | Chỉ là hiển thị |

---

## 12. Giới hạn và các mục chưa verify

- **k = 3 trên machine thật: chưa chạy.** Mới chỉ check phần resolve config, service của từng
  machine và môi trường Compose. Không có machine thứ ba.
- **bash 3.2** (mặc định trên macOS): các script phía host tránh tính năng của bash 4 qua việc đọc
  code, nhưng mới chỉ chạy trên bash 5.
- **Host macOS hoặc Windows: chưa chạy.** Các fallback `lsof`/`netstat` trong preflight và delay
  `tc netem` bên trong VM của Docker Desktop chưa được test.
- **Control device không phải là một trong các machine** (ví dụ một laptop): code đã có nhưng chưa
  chạy.
- **Nhánh host key của preflight** chưa được kích hoạt, vì các machine test đã biết key của nhau.
- **Build image lần đầu trên machine không có Docker cache**: đã chạy được một lần nhưng log không
  được giữ lại; các lần chạy đã verify đều dùng lại layer có cache.
- **Phase 1–4** (data, load, link, check, query, delay, bench, entry UI, dashboard) còn planned.
  Mọi thông tin về chúng trong README này lấy từ plan, không phải từ một lần chạy.
- **Năm 2025** trong Q1 và Q2 là quy ước của nhóm (mục 7), không phải của giảng viên.
- Mạng ở buổi bảo vệ (firewall, Wi-Fi client isolation, hotspot dự phòng) chưa được test.

---

## 13. Sử dụng AI

Môn học yêu cầu công khai việc sử dụng AI. Nhóm đã dùng Claude Code (Anthropic) để soạn thảo thiết
kế và kế hoạch triển khai, viết code, test và tài liệu, kể cả README này, và để chạy test trên các
machine của nhóm. Mỗi task hiện thực được một session QC Claude Code riêng, độc lập kiểm tra lại:
session đó chạy lại test trên machine thật và cố tìm cách làm hỏng kết quả. Các thành viên trong
nhóm chịu trách nhiệm hiểu, verify và bảo vệ toàn bộ nội dung đó.

---

## 14. Thành viên và phân công

Nhóm tự điền.

| Thành viên | MSSV | Phụ trách |
|---|---|---|
| | | |
| | | |
| | | |
