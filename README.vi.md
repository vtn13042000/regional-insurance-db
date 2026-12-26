# Regional Insurance Database

CS5104 Advanced Database Systems · đồ án nhóm cuối kỳ · Đề 5 (Bảo hiểm ba văn phòng vùng)

English: [README.md](README.md)

## 1. Đây là gì

Một công ty bảo hiểm hoạt động ở ba vùng. Project này lấy schema bảo hiểm tập trung của giảng viên
và phân tán nó ra ba **station** PostgreSQL 18, `north`, `central` và `south`, chạy trong Docker
trên k ≥ 2 machine của một mạng LAN. Mỗi station chỉ lưu policyholder của vùng mình và mọi dòng phụ
thuộc vào họ. `central` đồng thời là **coordinator**: thông qua `postgres_fdw` nó trả lời năm query
toàn cục Q1–Q5 với kết quả giống hệt một instance PostgreSQL thứ tư không fragment, gọi là
**reference**. Một **entry UI** insert dòng mới trực tiếp vào đúng station. Một **dashboard** hiển
thị trạng thái và số dòng của từng station theo thời gian thực. Một file config, `deploy.toml`, mô
tả các machine. Một lệnh duy nhất, `./build.sh deploy.toml` (hoặc `make all`), build toàn bộ hệ
thống từ các machine sạch: nó generate và load dữ liệu, link coordinator, verify mọi thứ và start
cả hai UI.

Thiết kế và lý do nằm trong [docs/DESIGN_AND_PLAN.vi.md](docs/DESIGN_AND_PLAN.vi.md)
([English](docs/DESIGN_AND_PLAN.md)). Các bước demo nằm trong [docs/RUNBOOK.md](docs/RUNBOOK.md)
(note ngắn gồm lệnh terminal và raw SQL: [docs/DEMO_NOTE.vi.md](docs/DEMO_NOTE.vi.md), [English](docs/DEMO_NOTE.md)),
cách một database trở thành ba station và cách các station reach lẫn nhau nằm trong
[docs/DECENTRALIZATION.md](docs/DECENTRALIZATION.md) (English), và các số liệu N1–N5 đã đo được giải thích trong [docs/RESULTS_NOTES.md](docs/RESULTS_NOTES.md).

**Trạng thái.** Phase 0–4 của plan đã xong và đã được verify trên hai machine thật (k = 2), mỗi
phase đều được một lượt check độc lập. Từ volume trống, `make all` build hệ thống trong
40 s và `make check` pass 127 trên 127 check. Chưa có lần chạy thật nào trên ba machine (k = 3); mới
chỉ test phần resolve config cho trường hợp này (mục 15). Tag git `final`, report và slide là phần
nhóm còn phải làm.

