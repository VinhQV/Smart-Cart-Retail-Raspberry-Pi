# Dong bo khoa GM65 voi frontend

Da tich hop truc tiep trong `pi/fusion_backend.py` va runner V2. Khong can tao
`send_anomaly.py`, khong can cai them `requests`, khong hardcode them URL.
API dung cung `--backend-url` voi catalog SQL, session va gio hang.

## Khi nao bat / tat popup

1. Core yeu cau GM65: Pi khoa giao dich moi va gui canh bao o worker rieng.
2. Quet sai ma / chua quet: giu khoa, khong timeout.
3. Quet dung: van giu khoa. ADD phai nhac ra-quet GM65-dat lai;
   REMOVE phai giu san pham o ngoai gio.
4. Can sau quet phai on dinh, ve moc khoa trong +/-10 g, dung huong ADD/REMOVE,
   khop can chuan SQL va ToF CLEAR. Sau do moi gui cart decision.
5. Backend tra `accepted` va ToF van CLEAR: Pi mo khoa giao dich va gui tat popup.
   Mat ACK hoac `rejected` van giu khoa. `rejected` can kiem tra ly do backend;
   cung `client_event_id` duoc xu ly idempotent, quet lai khong tu xoa ket qua tu choi.
6. Nguoi van hanh bam Ctrl+C: huy phien active, tao gio moi rong va tat popup
   theo yeu cau reset. Day la thao tac reset toan phien, khong phai xac nhan SKU.

Khoa tren Pi do `ScanHold`/core thuc hien. API nay dong bo trang thai hien thi
va khoa thao tac tren App; frontend can tu chan checkout/giao dich khi canh bao bat.

## Payload theo hop dong backend da gui

`POST /api/iot/set-weight-anomaly`, Content-Type: application/json:

```json
{
  "detected": true,
  "code": "pi_unrecognized_item",
  "reason": "Can nang thay doi nhung chua xac dinh duoc san pham",
  "message": "Vui long quet GM65 va xac nhan vi tri san pham"
}
```

Runtime gui reason/message tieng Viet co dau. Khi da giai quyet:

```json
{"detected": false}
```

Khong gui session/event metadata trong body anomaly. Pi luu chung trong bo nho
de huy job cu va GET active session truoc POST. Cart decisions giu payload cu.

## Mang va phien

- Worker rieng, timeout socket 2 s; GET co the reconnect mot lan. Khong them HTTP
  nay vao duong invoke AI. Chi gui khi trang thai doi, khong POST moi frame.
- Loi mang/HTTP/JSON/trang thai tra ve sai: retry sau 2 s; khong log thanh cong gia.
  Cart decision van dung journal rieng de retry cung event khi mat ACK.
- Khoi dong hoac `q` khong tu gui `false`. Ctrl+C reset phien theo muc ben duoi.
- Phien frontend doi: huy GM65/decision chua gui cua phien cu. Neu Pi so huu
  canh bao cu, queue false sau khi kiem tra phien active moi. Job/alert moi den
  se thay the false chua gui; khong chuyen ADD/REMOVE cu sang phien moi.
- Pi theo phien frontend khi chay. Chi tao phien moi o thao tac Ctrl+C duoc
  nguoi van hanh yeu cau.
- Endpoint hien tai la trang thai chung, khong nhan phien. GET truoc POST khong
  bao ve duoc truong hop phien doi ngay khi POST dang tren mang. Backend can
  quan ly canh bao theo xe/phien va tu reset khi dong/mo phien; can thong nhat
  hop dong moi co kiem tra phien/thu tu ghi o server de loai bo hoan toan race nay.
- Retry alert chi luu trong RAM. Neu tat Pi luc gui false bi loi, frontend co the
  con popup; can kiem tra su kien/gio da accepted truoc khi backend xu ly canh bao.

## Frontend can lam gi

- Doc `GET /api/cart/status` (hoac su kien realtime do backend cung cap).
- `hasUnscannedProduct=true`: hien anomalyMessage/anomalyReason, yeu cau GM65,
  khoa checkout; khong tu tat theo timer hay chi vi scanner vua doc duoc ma.
- `false`: dong popup. Danh sach gio lay tu backend sau accepted.
- Backend nen broadcast thay doi anomaly + gio cho cac client cung xe/phien;
  neu chua co realtime, frontend poll status de thay trang thai moi.

## Ctrl+C: reset gio va mo khoa GM65

Sau khi firmware ket noi backend, Ctrl+C thuc hien:

1. Dung va cho sender anomaly cu, tranh true con dang cho duoc gui sau false.
2. GET active session; POST `/api/v1/sessions/{id}/complete`.
3. Khi completion duoc ACK, huy journal pending cua chinh phien da ket thuc.
4. POST `/api/v1/sessions`; GET gio cua phien moi va kiem tra `items=[]`.
5. Kiem tra phien moi van active; POST anomaly `{"detected": false}`.
6. Log `CTRL+C RESET OK | session ... | cart empty | GM65 unlocked`.

Session cu van trong lich su completed; gio dang hoat dong moi rong. GM65 va
ADD/REMOVE dung cung session trong `/cart/decisions`. Khong replay decision
cu sang phien moi. Lich su khong bi xoa.

Neu mang/HTTP/JSON loi, log `CTRL+C RESET FAILED` va thoat ma 1; khong bao da
reset thanh cong. Cac POST complete/create khong retry ngam khi mat ACK.
Neu completion ACK khong ro, journal van giu. Neu completion da ACK nhung
tao phien moi mat ACK, can GET active de kiem tra truoc khi tao lai.

Frontend can theo active session moi va tai lai gio, xoa popup khi status false.
Loi ban truoc: reset chi xoa hold RAM, chua xoa flag server nen popup con bat.

Lay het san pham vat ly ra truoc khi chay lai; reset phien khong tare HX711.
Chay runner binh thuong de theo active; khong truyen `--session-id` cua phien cu.
`q` giu phien/canh bao. Neu Pi da tat va con popup cu tren server, sau khi xac
nhan gio da reset va khong con giao dich cho, co the dong popup thu cong:

```bash
BASE="https://reflex-swipe-placidly.ngrok-free.dev"
curl -f -X POST "$BASE/api/iot/set-weight-anomaly" \
  -H 'Content-Type: application/json' -d '{"detected":false}'
```

## Cap nhat va kiem tra tren Pi

PowerShell, dung thu muc goc release:

```powershell
cd E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2
scp .\pi\fusion_backend.py .\pi\fusion_core.py .\pi\gm65_tof_dual_online_v2.py vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Tren Pi, dung lenh cu:

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai
```

Khi event can GM65, cho log `FRONTEND GM65 | detected=True acknowledged` va popup.
Quet dung nhung chua dat lai ADD: popup phai van bat. Khi dat lai, can/SQL/ToF
hop le va cart accepted: cho `detected=False acknowledged`, popup dong.
Log `FRONTEND GM65 PENDING` la loi gui canh bao, can xem HTTP/endpoint.

Da kiem tra read-only API status cua server truy cap duoc. Chua gui anomaly POST
thu vao phien mua hang dang hoat dong; can xac minh popup bang event that tren Pi.
