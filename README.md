# sqlipt (0.9 beta)

**sqlipt** là ngôn ngữ nhỏ để viết thao tác dữ liệu gọn theo tư duy lập trình (dòng như phần tử mảng, thao tác như gọi hàm), rồi dịch ra SQL cho SQLite.

> **Triết lý:** sqlipt **không thay thế SQL**. Bạn nên hiểu SQL để đọc được file `.sql` sinh ra.

> **Bản beta:** cú pháp có thể thay đổi. Hãy thử trên dữ liệu không quan trọng và sao lưu database trước khi chạy script sửa hoặc xoá dữ liệu.

## Cài đặt

Cần Python 3 và lệnh `sqlite3`. Cấu trúc dự án:

```
sqlipt/
├── pyproject.toml
├── README.md
└── sqlipt/          # mã nguồn
```

```bash
pip install -e .
```

Nếu gặp lỗi `Multiple top-level packages discovered`, thư mục gốc đang có nhiều package. Chuyển thư mục thừa ra ngoài, hoặc thêm vào `pyproject.toml`:

```toml
[tool.setuptools.packages.find]
include = ["sqlipt"]
```

## Bắt đầu nhanh

Tạo file `main.sqlipt`:

```text
table lop = int.id.prikey, char[64].name.notnull.unique
table hs =
  int.id.prikey,
  char[128].name.notnull,
  int.old.notnull,
  int.lop_id.notnull.fk(lop.id, on_delete = CASCADE)

lop.append('10A1')
hs.append('An', 15, 1)
hs.append('Bình', 17, 1)

.headers on
.mode box
hs.select([name, old]).where(old >= 15).orderby(old, desc)
```

```bash
# Chỉ dịch: tạo main.sql
sqlipt main.sqlipt

# Cấu hình lệnh chạy database (một lần)
sqlipt --setsqlpath "sqlite3 -bail <<database>>.db < <<file>>"

# Dịch và chạy
sqlipt --run main.sqlipt
```

- `<<database>>` là tên file nguồn (`main`), database được tạo ở thư mục hiện tại.
- `<<file>>` là file `.sql` sinh ra.
- `-bail` làm SQLite dừng ngay khi gặp lỗi.

## Cú pháp

Mỗi câu lệnh nằm trên một dòng, hoặc ngăn cách bằng `;`. Câu lệnh được viết tiếp xuống dòng khi đang ở trong `()` / `[]`, sau dấu `,` hoặc `=`, hoặc khi dòng sau bắt đầu bằng `.where`, `.orderby`...

### Bảng và index

```text
table diem =
  int.id.prikey,
  text.mon.notnull.default('Toán'),
  real.so.check(so >= 0),
  check(so <= 10)

index idx_so = diem(so)
uindex idx_mon = diem(mon)
drop index idx_so
drop table diem
```

- Kiểu: `int`, `real`, `text`, `char[N]`.
- Thuộc tính: `.prikey`, `.notnull`, `.unique`, `.default(...)`, `.check(...)`, `.fk(bang.cot, on_delete = ..., on_update = ...)`.
- Hành động khoá ngoại: `CASCADE`, `SET NULL`, `RESTRICT`, `NO ACTION`.
- Khoá chính kiểu `int` được tự tăng. Mỗi bảng chỉ có một khoá chính.

### Thêm, sửa, xoá

Với bảng `hs(id, name, old, lop_id)` ở trên:

| Lệnh | Giá trị cần truyền |
|---|---|
| `hs.append(...)` | Mọi cột, trừ khoá chính kiểu `int` |
| `hs.replace(...)`, `hs.addorrep(...)` | Mọi cột, kể cả khoá chính |
| `hs[1].#update(...)` | Mọi cột, trừ khoá chính |
| `hs.update_where(..., [điều kiện])` | Mọi cột, trừ khoá chính |

```text
hs.append('Chi', 16, 1)
hs.replace(1, 'An Nguyễn', 16, 1)
hs[1].#update('An Lê', 17, 1)
hs.update_where('An', 16, 1, [old < 15])
hs[2].#remove
hs.remove_where(old < 15)
```

### Truy vấn

```text
hs.getall()
hs.getall(name, 'An')

hs.select([name, old])
  .distinct
  .where(old >= 15 and (name like '%An%' or name is null))
  .orderby(old, desc)
  .limit(10)
  .offset(0)

hs.select([old, count(*).as(total)])
  .groupby(old)
  .having(count(*) > 1)
```

- Điều kiện: `=`, `!=`, `<>`, `<`, `<=`, `>`, `>=`, `and`, `or`, `not`, `like`, `in (...)`, `between ... and ...`, `is null`, `is not null`.
- `= null` được dịch thành `IS NULL`.
- Hàm tổng hợp: `count`, `sum`, `avg`, `min`, `max`.

### Biến

```text
tuoi = 16
ten = hs[1].name
hs.getall(old, tuoi)
hs.getall(name, ten)
```

- Giá trị hằng được thay thẳng vào SQL.
- Giá trị lấy từ bảng được lưu trong bảng tạm và tự xoá ở cuối script.
- Tránh đặt tên biến trùng tên cột: ở vế phải, biến được ưu tiên.

### Macro

```text
#define MIN_OLD 15
#define FIND(n) hs.getall(name, n)

hs.select([name]).where(old >= MIN_OLD)
FIND('An')
```

Macro không thay chữ trong chuỗi và comment. Đối số macro không được chứa dấu ngoặc.

### Transaction, comment, dot-command

```text
-- Ghi chú
// Cũng là ghi chú

begin
hs.append('Dũng', 18, 1)
commit

.headers on
.mode box
```

- Có `begin`, `commit`, `rollback`. Nếu script không tự dùng và có từ 2 lệnh ghi trở lên, sqlipt tự bọc trong một transaction.
- Dot-command phải viết sát đầu dòng.
- Comment bắt đầu bằng `#` không được hỗ trợ.

## Giới hạn của bản beta

- **Database có sẵn:** sqlipt chỉ biết bảng được khai báo trong cùng file, và lệnh khai báo luôn sinh `CREATE TABLE`. Chạy lại trên cùng database sẽ báo `table ... already exists`.
- Chưa có `alter`, join và truy vấn con tự viết.
- `update` phải truyền đủ mọi cột trừ khoá chính.
- Khoá trong `hs[...]` phải là giá trị viết trực tiếp, không dùng biến.
- Kiểu dữ liệu của biến và nội dung trong `check(...)` chưa được kiểm tra.
- Chỉ hỗ trợ SQLite. Chạy trên Windows chưa được thử.

Khi đang thử script với dữ liệu bỏ đi được, có thể xoá database trước mỗi lần chạy:

```bash
rm -f main.db && sqlipt --run main.sqlipt
```

SQL sinh ra có bật `PRAGMA journal_mode = WAL`, nên bạn sẽ thấy dòng `wal` khi chạy.