Mục lục: [2 Kiến trúc](#2-kiến-trúc-tổng-quan) ·
[3 Yêu cầu](#3-yêu-cầu-trước-khi-cài) · [4 Bắt đầu nhanh](#4-bắt-đầu-nhanh) ·
[5 Config](#5-tham-chiếu-config-deploytoml) · [6 Lệnh](#6-tham-chiếu-lệnh) ·
[7 Dữ liệu](#7-dữ-liệu) · [8 Query](#8-query-q1q5) · [9 Verify](#9-verify-make-check) ·
[10 Đo đạc](#10-đo-đạc-make-bench-và-delay-30-ms) ·
[11 Entry UI và dashboard](#11-entry-ui-và-dashboard) · [12 Demo](#12-bản-đồ-demo-d1d8) ·
[13 Cấu trúc repository](#13-cấu-trúc-repository) · [14 Xử lý sự cố](#14-xử-lý-sự-cố) ·
[15 Giới hạn](#15-giới-hạn-và-các-điểm-chưa-verify) · [16 AI](#16-sử-dụng-ai) ·
[17 Nhóm](#17-nhóm-và-phân-công)

---

## 2. Kiến trúc tổng quan

| Thành phần | Là gì | Chạy ở đâu |
|---|---|---|
| `north`, `central`, `south` | Mỗi vùng một container PostgreSQL 18, database `insurance` | Do `deploy.toml` quyết định placement (mục 5.3) |
| Coordinator | Chính station `central`. Nó có một `postgres_fdw` server cho `north` và `south`, hai schema `north` và `south` chứa tám bảng được fragment dưới dạng foreign table, và một view `all_<table>` cho mỗi bảng được fragment | Cùng chỗ với `central` |
| Reference | Một container PostgreSQL thứ tư chứa toàn bộ dữ liệu, không fragment. Chỉ dùng để verify: bởi `make check`, `make query`, `make bench` và phần summary của dashboard. Entry UI copy mọi write đã commit sang đây | Machine 1 khi k ≤ 3, machine 4 khi k ≥ 4 |
| Entry UI | Entry service: JSON API và một trang ở port 8001. Insert mỗi dòng mới trực tiếp vào station của nó. Web app hiện cùng trang đó với tên "New contract" (`/entry`) | Luôn trên machine của central |
| Dashboard | Web app ở port 8002: Monitoring (mỗi station một tile, đọc trực tiếp từ từng station), New contract, Records, Queries, Figures trong một navigation dọc | Luôn trên machine của central |
| Tools container | `python:3.12-slim` kèm `psycopg` và `flask`. Chạy toàn bộ Python của project: generator, loader, check, query, bench, hai UI | Machine của central |

Mọi kết nối database đều đi tới **địa chỉ LAN và port đã publish** của machine, kể cả giữa hai
container trên cùng một machine. Nhờ vậy placement đổi được mà không cần sửa code, và một lỗi mạng
LAN không thể bị che bởi tên container.

### k = 2 (layout đã test)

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
  C -- "postgres_fdw, same machine, never delayed" --> N
  C -- "postgres_fdw over the LAN, +30 ms with make delay-on" --> S
  E -- "direct writes" --> C
  E --> N
  E --> S
  E -. "replay" .-> R
  D -. "direct reads" .-> C
  D -.-> N
  D -.-> S
  D -.-> R
```

### k = 3 (đã test resolve config; chưa chạy thật)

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
  C -- "postgres_fdw over the LAN, +30 ms with make delay-on" --> N
  C -- "postgres_fdw over the LAN, +30 ms with make delay-on" --> S
  E --> C
  E --> N
  E --> S
  E -. "replay" .-> R
  D -.-> C
  D -.-> N
  D -.-> S
  D -.-> R
```

### Fragmentation

| Bảng | Chia thế nào | Nằm ở đâu | Enforce bằng gì |
|---|---|---|---|
| `policyholder` | Primary horizontal fragmentation: `home_region = '<station>'` | Station của vùng người đó | `CHECK (home_region IS NOT NULL AND home_region = '<station>')` trên từng station |
| `policy` | Derived horizontal fragmentation, theo `policyholder` qua `holder_id` | Cùng chỗ với holder của nó | Foreign key cục bộ tới `policyholder`, `CHECK (holder_id IS NOT NULL)` |
| `claim` | Derived horizontal fragmentation, theo `policy` qua `policy_id` | Cùng chỗ với policy của nó, **không** ở văn phòng nộp hồ sơ | Foreign key cục bộ tới `policy`, `CHECK (policy_id IS NOT NULL)`, một JSONB `CHECK` trên `detail` theo `claim_type` |
| `claim_motor`, `claim_health`, `claim_property` | Derived horizontal fragmentation, theo `claim` | Cùng chỗ với claim của nó | Foreign key cục bộ có sẵn trong schema |
| `claim_motor_part`, `claim_health_item` | Derived horizontal fragmentation, theo bảng subtype của nó | Cùng chỗ với dòng cha | Foreign key cục bộ có sẵn trong schema |
| `plan`, `office` | Replicate | Bản đầy đủ trên mọi station | Load từ cùng một file CSV; `make check` so sánh từng bản copy với reference |

Hệ quả:

- Không có foreign key nào vượt qua ranh giới station. Cả chín foreign key của schema đều là
  foreign key thật trên mọi station.
- Một claim nộp ở văn phòng vùng khác (7,11 % số claim) được lưu cùng policy của nó.
  `claim.office_id` ghi lại nơi nộp. Chính các dòng này buộc Q3 phải đọc mọi station.
- Key mới lấy từ một sequence cho mỗi bảng trên mỗi station, `INCREMENT 3`, bắt đầu trên key lớn
  nhất của generator. Số dư `key mod 3` là 0 trên north, 1 trên central, 2 trên south, nên hai
  station không bao giờ cấp trùng `holder_id`, `policy_id` hay `claim_id`.
- `claim.detail` (`jsonb`) và các dòng chi tiết dạng quan hệ chứa cùng một thông tin. JSONB
  `CHECK` validate hình dạng JSON. Sự khớp nhau giữa hai dạng trải trên nhiều bảng, nên
  `make check` verify nó, còn entry UI insert cả hai trong một transaction.

---

## 3. Yêu cầu trước khi cài

### Mỗi machine chạy station

| Cần | Vì sao | Preflight có check không |
|---|---|---|
| Linux có Docker Engine; user chạy được `docker` mà không cần `sudo` | Mọi service là container | Có (`docker` và daemon) |
| Docker Compose v2 plugin (`docker compose`, không phải `docker-compose`) | Một file compose dùng cho mọi machine | Có |
| `make`, `bash`, `tar` | Make target, script, sync | `make` và `tar` |
| `python3` ≥ 3.8, chỉ thư viện chuẩn | Config resolver `ridb/config.py` | Có |
| `ss`, `lsof` hoặc `netstat` | Check port trong preflight | Không (dùng công cụ đầu tiên tìm thấy) |
| Các port trong config còn trống, hoặc đang được container `ridb-*` của project này publish | Station publish port ra LAN | Có |
| Có internet ở lần build đầu | Pull `postgres:18` và `python:3.12-slim`, gói Debian `iproute2`, `psycopg` 3.2 và `flask` 3.1 từ PyPI | Không |

Đã test: machine A với Python 3.10, Docker 29, Compose v5; machine B với Python 3.8.10, Docker 28,
Compose v2.35. Host không bao giờ cần Python ≥ 3.11: generator và toàn bộ Python của project chạy
trong tools container.

### Control device (nơi chạy `build.sh`)

Có thể chính là machine 1 (đây là cách đã test) hoặc một máy khác trong LAN (code đã có nhưng chưa
chạy).

| Cần | Vì sao |
|---|---|
| `bash`, `python3` ≥ 3.8, `make`, `tar` | Chạy `build.sh`, resolver và tạo archive để sync |
| OpenSSH client và đăng nhập bằng key tới mọi machine khác | Preflight, sync và forward lệnh. Mọi lệnh gọi đều dùng `BatchMode=yes`, nên không bao giờ hỏi password; thiếu key thì fail kèm thông báo |
| Một bản clone của repository này | `build.sh` copy nó sang các machine khác |
| Một trình duyệt web | Entry UI và dashboard |

**Tùy chọn: conda environment cho control device.** `bash scripts/setup_conda_env.sh [env-name]`
(tên mặc định `ridb`) tạo environment từ `environment.yml`. Nếu đã có environment cùng tên thì nó
được update, không tạo lại: python thành 3.10 và thêm `make`, các package khác được giữ nguyên
(truyền tên khác nếu không muốn đụng tới environment của bạn).

| | |
|---|---|
| Trong environment (conda-forge) | `python` 3.10 và `make`: tất cả những gì các lệnh phía host dùng mà conda cung cấp được |
| Không nằm trong đó, chỉ được check | Docker, Docker Compose, `ssh`, `tar`, `bash`: script in một bảng, found hoặc missing kèm version, và cần cài gì |
| Cần có | conda, mamba hoặc micromamba đã cài sẵn (nếu không tìm thấy, script in lệnh cài Miniforge; bản thân nó không cài gì, không dùng sudo). Không cần `conda init`. `RIDB_CONDA=/path/to/conda` để chọn chương trình |
| Self-check trong environment | version của python, `ridb/config.py` với `config/deploy.k2.example.toml`, `make -n all`, `tests/config/run.sh` |
| Exit status | 0 khi environment sẵn sàng; 1 khi không tìm thấy conda hoặc environment fail; thiếu Docker hay `ssh` chỉ là warning |
| Sau đó | `conda activate ridb`, rồi `./build.sh deploy.toml` (script in sẵn các dòng này, và dòng cần chạy trước trong shell chưa `conda init`) |

Environment này chỉ để tiện: `python3` ≥ 3.8 và `make` của hệ thống làm được cùng việc. Đã test
trong container trên Linux x86_64 với Miniforge (conda 26.9), Miniconda (conda 26.7) và micromamba
2.10: lần chạy đầu, lần chạy thứ hai, đường dẫn có dấu cách, checkout read-only, và dưới bash 3.2
với một chương trình thế chỗ conda. macOS arm64: mới chỉ check phần solve package (dry run); script
chưa chạy trên máy Mac. Control device không phải một trong các machine thì theo code không cần
Docker (mọi lệnh Docker được forward qua SSH), nhưng cách bố trí này chưa chạy;
`scripts/ridb.sh sql` luôn cần Docker trên device.

**Bước SSH làm một lần.** SSH ở batch mode fail ở lần kết nối đầu tiên từ một device, vì host key
của máy đích chưa có trong `~/.ssh/known_hosts`. Hãy đăng nhập bằng tay một lần, ví dụ
`ssh -i ~/.ssh/id_ed25519 user@192.168.1.11 true`, và chấp nhận key. Preflight nhận ra lỗi
"Host key verification failed" và báo đúng như vậy. Nếu chưa có đăng nhập bằng key, chạy
`ssh-copy-id -i ~/.ssh/id_ed25519.pub user@192.168.1.11` trước.

### Mạng

| Từ | Tới | Port (mặc định) | Dùng cho |
|---|---|---|---|
| Control device | Từng machine khác | `ssh_port` (22) | Preflight, sync, forward các `make` target |
| Machine của central: host, central container, tools container và container của UI | Mọi station và reference | 5433–5436 (`[ports]`) | `postgres_fdw`, load, link, check, query, bench, write của entry UI, read của dashboard |
| Host của mỗi machine | Địa chỉ LAN của chính nó | Port các station của nó | Readiness check (`SELECT 1`) |
| Trình duyệt, `scripts/demo.py` | Machine của central | 8001, 8002 | Entry UI và dashboard |

Trong bộ test, machine A chạy `ufw` với INPUT policy là DROP; các port Docker đã publish vẫn truy
cập được từ machine B. Mạng Wi-Fi có client isolation chặn traffic giữa các machine và sẽ không chạy
được.

---

## 4. Bắt đầu nhanh

```sh
# On the control device (here: machine A)
git clone <repository-url> regional-insurance-db
cd regional-insurance-db

# Describe your machines: start from an example, edit host, ssh, identity_file
cp config/deploy.k2.example.toml deploy.toml     # or config/deploy.k3.example.toml
$EDITOR deploy.toml
make describe                                    # resolves and prints the placement; touches nothing

# Optional: database password (build.sh copies .env.example to .env when .env is missing)
cp .env.example .env && $EDITOR .env

# Build everything
./build.sh deploy.toml                           # the same as: make all
```

`deploy.toml` trong repository là config test của nhóm. Hãy thay bằng config của bạn.

`build.sh` in ra sáu bước. Output rút gọn của lần chạy gate từ volume trống (k = 2, lab; địa chỉ đã
thay bằng địa chỉ mẫu):

```
=== [0s] 1/6 resolve /home/user/regional-insurance-db/deploy.toml
created .env from .env.example
=== [0s] 2/6 preflight
=== [2s] 3/6 sync
=== [3s] 4/6 start stations
ridb: north ready: SELECT 1 on 192.168.1.10:5434 (2s)
ridb: south ready: SELECT 1 on 192.168.1.11:5435 (1s)
=== [14s] 5/6 data, load, link, check
--- not loaded: no load stamp on north, central, south, reference: loading
--- make data (on machine A)
generator datagen/de05_insurance/generate.py sha256 88e5aa32…1fd77 OK (seed 846051)
--- make load (on machine A)
policyholder            7934     3389     8677     20000      20000         20000  OK
claim                  23796    10311    25893     60000      60000         60000  OK
load OK: lab on all 4 databases in 4.9s. …
--- make link (on machine A)
link OK in 1.9s
--- make check (on machine A)
check OK: 127 passed, 0 failed (7.2s)
=== [37s] 6/6 entry UI and dashboard
=== [40s] done in 40s
k = 2 machines, dataset = lab
  machine A    192.168.1.10     north:5434  central:5433  reference:5436  entry:8001  dash:8002
  machine B    192.168.1.11     south:5435
entry UI : http://192.168.1.10:8001/
dashboard: http://192.168.1.10:8002/
```

Sau đó mở URL của dashboard: đó là web app, navigation bên trái dẫn tới mọi trang (Monitoring,
New contract, Records, Queries, Figures). Monitoring hiện bốn tile xanh (ba station và reference)
và mọi dòng summary là `=`. URL của entry UI (port 8001) là entry service: cùng trang New contract
và JSON API.

**Chạy lại và dữ liệu.**

| Thao tác | Ảnh hưởng tới dữ liệu | Đã đo |
|---|---|---|
| Chạy lại `./build.sh deploy.toml` / `make all` sau một lần load đầy đủ cùng size | Giữ dữ liệu, kể cả các dòng đã insert qua entry UI. In `make data, make load: SKIPPED, data kept (complete lab load …)`, sau đó vẫn chạy link và check và restart các UI | 28 s; số dòng trước và sau giống hệt |
| Như trên nhưng sau `make down` | Như trên: volume vẫn còn sau `make down` | 28 s |
| Các database có một lần load đầy đủ, nhưng thiếu `data/<size>/` (các CSV của generator) | Chỉ chạy `make data` (generator là deterministic); bỏ qua load và giữ dữ liệu | 31 s |
| Không đọc được một load stamp (một database không trả lời) | Dừng với một lỗi thay vì load lại; check bằng `make ping`, rồi chạy lại | — |
| Load bị thiếu, dở dang hoặc lẫn lộn, hoặc `--size` khác | Load: `--- not loaded: <reason>: loading` | — |
| `./build.sh deploy.toml --reset` | Xoá volume của mọi station trên mọi machine, rồi generate, load, link và check từ trạng thái rỗng | 43 s |
| Chạy `make load` bằng tay | Luôn load lại cả bốn database từ trạng thái rỗng | ~5 s với lab |

---

## 5. Tham chiếu config (`deploy.toml`)

Resolver là `ridb/config.py`: Python ≥ 3.8, chỉ thư viện chuẩn. Nó dùng `tomllib` trên Python ≥ 3.11,
còn lại dùng một parser nhỏ có sẵn cho tập con TOML dùng ở đây. Bất kỳ lỗi nào cũng dừng
`build.sh` ở bước 1, trước khi đụng tới machine nào, với exit code 2 và một dòng
`config error: …`. Section và key lạ đều bị từ chối, nên gõ sai sẽ fail thay vì bị bỏ qua.

### 5.1 `[project]` (tuỳ chọn)

| Key | Kiểu | Mặc định | Ý nghĩa và quy tắc |
|---|---|---|---|
| `name` | string | `"ridb"` | Tiền tố của Compose project `<name>-<machine in lower case>`: container `ridb-a-central-1`, volume `ridb-a_central-data`. Chữ thường, chữ số, `-`, `_`; bắt đầu bằng chữ cái |
| `size` | string | `"lab"` | Dataset, `"mini"` hoặc `"lab"`. `build.sh --size` và `make … SIZE=` override giá trị này |
| `delay_ms` | integer | `30` | Delay mà `make delay-on` thêm vào. 0–10000 |
| `fdw_fetch_size` | integer | `1000` | `fetch_size` của `postgres_fdw`: số dòng mỗi round trip. 1–1000000 |

### 5.2 `[machines.<name>]` (ít nhất hai)

Số bảng `[machines.*]` chính là k, và **thứ tự của chúng trong file quyết định placement**. Tên
machine dùng chữ cái, chữ số, `-` và `_`; hai tên không được chỉ khác nhau ở chữ hoa/thường.

| Key | Kiểu | Mặc định | Ý nghĩa và quy tắc |
|---|---|---|---|
| `host` | string | bắt buộc | Địa chỉ LAN mà control device và các machine khác dùng để tới machine này. Không bao giờ là loopback: `127.x`, `::1`, `0.0.0.0`, `localhost` và các host name resolve ra loopback đều bị từ chối. Hai machine không được dùng chung host, kể cả qua hai tên cùng resolve ra một địa chỉ |
| `ssh` | string | `""` | Cách control device đăng nhập. `"local"`: machine chạy `build.sh` (tối đa một machine). `"user@address"`: trường hợp thông thường. Chỉ có địa chỉ: dùng user mặc định của ssh. `""`: local nếu `host` là một địa chỉ của device này, ngược lại SSH tới `host`. Dấu cách, ký tự shell, `-` ở đầu, user hoặc host rỗng đều bị từ chối. Một giá trị không phải địa chỉ IP cũng không phải tên có dấu chấm sẽ cho một **warning**: rất có thể đó là alias trong `~/.ssh/config`, thứ sẽ không chạy trên device khác |
| `identity_file` | string | không có | Private key **trên control device**; cho phép `~`. Thêm `-i <file> -o IdentitiesOnly=yes`. Chỉ check file có tồn tại hay không khi thực sự SSH tới machine này, nên bản copy đã sync vẫn load được trên machine không có key. Bị bỏ qua, kèm warning, khi `ssh = "local"`. Nếu không có, ssh dùng key mặc định và agent của bạn |
| `ssh_port` | integer | mặc định của ssh (22) | 1–65535. Thêm `-p <port>` |
| `dir` | string | `"~/regional-insurance-db"` | Đường dẫn checkout trên machine đó; `build.sh` tự tạo. Không có dấu cách hay ký tự shell |

Mọi lệnh gọi SSH đều đi qua một helper (`ssh_to` trong `scripts/ridb.sh`) với
`-o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=10 -o ServerAliveCountMax=3`, cộng
thêm key và port ở trên. Không có gì phụ thuộc vào `~/.ssh/config`. `RIDB_SSH_NO_CONFIG=1` thêm
`-F /dev/null` để chứng minh điều đó.

**`ssh = "local"` nghĩa là gì.** Nó đánh dấu machine mà bạn chạy `build.sh`: lệnh cho machine đó
chạy trực tiếp, không qua SSH. Một machine ở xa đọc bản config đã sync sẽ hiểu `"local"` là `host`
trần. Vì vậy `make stop STATION=north` gõ trên machine B (north nằm trên A) sẽ thử SSH tới A bằng
key của chính B và thường fail kèm một thông báo rõ ràng. Hãy chạy lệnh station từ control device
hoặc trên chính machine của station đó.

### 5.3 Placement

Placement được suy ra từ k, theo thứ tự trong file, trừ khi `[placement]` override:

| k | Machine 1 | Machine 2 | Machine 3 | Machine 4 |
|---|---|---|---|---|
| 2 | `central`, `north`, `reference`, entry UI, dashboard | `south` | | |
| 3 | `central`, `reference`, entry UI, dashboard | `north` | `south` | |
| ≥ 4 | `central`, entry UI, dashboard | `north` | `south` | `reference` |

Machine thứ năm trở đi không chạy gì; `make describe` cảnh báo `machine E hosts nothing`.

`[placement]` (tuỳ chọn) có các key `central`, `north`, `south` và `reference`, mỗi key là một tên
machine. Ba station phải trải trên ít nhất hai machine. Entry UI và dashboard luôn chạy trên machine
của central.

### 5.4 `[ports]` (tuỳ chọn)

Các port trên host mà service publish. Bên trong container PostgreSQL listen ở 5432.

| Key | Mặc định |
|---|---|
| `central` | 5433 |
| `north` | 5434 |
| `south` | 5435 |
| `reference` | 5436 |
| `entry` | 8001 |
| `dash` | 8002 |

Integer 1024–65535. Hai service trên cùng một machine không được dùng chung port; các UI được tính
là nằm trên machine của central. Cùng một port trên các machine khác nhau thì không sao. Nếu một
chương trình khác đang giữ port, preflight sẽ báo: hãy đổi port ở đây.

### 5.5 Ví dụ: k = 2 (`config/deploy.k2.example.toml`)

File chứa đúng các setting này, cộng thêm các comment giải thích.

```toml
[project]
size = "lab"            # mini | lab
delay_ms = 30
fdw_fetch_size = 1000

[machines.A]            # central + north + reference + entry UI + dashboard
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

### 5.6 Ví dụ: k = 3 (`config/deploy.k3.example.toml`)

File chứa đúng các setting này, cộng thêm một phần comment ở đầu.

```toml
[project]
size = "lab"

[machines.A]            # central + reference + entry UI + dashboard
host = "192.168.1.10"
ssh  = "local"

[machines.B]            # north
host          = "192.168.1.11"
ssh           = "user@192.168.1.11"
identity_file = "~/.ssh/id_ed25519"
dir           = "~/regional-insurance-db"

[machines.C]            # south
host          = "192.168.1.12"
ssh           = "user@192.168.1.12"
identity_file = "~/.ssh/id_ed25519"
ssh_port      = 22
dir           = "~/regional-insurance-db"
```

Các section tuỳ chọn, dùng được cho cả hai layout:

```toml
[placement]
reference = "B"         # move the reference to machine B

[ports]
central = 15433         # if 5433 is taken on central's machine
```

### 5.7 Các file và biến khác

| Tên | Ý nghĩa |
|---|---|
| `.env` | `PGPASSWORD=…`, một password cho cả bốn database. Không commit. `build.sh` tạo nó từ `.env.example` nếu chưa có, và sync copy nó sang các machine khác. PostgreSQL chỉ áp dụng password khi volume được tạo lần đầu, nên hãy đổi trước lần build đầu, hoặc build lại với `--reset` |
| `DEPLOY=<file>` | Config cho mọi make target (mặc định `deploy.toml`) |
| `SIZE=mini\|lab` | Dataset cho `make data`, `load`, `loaded` (mặc định `project.size`) |
| `PGPASSWORD` | Override `.env` cho `scripts/ridb.sh`, `ridb/config.py` và các container mới. `scripts/outage_test.sh` chỉ đọc `.env` |
| `.deploy/` | Được sinh ra, không commit: `<machine>.env` cho Compose, `self` (tên machine của checkout này, do sync ghi), `entry-mirror-queue.json` (hàng đợi replay của entry UI) |

---

## 6. Tham chiếu lệnh

"Chạy trên" cho biết việc thực sự diễn ra ở đâu. Một target gõ trên machine khác sẽ tự forward qua
SSH tới đúng machine, dựa theo config.

### 6.1 `build.sh`

```
./build.sh <config.toml> [--size mini|lab] [--skip-sync] [--reset]
```

| Tham số | Tác dụng |
|---|---|
| `<config.toml>` | Bắt buộc. Được copy sang mọi machine khác thành `deploy.toml` |
| `--size mini\|lab` | Dataset cho lần chạy này; override `project.size` |
| `--skip-sync` | Bỏ qua bước 3; các machine khác giữ bản copy hiện có |
| `--reset` | Xoá container và data volume của mọi station trước, nên dữ liệu được generate và load lại. Không hỏi gì |

| Bước | Làm gì |
|---|---|
| 1/6 resolve | Validate config, in placement, cách SSH, dataset và control device. Exit 2 khi có lỗi |
| 2/6 preflight | Với từng machine: SSH ở batch mode, `docker`, `docker compose`, `make`, `python3` ≥ 3.8, `tar`, port còn trống hoặc thuộc container `ridb-*` |
| 3/6 sync | `tar` qua SSH tới mọi machine không phải device này. Mỗi mục cấp cao nhất trong archive thay thế mục tương ứng ở xa, nên file cũ bên trong `ridb/`, `scripts/`, … biến mất. `data/`, `results/`, `.deploy/` và `deploy.toml` ở xa được giữ nguyên; sau đó config được ghi thành `deploy.toml` và tên machine vào `.deploy/self` |
| 4/6 start | `make up MACHINE=<m>` trên từng machine (với `--reset`: chạy `reset` trước), chờ một `SELECT 1` thật trên địa chỉ LAN của từng station (tối đa 120 s), rồi `make ping` và `make probe` |
| 5/6 data, load, link, check | Trên machine của central. Nếu `make loaded` báo đã có một lần load đầy đủ đúng size (và không có `--reset`): bỏ qua data và load, giữ dữ liệu; nếu chỉ thiếu `data/<size>/` thì chạy `make data` nhưng vẫn bỏ qua load; nếu không đọc được stamp thì dừng. Ngược lại `make data`, `make load`. Sau đó luôn chạy `make link` và `make check` |
| 6/6 entry UI, dashboard | `make entry`, `make dash`, rồi in bản đồ station và cả hai URL |

Exit code: 0 khi thành công; 2 khi tham số sai hoặc config lỗi; khác 0 khi một bước fail (bước fail
đầu tiên dừng cả quá trình build).

### 6.2 Make target

`DEPLOY=<file>` chọn config khác cho bất kỳ target nào. `make help` in ra danh sách.

| Target | Làm gì | Chạy trên | Thay đổi dữ liệu |
|---|---|---|---|
| `make all` | `./build.sh $(DEPLOY)` | Control device | Chỉ load khi chưa có lần load đầy đủ đúng size |
| `make up [MACHINE=X]` | Build image (có cache), start các service đặt trên X, chờ `SELECT 1`. Mặc định: machine của device này | Machine X | Không |
| `make down [MACHINE=X]` | Stop và xoá container, giữ volume; gỡ delay trước. Mặc định: mọi machine | Từng machine | Không |
| `make reset [MACHINE=X]` | Như `down`, và **xoá data volume** | Từng machine | **Có, xoá toàn bộ dữ liệu** |
| `make stop STATION=s` | Stop một trong `central`, `north`, `south`, `reference` (D8) | Machine của station | Không |
| `make start STATION=s` | Start lại, chờ `SELECT 1` | Machine của station | Không |
| `make ps [MACHINE=X]` | `docker compose ps` theo từng machine, gồm cả container của UI | Từng machine | Không |
| `make ping` | `SELECT 1` tới địa chỉ LAN của từng station, từ host của central, từ bên trong central và từ tools container | Machine của central | Không |
| `make probe` | Check transport: bảng `ridb_probe.whoami` trên north và south, server `probe_north`/`probe_south` trên central, mỗi bên một dòng qua FDW | Machine của central | Chỉ các object `ridb_probe` |
| `make describe` | Resolve và in placement và cách SSH | Tại chỗ | Không |
| `make sync MACHINE=X` | Copy checkout này và config sang X | Control device | Thay code và `deploy.toml` trên X; giữ `data/`, `results/` của X |
| `make data [SIZE=…]` | Chạy generator của giảng viên, không sửa đổi (có check SHA-256), trong tools container → `data/<size>/` | Machine của central | Ghi lại `data/<size>/` |
| `make load [SIZE=…]` | Chia CSV thành fragment, build lại reference và ba station từ trạng thái rỗng, in số dòng cạnh `summary.json` | Machine của central | **Có, luôn load lại từ trạng thái rỗng** |
| `make loaded [SIZE=…]` | Exit 0 nếu cả bốn database mang cùng một load stamp của size đó và có `data/<size>/`; ngược lại in lý do (`build.sh` dùng) | Machine của central | Không |
| `make link` | FDW server, foreign schema `north`/`south`, các region `CHECK` khai báo, view `all_<table>` trên central. Idempotent | Machine của central | Tạo lại các object của coordinator |
| `make check [GROUP=name]` | Mục 9. Exit khác 0 khi có bất kỳ lỗi nào | Machine của central | Không |
| `make query Q=…` | Chạy Q1–Q5 và so với reference (mục 8) | Machine của central | Không |
| `make delay-on` / `make delay-off` | Thêm hoặc gỡ delay `tc netem` bên trong central container (mục 10) | Machine của central | Không |
| `make delay-status` | Trạng thái delay, cấu hình `tc` và một probe đo round trip | Machine của central | Không |
| `make bench` | Mục 10: ghi `results/` | Machine của central | Ghi `results/` |
| `make entry` / `make dash` | Tạo lại container entry UI / dashboard, chờ `/healthz` | Machine của central | Entry UI insert dòng khi được dùng |
| `make help` | In danh sách target | Tại chỗ | Không |

`make implemented T=<target>` là target nội bộ: `build.sh` dùng nó để chỉ chạy các target đã có.

### 6.3 Helper và test

| Lệnh | Mục đích |
|---|---|
| `scripts/ridb.sh help` | Liệt kê mọi lệnh helper |
| `scripts/ridb.sh sql <station> [psql args]` | `psql` tới địa chỉ LAN của một station, ví dụ `scripts/ridb.sh sql north -c "SELECT count(*) FROM claim"`. Không có `-c`/`-f` thì nó đọc SQL từ stdin (pipe, here-document hoặc gõ tay); có thì nó không đụng tới stdin, nên các dòng paste phía sau trong terminal không bị mất |
| `scripts/ridb.sh tools <cmd…>` | Chạy một lệnh trong tools container trên machine này |
| `scripts/ridb.sh on <machine> <cmd…>`, `on-central <cmd…>` | Chạy một lệnh trong checkout của một machine, tại chỗ hoặc qua SSH |
| `scripts/ridb.sh preflight <machine>` | Chỉ chạy phần preflight |
| `python3 scripts/demo.py d7\|d8\|kinds\|rollback\|refdown` | Script demo chạy qua HTTP API của entry UI, có bấm giờ theo dashboard (mục 12). Python ≥ 3.8, thư viện chuẩn |
| `scripts/outage_test.sh [north\|south]` | Trên machine của central: một session mở sẵn query qua FDW, stop station (query fail), start lại (query chạy lại được mà không cần link lại) |
| `bash tests/t2_negative.sh` | Trên machine của central: các câu lệnh mà station phải từ chối, các thay đổi trái phép mà `make check` phải phát hiện; kết thúc bằng `NEGATIVE TESTS PASSED` |
| `bash scripts/setup_conda_env.sh [env-name]` | Tạo hoặc update conda environment của control device (python 3.10 + make), self-check, liệt kê các yêu cầu hệ thống (mục 3) |
| `bash tests/config/run.sh [python]` | Resolve mọi config trong `tests/config/`: mong đợi `exit=2` cho 19 file `bad_*` và `exit=0` cho 9 file `ok_*`. Bản thân script luôn exit 0 |

---

## 7. Dữ liệu

- **Generator.** `datagen/de05_insurance/generate.py`, file của giảng viên, commit nguyên trạng,
  SHA-256 `88e5aa32fba2d9a0a09d0b8f059d59ff9d8962fc56ef04e222c9675363c1fd77`. `make data` check
  hash này trước khi chạy. Seed **846051** cố định bên trong file, nên lần chạy nào cũng ra cùng
  dữ liệu. Nó cần Python ≥ 3.11, nên chạy trong tools container.
- **Output.** `data/<size>/<table>.csv` (có dòng header) và `summary.json` với số dòng theo bảng,
  theo vùng, số claim khác vùng và theo loại claim. `data/` không được commit.

| Size | `plan` | `office` | `policyholder` | `policy` | `claim` | Dùng cho |
|---|---:|---:|---:|---:|---:|---|
| `mini` | 6 | 6 | 12 | 24 | 36 | Xem bằng mắt, test nhanh |
| `lab` | 25 | 30 | 20.000 | 40.000 | 60.000 | Đo đạc và demo |

Tham số của generator: holder theo vùng north 40 %, central 17 %, south 43 %; loại claim motor
45 %, health 35 %, property 20 %; 7 % claim nộp ở văn phòng vùng khác; ngày claim từ 2025-01-01
đến 2026-06-30; ngày bắt đầu policy từ 2024-01-01 đến 2026-03-31.

**Load (`make load`).**

1. Chia các CSV theo chuỗi cha (holder → policy → claim → các dòng chi tiết) vào
   `data/<size>/fragments/<station>/`. Một vùng lạ hoặc một dòng cha bị thiếu sẽ dừng việc load
   trước khi đụng tới database nào.
2. Build lại từng database từ trạng thái rỗng trong một transaction: drop mười bảng, áp
   `sql/schema_central.sql`; trên station thì thêm `sql/station_constraints.sql` (trước khi có
   dòng nào, nên mọi dòng đều được validate). Sau đó `COPY … WITH (FORMAT csv, HEADER true)`:
   reference nhận các CSV gốc, mỗi station nhận cả hai catalog và các fragment của nó. Tiếp theo
   station nhận các key sequence (`sql/station_sequences.sql`). `ANALYZE`.
3. Đánh dấu (stamp) từng database (`COMMENT ON DATABASE`: size, load id, thời gian) trong cùng
   transaction.
4. Đếm mọi bảng trên mọi database và in cạnh `summary.json`; exit 1 khi có bất kỳ sai lệch nào.

Kết quả lab: `policyholder` 7.934 / 3.389 / 8.677 (north / central / south) = 20.000;
`claim` 23.796 / 10.311 / 25.893 = 60.000; claim khác vùng 1.695 + 714 + 1.855 = 4.264, đúng
như `summary.json`. Load `lab` mất khoảng 5 s.

**Đối chiếu với `summary.json`.** `make load` so sánh số dòng lúc load. Nhóm "Baseline counts"
của `make check` so sánh lại vào bất kỳ lúc nào sau đó, chỉ đếm các dòng có ID của generator (tới
key lớn nhất của generator), nên vẫn chính xác sau khi entry UI insert thêm dòng.

---

## 8. Query Q1–Q5

**Quy ước của nhóm cho "năm 2025".** Đề bài không định nghĩa điều này. Chúng tôi dùng: một policy
thuộc năm 2025 nếu `start_date` nằm trong [2025-01-01, 2026-01-01); một claim nếu `claim_date`
nằm trong khoảng đó. Cùng một định nghĩa được dùng cho reference và cho các query phân tán.

| Query | Định nghĩa | Chạy trên |
|---|---|---|
| Q1 | Tổng `premium` theo plan cho holder vùng `north`, các policy bắt đầu trong năm 2025 | Trực tiếp trên `north`, không có `Foreign Scan`. `ON=central` chạy một phiên bản trên coordinator để so sánh |
| Q2 | Theo vùng của holder: `amount` của claim approved trong 2025 chia cho `premium` của các policy bắt đầu trong 2025; hai tổng được tính riêng rồi join; NULL nếu tổng premium bằng 0 | `central`, qua `all_*` (đụng tới cả ba station) |
| Q3 | Các claim nộp ở một văn phòng miền Nam trong một tháng, kèm `home_region` của holder và cờ `cross_region` | `central` (đụng tới cả ba station) |
| Q4 | Claim health có `days_inpatient ≥ 5` và tổng `items[].cost` trên 20.000.000 VND, từ `jsonb`. Điều kiện số ngày được viết thành `detail @@ '$.days_inpatient >= 5'` để `postgres_fdw` có thể pushdown | `central` |
| Q5 | Cùng kết quả đó, từ `claim_health` và `claim_health_item` | `central` |

Mỗi query là một SQL template trong `sql/queries/`, được render với tên bảng trần (reference, Q1
trên north) hoặc với `all_<table>` (coordinator), nên hai phiên bản không thể lệch nhau.

**Tham số Q3.** Một quy tắc cố định trên các dòng của generator: văn phòng miền Nam và tháng có
nhiều claim khác vùng nhất; hoà thì chọn `office_id` nhỏ nhất, rồi tới tháng sớm nhất. Trên lab:
văn phòng 27 (Văn phòng Miền Nam 9), 2025-01, 135 claim, 14 claim khác vùng
(`results/q3_params.json`). Override bằng `OFFICE=<id> MONTH=YYYY-MM`.

**Chạy một query.**

```sh
make query Q=1 EXPLAIN=1     # Q1 on north with its plan: "stations touched: north; Foreign Scan nodes: 0"
make query Q=2
make query Q=3 EXPLAIN=1     # also shows, per row, the station that stores the claim
make query Q=4,5             # both, plus "Q4 claim IDs = Q5 claim IDs: YES (3690 vs 3690)"
make query Q=all
make query Q=3 OFFICE=20 MONTH=2025-06     # another southern office and month
make query Q=1 ON=central     # the coordinator version of Q1, for comparison
```

Tuỳ chọn: `ON=<station>` (chạy ở chỗ khác, kể cả `reference`), `EXPLAIN=1`, `ANALYZE=1`, `SQL=1`
(in SQL đã render). Mỗi lần chạy đều đọc cùng template đó từ reference và in
`reference: IDENTICAL (…)` hoặc các dòng khác nhau; exit code khác 0 khi có khác biệt hoặc lỗi.

Kết quả trên lab: Q1 25 dòng; Q2 3 dòng (claim ratio central 10,179222, north 9,652535, south
9,806620); Q3 135 dòng; Q4 và Q5 mỗi query 3.690 dòng, với claim ID giống hệt nhau.

---

## 9. Verify (`make check`)

Chạy từ tools container trên machine của central. Mỗi database được đọc trên địa chỉ LAN của chính
nó. Exit 0 chỉ khi mọi check đều pass. Nhóm "Reachability" luôn chạy đầu tiên; nếu một database
hoặc một foreign server không trả lời, lần chạy dừng ở đó với `check FAILED: not every database is
reachable`. `GROUP=<name>` chỉ chạy một nhóm. Trên lab mất khoảng 7 s.

| Nhóm | Số check | Chứng minh điều gì |
|---|---:|---|
| Reachability | 6 | Bốn database trả lời; central tới được north và south qua `postgres_fdw` |
| Load stamp | 2 | Cả bốn database mang cùng một lần load; có `summary.json` của size đó |
| Schema and constraints | 15 | Đúng mười bảng với kiểu cột như reference; 10 primary key và 9 foreign key của schema trên mọi database; các fragment `CHECK` có mặt và đã được validate; có key sequence; JSONB `CHECK` giống hệt nhau trên ba station |
| Completeness and reconstruction | 8 | Với mỗi bảng được fragment, `all_<table>` bằng reference xét như multiset của toàn bộ dòng (md5 của từng dòng) |
| Disjointness | 8 | Không có giá trị primary key nào nằm ở hai fragment |
| Placement | 6 | Mọi holder nằm trên station của vùng mình; mọi dòng policy, claim và chi tiết có dòng cha trên cùng station |
| Global PK and FK | 17 | Mọi primary key là duy nhất trong toàn hệ thống; mọi foreign key resolve được qua `all_*` và các catalog |
| Catalog replicas | 6 | `plan` và `office` trên mọi station bằng reference |
| JSONB consistency | 18 | Trên từng station: có đúng dòng subtype khớp với `claim_type`; các trường scalar khớp nhau; `parts[]` = `claim_motor_part`; `items[]` = `claim_health_item` |
| Baseline counts | 14 | Các dòng của generator khớp `summary.json` theo bảng, theo vùng, khác vùng và theo loại claim |
| Sequences | 12 | Sequence của mỗi station dùng bước 3, đúng số dư của nó, và bắt đầu trên giá trị lớn nhất của generator |
| Queries | 15 | Q1 trên north = reference và không có `Foreign Scan`; Q1–Q5 trên central = reference; ID của Q4 = ID của Q5; các tổng của Q2 so với một query độc lập và với tổng trên từng station; mỗi dòng Q3 được lưu trên đúng một station, một số nằm ngoài south |
| **Tổng** | **127** | |

Vì entry UI replay mọi write đã commit sang reference, `make check` vẫn chính xác sau khi insert
thêm dòng (đã verify sau D7 và D8: 127 pass). `bash tests/t2_negative.sh` cho thấy chiều ngược
lại: holder sai vùng, dòng mồ côi, từng loại JSONB không hợp lệ và key trùng đều bị constraint từ
chối, còn các thay đổi trái phép thì bị `make check` báo ra.

---

## 10. Đo đạc (`make bench`) và delay 30 ms

**Phương pháp** (mục 6 của plan, theo quy định của đề bài). Trình tự: tắt delay, đo; bật delay, đo;
tắt delay. Mỗi cặp (query, station client) mở một connection mới và chạy 5 lần; bỏ lần đầu; báo
median của lần 2–5. Thời gian là wall time phía client của execute + fetch, đo từ tools container
trên machine của central. Nếu lần chạy fail hoặc bị ngắt, delay được tắt và các file đã publish giữ
nguyên (kết quả được stage trong `results/.bench/`). Một lần chạy trên lab mất khoảng 75 s.

| Output | Nội dung |
|---|---|
| `results/results.csv` | 16 dòng: Q1@north, Q1@central, Q2–Q5@central và hai FDW probe, mỗi cái có và không có delay; năm thời gian thô, median, số dòng, tham số, `fdw_fetch_size`, load id |
| `results/explain/` | 18 file: `EXPLAIN (VERBOSE)` của Q1 trên north và Q1–Q5 trên central, và `EXPLAIN (ANALYZE, VERBOSE)` của từng cái khi tắt và bật delay |
| `results/metrics.json` | N1 số dòng của fragment, N2 các station bị đụng tới và remote SQL của từng query, N3 mức tăng và ước lượng round trip, N4 tỉ lệ khác vùng và dự đoán cho 30 %, N5 kích thước `jsonb` so với dạng quan hệ, có và không có GIN |
| `results/q3_params.json` | Văn phòng và tháng của Q3 |
| `results/delay-probe-off.txt`, `results/delay-probe-on.txt` | Probe của `make delay-status` ở từng chế độ |

Median đã đo (lab, k = 2, `results/results.csv`):

| Query @ client | Tắt delay (ms) | Bật delay (ms) | Mức tăng / 30 ms | Ước lượng số round trip tới south |
|---|---:|---:|---:|---:|
| Q1 @ north | 6,6 | 6,4 | 0,0 | 0 |
| Q1 @ central | 71,7 | 447,5 | 12,5 | 12 |
| Q2 @ central | 581,8 | 2.666,7 | 69,5 | 69 |
| Q3 @ central | 124,5 | 1.203,4 | 36,0 | 36 |
| Q4 @ central | 144,7 | 380,9 | 7,9 | 8 |
| Q5 @ central | 120,2 | 1.147,4 | 34,2 | 33 |

Mức tăng bằng một lần delay cho mỗi round trip tới station nằm trên machine khác. Phần giải thích,
cùng với N1, N2, N4 và N5, nằm trong [docs/RESULTS_NOTES.md](docs/RESULTS_NOTES.md).

**Delay hoạt động thế nào.** `make delay-on` cài, **bên trong central container**, một qdisc `prio`
mà band thứ tư có `netem delay <delay_ms>ms`, cộng thêm một filter `u32` chỉ đưa vào band đó các
packet có đích là host của station nằm trên machine khác (k = 2: machine B; k = 3: machine B và
C). Station image có sẵn `iproute2`, và container có `NET_ADMIN`.

| Bị delay | Không bị delay |
|---|---|
| Packet từ coordinator (`postgres_fdw` của central) tới các station trên machine khác. Một chiều, nên mỗi round trip request/response tăng thêm `delay_ms` | Central tới một station trên chính machine của nó (`north` khi k = 2) |
| | Q1, chạy trên `north` từ tools container, không phải từ central |
| | Mọi thứ bên ngoài central container: SSH, traffic của host, các write của entry UI và các read của dashboard (chúng có container riêng) |

Đo bằng `make delay-status` (`results/delay-probe-on.txt`): một `SELECT 1` trực tiếp từ central
container tới south mất 30,5 ms, cùng lệnh đó từ host của machine A mất 0,5 ms; FDW probe đơn giản
tới south mất 152,8 ms (5 round trip). `make delay-off` gỡ qdisc và cho biết trước đó có qdisc hay
không; `make down` và `make bench` cũng gỡ nó. Tác dụng phụ: reply từ central tới một client trên
machine B cũng sẽ bị delay; không có thành phần nào của project tạo kết nối như vậy.

---

## 11. Entry UI và dashboard

Cả hai chạy trong tools image trên machine của central. `make entry` / `make dash` tạo lại
container (để chạy code hiện tại) và chờ tới khi `http://<central host>:<port>/healthz` trả lời.

### Web app — `http://<central host>:8002/`

Một web app trên port của dashboard. Mọi trang có cùng một navigation dọc ở bên trái; entry service
ở port 8001 vẫn là một service riêng với cùng JSON API và trang riêng của nó.

| Navigation | Địa chỉ | Là gì |
|---|---|---|
| Operate → Monitoring | `http://<central host>:8002/` | Trạng thái chung, tile của từng station, fragment so với reference, event log |
| Operate → New contract | `http://<central host>:8002/entry` | Thêm record: một contract, một claim, N random claim, single row. Kết quả hiện đường đi của record và "Find it" |
| Operate → Records | `http://<central host>:8002/records` | Search khách hàng, mở contract và claim của một khách hàng, browse bảng bất kỳ của database bất kỳ (read-only) |
| Analyse → Queries | `http://<central host>:8002/query` | Q1–Q5, retrieval graph, plan (phần thêm) |
| Analyse → Figures | `http://<central host>:8002/figures` | N1–N5 (phần thêm) |

- **Browser chỉ cần một port.** Trang New contract gọi `/entry/api/<name>` trên port 8002. Web app
  chuyển từng call sang entry service và trả về đúng câu trả lời và status code của nó. Bước này
  dùng Compose network `apps` mà hai app container dùng chung trên machine của central
  (`http://entry:8001`); các database vẫn chỉ được truy cập qua `<địa chỉ LAN>:<published port>`.
  Nếu entry service bị stop, trang báo ngay trong vài giây (HTTP 502 từ pass-through) và tự hồi
  phục khi đã chạy `make entry`.
- **Sidebar.** Kéo (drag) cạnh phải để resize (184–420 px), hoặc focus vào cạnh đó rồi dùng phím
  mũi tên, Home, End; Enter hoặc nút ở dưới cùng để collapse thành icon. Double-click để reset.
  Độ rộng và trạng thái collapse được lưu trong browser (`localStorage`) và được áp dụng trước khi
  trang được vẽ. Dưới 900 px, navigation thành một thanh ở trên. Sidebar cũng liệt kê bốn database
  cùng trạng thái, đọc từ `/api/state` mỗi 2 s.
- **Theme.** Atom One Light (mặc định), Atom One Dark và Classic, chọn trong sidebar và lưu trong
  browser. Mọi màu của các trang là một CSS variable, định nghĩa một lần cho mỗi theme trong
  `ridb/shell.py` (`THEMES`). Để thêm một theme, thêm một entry ở đó rồi chạy
  `python3 scripts/theme_check.py`: nó đo WCAG contrast của mọi cặp chữ/nền (4.5:1 cho chữ, 3:1
  cho viền control và focus ring) và check bốn màu station còn phân biệt được. Vài màu của palette
  Atom được làm đậm hơn cho chữ để đạt 4.5:1.
- **Đồng hồ.** Mọi thời điểm app hiển thị là ngày và giờ theo **UTC+7**, bất kể timezone của
  container (UTC) hay của browser: event log, đồng hồ "updated", giờ của kết quả, sidebar.
  `/api/state` giữ các trường `time` và thêm `at` (`2026-12-26 21:04:17`) và `tz`.
- **Icon.** Một cái khiên với ba node nối nhau, node lớn hơn là central; inline SVG, cũng là icon
  của tab browser. Không trang nào load gì từ ngoài LAN.
- Setting của browser gắn với từng địa chỉ và port, nên trang ở port 8001 giữ theme và độ rộng
  sidebar riêng.

### Entry UI — `http://<central host>:8001/` (entry service; trong web app: New contract, `/entry`)

- **Form** (các tab của trang New contract; cùng trang đó được serve ở `:8001/`):
  - **Contract**: một business record, gồm khách hàng (họ tên, năm sinh, home region) và contract
    (plan, ngày, premium), hoặc contract cho một khách hàng có sẵn tìm theo tên. Một request,
    `POST /api/contract`. Entry service quyết định station từ `home_region` và insert dòng
    `policyholder` và dòng `policy` trong **một local transaction** trên station đó. Cả hai dòng
    đều nằm ở đó (policy được lưu cùng holder của nó), nên không có distributed transaction. Policy
    lỗi thì không để lại dòng khách hàng nào.
  - **Claim** trên một policy có sẵn, với các trường của loại đó. **Random claims** (N dòng).
    **Single rows · advanced**: chỉ holder và chỉ policy (`POST /api/holder`, `/api/policy`), và
    test hook `force_fail`.
  - Mọi form có **Fill with random data** (giá trị hợp lệ, mỗi lần bấm một khác; form contract có
    thể pin region, form claim có thể pin station của policy). Văn phòng của claim bắt đầu bằng
    văn phòng của Q3. Ngày claim mà form đề xuất luôn nằm trong thời hạn của policy: tháng của Q3
    (để một claim khác vùng mới hiện ra trong Q3) nếu policy bao trùm ngày đó, nếu không thì ngày
    hôm nay, nếu không nữa thì ngày đầu của policy; form nói rõ đã chọn ngày nào. Ngày tự gõ được
    giữ nguyên, kèm ghi chú nếu nằm ngoài thời hạn.
- **Kết quả của một write là đường đi của record:** form → entry service (quy tắc routing, ví dụ
  `home_region = south → station south`) → station (machine, địa chỉ) và transaction của nó
  **từng statement một** (`BEGIN`, duplicate check, `nextval`, từng `INSERT` với ✓ hoặc ✗ và lỗi
  nguyên văn của database, `COMMIT` hoặc `ROLLBACK`) → các dòng đã ghi (bảng, key, và
  `key mod 3`, cho thấy sequence của station nào tạo ra key) → reference mirror. Một write bị từ
  chối thì hiện đường đi dừng ở đâu. Bên dưới là **record như đang được lưu**, đọc lại từ station:
  từng bảng với các dòng của nó, và với claim thì document **jsonb** `detail` nằm cạnh các dòng
  **relational** (`claim_motor` + `claim_motor_part`, `claim_health` + `claim_health_item`,
  `claim_property`). Sau đó là **Find it**: key được tra trực tiếp trên north, central, south, qua
  central (ba nhánh của `all_<table>`, kèm `stored_on`) và trên reference, cùng câu SQL đã chạy:
  station sở hữu trả về dòng đó, mọi station khác trả về 0 dòng. Nút **Next: … →** nhảy sang form
  kế tiếp (holder → policy → claim) với key đã điền sẵn.
- **Một transaction, chứng minh bằng input thật.** Một health claim ghi cùng một item code hai lần
  không bị từ chối trước: header của claim, dòng `claim_health` và các item đầu được insert,
  primary key của `claim_health_item` từ chối item thứ hai, và cả transaction bị rollback
  (HTTP 422). Tab Claim có sẵn ví dụ này bằng một click, và kết quả có nút "remove the duplicate
  and send again". Part trùng của motor vẫn bị từ chối trước khi tới database (400).
- **Gửi lại đúng record đó thì bị từ chối (HTTP 409).** Một claim có cùng policy, ngày, loại, số
  tiền và detail với một claim đã lưu, hoặc một contract có cùng khách hàng (họ tên, năm sinh,
  region), plan và start date, sẽ không được ghi; câu trả lời nêu key đang có. Thứ tự các part
  hoặc item của claim không ảnh hưởng tới phép so sánh này. Phép check chạy bên
  trong transaction của station, sau một advisory lock, nên hai lần submit cùng lúc không thể cùng
  qua. Muốn cố ý lặp lại thì gửi kèm `allow_duplicate: 1` (nút hiện ra sau lỗi 409). Chỉ trùng họ
  tên, năm sinh và region thì không phải lỗi: form liệt kê các khách hàng đang có và cho chọn dùng
  một người trong đó hoặc tiếp tục với khách hàng mới. `POST /api/policy` và `/api/random` không
  bị check.
- **JSON API** (cùng quy tắc, được `scripts/demo.py` dùng): `POST /api/contract`, `/api/holder`,
  `/api/policy`, `/api/claim`, `/api/random`; `GET /api/catalog`, `/api/sample`,
  `/api/policy-info`, `/api/status`, `/api/config`, `/healthz`. HTTP 200 = đã ghi; 400/404 = không
  hợp lệ; 409 = gửi lại đúng record đó; 422 = database đã rollback; 503 = station không truy cập
  được. Mọi write trả về `steps`, các statement của transaction đó. Body phải là một JSON object
  (hoặc form field); JSON list hoặc string bị từ chối với 400. `/api/contract` nhận hoặc
  `holder_id` hoặc các trường khách hàng, không nhận cả hai (400). Thiếu `start_date` hoặc
  `claim_date` thì lấy ngày hôm nay theo UTC+7.
  ```bash
  curl -s -X POST http://<central host>:8001/api/contract -H 'Content-Type: application/json' \
    -d '{"full_name":"Trần Thị B","birth_year":1988,"home_region":"south","plan_code":"PL01","premium":4200000}'
  ```
- **Routing.** Holder đi tới station của `home_region` của nó. Policy hoặc claim đi tới station giữ
  dòng cha của nó, tìm bằng cách hỏi trực tiếp và song song cả ba station (connect timeout 2 s).
  Không station nào có dòng cha và mọi station đều chạy: 404. Không station nào đang chạy có dòng
  cha và có một station bị down: **từ chối (503)**, vì dòng cha có thể nằm ở đó.
- **Write.** Key lấy từ sequence của station (`nextval`). Một claim, JSON `detail` của nó, dòng
  subtype và các dòng con được tạo từ một input đã validate và được insert trong **một
  transaction** trên station sở hữu. Loại của claim phải khớp với line của plan của policy.
- **Thông báo kết quả:** station, machine và địa chỉ, các dòng đã ghi, và `CROSS-REGION` khi vùng
  của văn phòng khác vùng của holder.
- **Khi có lỗi.** Đích không truy cập được thì báo lỗi và **không redirect** sang station khác. Một
  lỗi ép buộc ở dòng chi tiết (`force_fail`) rollback toàn bộ claim; không để lại header nào. Nếu
  kết nối rớt đúng lúc COMMIT, UI báo committed, not committed hoặc unknown sau khi check key,
  và không bao giờ retry mù quáng.
- **Random N:** claim trên các policy có sẵn chọn ngẫu nhiên, station theo trọng số của generator
  (40/17/43 %), khoảng 7 % khác vùng (lần chạy D7: 11 trên 100). Các dòng dành cho station không
  truy cập được được báo là fail, mỗi station một dòng.
- **Replay sang reference.** Sau khi station commit, đúng các câu INSERT đó được replay sang
  reference. Nếu reference down, chúng xếp hàng trong `.deploy/entry-mirror-queue.json` (giữ lại
  qua các lần restart) và được replay theo thứ tự khi reference chạy lại.

### Dashboard — `http://<central host>:8002/`

- Mỗi station một poller thread và một cho reference, mỗi thread có **kết nối trực tiếp riêng** tới
  địa chỉ LAN (không qua `postgres_fdw`): connect timeout 1 s, statement timeout 1,5 s,
  `tcp_user_timeout` 1,5 s, poll mỗi 0,5 s. Một station chết không làm treo các station khác.
  Trang web fetch `/api/state` mỗi giây.
- **Dòng trạng thái** ở trên cùng: mọi database đều up và mọi bảng bằng reference, hoặc cái gì
  đang down, hoặc bảng nào khác.
- **Tile:** station, machine, địa chỉ, UP/DOWN (ghi bằng chữ, không chỉ bằng màu), thời gian trả
  lời, "up since", số dòng của cả mười bảng.
- **Summary:** theo từng bảng, tổng các fragment so với reference (`=`), hoặc từng replica so với
  reference. Khi một station down, tổng hiện là `incomplete`, không hiện con số. Ngay sau một write,
  một dòng có thể ở trạng thái `settling` tối đa 1,5 s trước khi bị báo là khác.
- **Event log:** dòng mới (từ thay đổi số dòng), mất kết nối, có lại kết nối, mỗi dòng có ngày và
  giờ theo UTC+7.

Đã đo (các lần chạy D7 và D8, k = 2): một dòng mới hiện trên tile của nó trong khoảng 0,5 s tính từ
lúc bắt đầu request, cộng thêm tối đa 1 s refresh trang. Một station bị stop chuyển đỏ 0,9 s sau khi
`make stop` bắt đầu và xanh lại 1,5 s sau khi `make start` bắt đầu.

### Records — `http://<central host>:8002/records` (phần thêm, ngoài yêu cầu của đề)

Read-only. Code: `ridb/records_app.py` (một Flask blueprint của web app) và
`ridb/records_page.html`.

- **Search khách hàng** theo họ tên, năm sinh và home region. Tên được so theo kiểu "contains",
  không phân biệt hoa thường và dấu tiếng Việt ở cả hai phía (`nguyen van` tìm ra "Nguyễn Văn An";
  đ = d). "All stations" hỏi trực tiếp và song song từng station và hiện câu trả lời của từng
  station; chọn một station thì khách hàng của vùng khác hiện `0 rows on <station>`. Kết quả có
  `stored_on` và machine. Mở một khách hàng thì thấy các contract và claim của từng contract kèm
  detail theo loại, tất cả đọc trên station sở hữu, cùng các link "New contract for this customer",
  "File a claim" và cùng "Find it".
- **Browse bảng:** một database (một station hoặc reference), một trong mười bảng, một category
  nếu bảng có (region, plan line, claim type, status), rồi số dòng và một trang dòng.
- **JSON API:** `GET /api/records/search`, `/customer`, `/browse`, `/find`, `/stored`,
  `/random-customer`, `/meta`, ví dụ
  `curl 'http://<central host>:8002/api/records/find?table=policyholder&key=20054&on=north'`.
- **An toàn:** chỉ các câu SELECT cố định có tham số (không có SQL tự do); request chọn database,
  bảng và category từ danh sách cố định; session read-only; connect timeout 2 s và statement
  timeout 5 s, nên một station bị stop cho thông báo rõ ràng sau khoảng 2 s trong khi các station
  khác vẫn trả lời.

### Query page — `http://<central host>:8002/query` (phần thêm, ngoài yêu cầu của đề)

Đề bài không yêu cầu trang này. Trang hiển thị trên browser những gì `make query` in ra terminal,
cộng thêm một hình cho thấy các dòng được lấy từ đâu. Trang được serve bởi dashboard container
(cùng port, không thêm container), nhưng code tách riêng (`ridb/query_app.py`, một Flask
blueprint, và `ridb/query_page.html`). Các poller của dashboard không dùng tới trang này. Nếu trang
load lỗi, dashboard vẫn chạy. Trang này nằm trong cùng shell và navigation với các trang khác.

- **Điều khiển:** Q1–Q5 (chỉ các query cố định, không nhập SQL tự do), nơi chạy (`central` =
  coordinator qua các view `all_*` và `postgres_fdw`; `north` / `south` = chỉ các bảng của chính
  station đó; mặc định giống `make query`), office và tháng cho Q3 (mặc định: rule Q3), "with
  EXPLAIN ANALYZE".
- **Kết quả:** số dòng và thời gian, `reference: IDENTICAL` / `DIFFERENT` (cùng phép so sánh với
  `make query`, từ `ridb/queries.py`), 50 dòng đầu, `stored_on` và số dòng theo storing station
  cho các query có `claim_id` (hỏi trực tiếp từng station), hoặc số dòng đọc từ mỗi station cho
  Q1/Q2. Với kết quả `DIFFERENT`, trang còn cho biết các dòng bị thiếu nằm ở station nào (Q3 trên
  south: thiếu 15 dòng, nằm trên north và central).
- **Retrieval graph (SVG):** client → station chạy query → mọi database, nhóm theo machine trong
  `deploy.toml`. Mỗi station được đọc hiện các scan (local hay Foreign Scan), số dòng đọc và WHERE
  được push down. Cạnh tới machine khác được đánh dấu là LAN hop, kèm trạng thái delay và số round
  trip ước tính (cùng cách ước tính với `make bench`, trong `queries.plan_summary`). Station không được đọc có
  màu xám, station down có màu đỏ kèm lỗi. Trạng thái delay được đo: một query `postgres_fdw` từ
  central tới mỗi station trên machine khác (off ≈ 20 ms, on ≈ 480 ms; ngưỡng 3 × `delay_ms`).
- **Plan tree:** `EXPLAIN (VERBOSE, FORMAT JSON)`, thêm ANALYZE khi được chọn. Mỗi lá (scan) được tô
  màu theo station mà nó đọc, kèm relation, số dòng, WHERE được push down và Remote SQL. Số Foreign
  Scan trùng với `make query Q=n EXPLAIN=1`.
- **Raw rows received from each database:** mỗi scan của plan là một phần; khi mở ra, trang chạy
  lại Remote SQL của scan đó trên station của nó (hoặc đọc bảng local với filter của plan) qua một
  kết nối read-only trực tiếp, rồi hiện số dòng, số dòng ANALYZE của plan bên cạnh, và 20 dòng đầu
  (tối đa 200) ở dạng raw text (`GET /api/query/raw?q=3&on=central&scan=0&limit=20`).
- **JSON API** để dùng với curl: `GET /api/query?q=3&on=central&analyze=1[&office=27&month=2025-01]`
  và `GET /api/query/meta`.
- **An toàn:** kết nối read-only (`default_transaction_read_only=on`), connect timeout 2 s,
  statement timeout 30 s. Khi south bị stop, Q2 trả về lỗi `postgres_fdw` sau khoảng 3 s. EXPLAIN
  ANALYZE được bỏ qua khi query fail. Không dùng tài nguyên bên ngoài (chạy được khi không có
  internet).

Có thể bookmark: `/query?q=1&on=north&run=1`, `/query?q=3&analyze=1&run=1`, `/query?q=3&on=south&run=1`.

Trang query còn có dải **demo guide** (mỗi bước D3–D6 một nút: nút đặt sẵn các control, chạy, và
đánh dấu kết quả có đúng như mong đợi không; D5 có phép kiểm tra "Q4 = Q5?" chạy phía server; D6
hiện trạng thái delay hiện tại và thời gian của mỗi lần chạy cạnh median không trễ đã lưu), và một
khối **raw `EXPLAIN (VERBOSE)` text** của plan (mở/đóng được), các dòng Foreign Scan và Remote SQL
được tô màu. **`/figures`** (cùng app, `ridb/figures_app.py`) có mỗi figure N1–N5 một card, gồm
câu chữ của đề, các con số và nguồn của chúng, được ghi rõ là "live, read now" (số dòng N1, plan
N2, dòng liên vùng N4, "measure now" của N3) hay "measured by make bench" (`results/*.json|csv`:
bảng N3, dự đoán 30 % của N4, dung lượng N5). Trang không bao giờ ghi vào `results/`.

---

## 12. Bản đồ demo D1–D8

Các lệnh đầy đủ kèm output mong đợi: [docs/RUNBOOK.md](docs/RUNBOOK.md). Note ngắn gồm lệnh terminal
và raw SQL của Q1–Q5: [docs/DEMO_NOTE.vi.md](docs/DEMO_NOTE.vi.md). Mọi lệnh chạy trên control
device (machine A). Một lượt chạy thử có bấm giờ toàn bộ lệnh D1–D8 mất 102,5 s thời gian chạy lệnh.

| Demo | Lệnh |
|---|---|
| D1 Build trên ≥ 2 machine | `make all` (sạch hoàn toàn: `./build.sh deploy.toml --reset`), `make ps`, dashboard |
| D2 Fragmentation và key | `make check` |
| D3 Q1, Q2 = reference; Q1 không có `Foreign Scan` | `make query Q=1 EXPLAIN=1`, `make query Q=2` |
| D4 Q3 và các station nó đụng tới | `make query Q=3 EXPLAIN=1`, và `make query Q=3 ON=south` (thiếu 14 dòng) |
| D5 Q4 = Q5 | `make query Q=4,5` |
| D6 Delay | `make delay-on`, `make query Q=1`, `Q=2`, `Q=3`, `make delay-off`; số liệu từ `make bench` |
| D7 Insert | Trang New contract bằng tay (contract → trace → Find it trên từng station), hoặc `python3 scripts/demo.py d7`; sau đó `make query Q=3`, `make check` |
| D8 Station bị down | `python3 scripts/demo.py d8 --station south`; trong lúc đó `make query Q=1` (chạy được), `make query Q=2` (fail) |

Với D8, stop `south` khi k = 2 (machine B) và khi k = 3 (machine C): `north` phải chạy để Q1 vẫn
chạy được.

---

## 13. Cấu trúc repository

```
.
├── README.md, README.vi.md          this file, English and Vietnamese
├── build.sh                         one-command build from a config (section 6.1)
├── Makefile                         make targets (section 6.2)
├── deploy.toml                      the group's test config (k = 2); replace with yours
├── environment.yml                  conda environment of the control device: python 3.10 + make (section 3)
├── config/
│   ├── deploy.k2.example.toml       example config, two machines
│   └── deploy.k3.example.toml       example config, three machines
├── .env.example                     template for .env (database password)
├── .gitignore                       ignores .env, .deploy/, data/, results/.bench/, caches
├── docker-compose.yml               one compose file for every machine; one network per service
├── docker/
│   ├── station.Dockerfile           ridb-station:18 = postgres:18 + iproute2 (tc)
│   └── tools.Dockerfile             ridb-tools:1 = python:3.12-slim + psycopg 3.2 + flask 3.1
├── sql/
│   ├── schema_central.sql           the ten tables of the centralized schema, PKs and FKs
│   ├── station_constraints.sql      fragment CHECKs (region, NOT NULL parents, JSONB shape)
│   ├── station_sequences.sql        per-station key sequences, INCREMENT 3
│   └── queries/q1.sql … q5.sql      the five query templates
├── ridb/
│   ├── config.py                    config resolver and validator (host and container)
│   ├── db.py                        connections, sizes, generator maxima
│   ├── data.py                      make data: run the generator, check its SHA-256
│   ├── load.py                      make load: split into fragments, rebuild the 4 databases
│   ├── loaded.py                    make loaded: is a complete load in place?
│   ├── link.py                      make link: FDW servers, foreign schemas, all_* views
│   ├── check.py                     make check: runs the groups in ridb/checks/
│   ├── checks/core.py               check groups for data, keys, replicas, JSONB, sequences
│   ├── checks/queries.py            check group "Queries"
│   ├── checks/__init__.py           group registry
│   ├── queries.py                   query templates, Q3 rule, EXPLAIN summary
│   ├── query.py                     make query
│   ├── bench.py                     make bench: timings, EXPLAIN files, N1–N5
│   ├── entry.py                     entry UI core: validation, routing, writes, replay
│   ├── entry_app.py                 entry service (Flask): JSON API and its own page, port 8001
│   ├── entry_page.html              the New contract page (served at /entry by the web app, at / by the entry service)
│   ├── dash_app.py                  the web app (Flask), port 8002: Monitoring, /entry, pass-through to the entry service
│   ├── shell.py                     shared shell of every page: navigation, THEMES, icon, UTC+7 clock, "Find it"
│   ├── clock.py                     the one clock the app shows: date and time in UTC+7
│   ├── records_app.py               Records at /records: search, drill-down, browse, find a row (read-only, extra)
│   ├── records_page.html            its HTML/JS
│   ├── query_app.py                 query page at /query on the dashboard port (extra)
│   ├── query_page.html              its HTML/JS (SVG graph, plan tree; no external resources)
│   ├── figures_app.py               figures N1-N5 view at /figures (extra; read-only)
│   ├── figures_page.html            its HTML/JS
│   ├── ping.py                      SELECT 1 to every station from the tools container
│   └── __init__.py                  package marker
├── scripts/
│   ├── ridb.sh                      host dispatcher: local or SSH, compose, delay, sync, preflight
│   ├── preflight.sh                 per-machine checks; runs locally or over SSH
│   ├── demo.py                      D7/D8 demo driver over the entry UI API
│   ├── setup_conda_env.sh           creates/updates that conda environment, self-check, prerequisites table
│   ├── theme_check.py               WCAG contrast of every theme in ridb/shell.py (run after adding a theme)
│   └── outage_test.sh               stop/start test on one open FDW session
├── tests/
│   ├── config/*.toml, run.sh        resolver tests: bad_* must fail, ok_* must resolve
│   └── t2_negative.sh               negative tests for constraints and make check
├── datagen/
│   ├── README.md                    instructor's notes on the generators (Vietnamese)
│   └── de05_insurance/generate.py   instructor's generator for Topic 5, never modified
├── docs/
│   ├── DESIGN_AND_PLAN.md, .vi.md   design and implementation plan
│   ├── RUNBOOK.md                   D1–D8 commands, expected output, recovery
│   ├── DEMO_NOTE.md, .vi.md         short demo note: terminal commands for D1–D8 and the raw SQL of Q1–Q5
│   └── RESULTS_NOTES.md             N1–N5 explained from results/
├── results/                         make bench output (committed): results.csv, metrics.json,
│                                    q3_params.json, delay-probe-*.txt, explain/
├── data/                            generated by make data (not committed)
└── .deploy/                         generated per machine (not committed)
```

---

## 14. Xử lý sự cố

Các vấn đề đã gặp khi build và test (task T1–T5), kèm cách sửa.

| Triệu chứng | Nguyên nhân | Cách sửa |
|---|---|---|
| `config error: …`, exit 2 ở bước 1 | Config không hợp lệ: host loopback hoặc trùng, key lạ, trùng port, các station nằm trên một machine, k < 2 | Đọc thông báo một dòng; nó nêu tên machine, key hoặc port |
| `cannot SSH to 'user@…' … in batch mode` | Chưa đăng nhập bằng key được, sai key, sai user hoặc sai `ssh_port` | Check `ssh`, `identity_file`, `ssh_port`; public key phải nằm trong `~/.ssh/authorized_keys` ở máy đích. Sai port thì fail sau khoảng 9 s (`ConnectTimeout=8`) |
| `identity_file … does not exist on this device` | Sai đường dẫn key trên control device, hoặc một machine ở xa thử forward lệnh tới machine thứ ba | Sửa đường dẫn, hoặc chạy lệnh từ control device |
| `the host key of … is not in ~/.ssh/known_hosts` | Lần kết nối đầu tiên từ device này | Đăng nhập bằng tay một lần để chấp nhận key, rồi chạy lại |
| `warning: machine B: ssh = '…' has no user@ and is not an address` | `ssh` có lẽ là alias trong `~/.ssh/config` | Dùng `ssh = "user@address"` và `identity_file` |
| `port N is already in use by another program` (hoặc `by container X (not ours)`) | Một service khác đang giữ port trên machine đó | Chọn port khác trong `[ports]` |
| `make ping` hiện `self(n/a)` cho central; kết nối từ bên trong central tới chính địa chỉ LAN của nó bị timeout | Mỗi service có Docker network riêng (cần thiết vì firewall của host drop traffic cùng network tới port đã publish); một container không tới được port đã publish của chính nó | Bình thường. Central đọc bảng của chính nó tại chỗ; tools container và container của UI tới được cả bốn database |
| Một query qua FDW chỉ fail sau khoảng 3–5 s khi một station bị stop | Host ở xa drop packet tới port đã đóng; thời gian fail bị chặn bởi `tcp_user_timeout` (3000 ms trên các FDW server), không phải bởi `connect_timeout` | Bình thường. Cùng session đó chạy lại được sau `make start`, không cần `make link` |
| `make stop STATION=north` trên machine B: `could not SSH from this device to machine A` | Chỉ control device có SSH key tới các machine khác | Chạy trên control device, hoặc trên chính machine của station |
| `check FAILED: not every database is reachable` | Một station hoặc reference đang bị stop | `make start STATION=<s>`, rồi `make check` |
| `the reference has no load stamp: run make load first` | Chưa load gì, hoặc volume đã bị xoá | `make load` và `make link`, hoặc `make all` |
| Q2/Q3 đột nhiên chậm | Delay vẫn đang bật | `make delay-off`; `make delay-status` hiện `delay: off` |
| `make ps` hiện một image ID (`sha256:…`) thay vì `ridb-station:18` | Image đã được build lại dưới một tên compose project khác trên machine đó, làm tag bị dời đi | `make up MACHINE=<m>`; container có thể bị tạo lại một lần, volume vẫn giữ dữ liệu |
| `<station> did not answer SELECT 1 on <host>:<port> within 120s` | Container không start được, hoặc địa chỉ LAN hay port không truy cập được từ machine đó | `make ps MACHINE=<m>`, `docker logs <container>`; check `host` và firewall |
| Một dòng summary của dashboard ở trạng thái `settling` trong chốc lát sau một write | Station được ghi trước, reference ngay sau đó; các poller lấy mẫu ở những thời điểm khác nhau | Bình thường trong tối đa 1,5 s; chỉ khác biệt kéo dài mới chuyển thành `differs` |
| Write khi reference bị stop báo `queued`; `make check` báo khác biệt | Việc replay chờ reference | `make start STATION=reference`; hàng đợi được xử lý hết trong vài giây, sau đó `make check` pass |
| `make entry`/`make dash` từng mất hơn 10 s | Python ở vai trò PID 1 bỏ qua SIGTERM, nên Docker chờ 10 s rồi mới kill | Đã sửa: các container của app dùng `init: true`; restart giờ mất khoảng 2 s |
| `scripts/ridb.sh: syntax error near unexpected token` trong một lệnh `make` dài | Script bị sửa trong lúc đang chạy (bash đọc script trong khi chạy) | Không sửa `scripts/ridb.sh` hay `Makefile` khi một target đang chạy; chạy lại target |
| Compose in một số dòng tiến trình hai lần, và `Container ridb-a-tools-run-… Creating/Created` mỗi lần chạy tools | Output của Compose v5 | Chỉ là hiển thị |

---

## 15. Giới hạn và các điểm chưa verify

- **k = 3 trên machine thật: chưa chạy.** Chỉ thiếu một machine thứ ba. Resolver, placement
  (A: central + reference + các UI, B: north, C: south), các đích của delay (B và C), môi trường
  Compose và service của từng machine đã được check với `config/deploy.k3.example.toml`.
- **Control device không phải một trong các machine** (ví dụ một laptop): code đã có nhưng chưa
  chạy. Mọi lần test đều dùng machine A làm control device.
- **bash 3.2** (mặc định trên macOS): các script phía host tránh tính năng của bash 4 qua việc đọc
  code, nhưng chỉ chạy trên bash 5. **Host macOS hoặc Windows** chưa thử; delay `tc netem` bên
  trong VM của Docker Desktop chưa test.
- **Nhánh host key của preflight** chưa được kích hoạt: các machine test đã biết key của nhau.
- **Lần build đầu hoàn toàn trống.** Lần chạy gate bắt đầu khi không còn container, volume hay
  image `ridb-*` nào trên cả hai machine, nhưng base image và build cache của Docker vẫn còn (chúng
  được dùng chung với người khác trên các server). Lần build đầu trên machine không có cache phải
  tải các image và package liệt kê ở mục 3.
- **Rút dây mạng.** D8 được test bằng `make stop`. Nếu rút dây machine B, tile chuyển đỏ sau TCP
  timeout (khoảng 1,5 s) cộng tối đa 1 s refresh trang, nên có thể quá 2 s.
- **COMMIT bị gián đoạn do mất kết nối** và hàng đợi replay qua một lần `make load` mới chỉ được
  đọc trong code, chưa được kích hoạt thật.
- **Năm 2025** trong Q1 và Q2 là quy ước của nhóm (mục 8), không phải của giảng viên.
- **`fdw_fetch_size`** mới chỉ đo ở 1000.
- Mạng lúc bảo vệ (firewall, Wi-Fi client isolation, hotspot dự phòng) chưa được test.

---

## 16. Sử dụng AI

Môn học yêu cầu công khai việc sử dụng AI. Nhóm đã dùng **Claude Code** (Anthropic, các model
Claude) để:

- soạn thảo thiết kế và implementation plan, cùng bản tiếng Việt;
- viết code, SQL, script và test trong repository này;
- chạy build, test và đo đạc trên hai machine của nhóm;
- viết tài liệu, gồm README này, runbook và phần ghi chú kết quả.

Công việc được chia thành các task. Mỗi task do một session Claude Code thực hiện và được một session
Claude Code QC khác, độc lập, check: session này chạy lại các test trên machine thật và cố tìm
cách làm hỏng kết quả. Các thành viên nhóm chịu trách nhiệm hiểu, verify và bảo vệ toàn bộ nội dung.

---

## 17. Nhóm và phân công

Nhóm tự điền.

| Thành viên | MSSV | Nhiệm vụ |
|---|---|---|
| | | |
| | | |
| | | |
