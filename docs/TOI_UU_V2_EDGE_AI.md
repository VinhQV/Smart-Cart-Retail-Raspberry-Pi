> Sau don V2: module GM65/nhan/detector/helper da tach rieng. Copy ca bo pi/*.py moi, khong chi main.
> Cong cu chay rieng o tools/, test o tests/. Giu model/hieu chuan va database pending dang co tren Pi.

# V2: can HX711 + 3 ToF + 2 model (2026-10-06)

## Pham vi

Giu CAM0 nhin toan gio, CAM2 nhin mieng gio; models/best_4.tflite va
models/gate_v5_candidate.tflite (theo lua chon moi cua ban). Khong chuyen sang dual-side.
ToF XSHUT BCM17/27/22; nguong 500 mm, hits=2, clear=5.
HX711 DT=BCM23, SCK=BCM24; calibration JSON hien tai duoc giu nguyen.

## Nguyen nhan va thay doi

1. Log co raw CLEAR -> confirmed CLEAR tre khoang 0.55-0.64s.
   Cat clip truoc confirmed CLEAR co the bo qua luc vat dang di ra.
   Nay lay 0.8s truoc raw CLEAR va toi da 0.15s duoi clip, van khong lay
   frame sau confirmed CLEAR. Kiem tra tuoi bang chung REMOVE cung dung raw CLEAR.
   Can va quyet dinh van cho confirmed CLEAR.
2. Moc can truoc duoc dong bang o thread BurstCollector tai ENTER, truoc khi
   thread chinh chay AI. Lay moc truoc raw ENTER de tranh mau da bi tay tac dong.
   Ring can tang 160 -> 512 mau; khong lay lai moc can sau khi AI chay xong.
3. Can van can toi thieu 5 mau, trai dai it nhat 0.35s, spread <=5g.
   Sau CLEAR bo 0.25s dau, cho som nhat 0.60s thay vi 0.70s.
   Delta >=10g la ADD, <=-10g la REMOVE; chi la HUONG, khong suy ra SKU/so luong.
   Chua co moc on dinh thi khong tu sua gio.
4. HX711 kiem tra thoi gian xung clock. Neu vuot 50us, bo mau, reset ADC
   bang power-down/up va thu lai. Khong de bit doc do bi coi la tai trong that.
   clock_faults la tong so lan tu luc khoi dong. Phep do bao thu bao gom chi phi
   goi GPIO, nen co the bo ca mau ma xung HIGH thuc te van hop le.
   Neu counter tang lien tuc, can do GPIO/SCK va thu khi dung AI; khong tang
   nguong clock len de che loi. Python/Linux khong bao dam timing realtime.
5. ADD cho thread chinh nhan ket qua CAM0 truoc khi chay CLEAR clip.
   Neu can tang on dinh, CAM0 truoc/sau hop le, chi +1 mon, confidence dat
   nguong, backend khop va chi 1 passage: screen CLEAR 3 frame thay vi 6.
   Co nhan khac manh/mau thuan thi mo rong lai clip.
   Ca che khuat, nhieu mon, nhieu passage van di nhanh kiem tra day du.
   Viec lay it frame hon co the bo sot xung dot ngan; can doi chieu video thuc.
6. Khi da co moc can, khong chay AI live tung frame trong luc ToF dang bi chan.
   Camera van thu lien tuc va luu buffer; AI dung clip ENTER/EXIT/CLEAR.
   Giam tranh chap CPU/GIL voi can va I2C, khong giam FPS thu hinh theo cau hinh.

## Chay tren Pi

Dung app cu truoc khi cap nhat. Sau khi copy TOAN BO cac module Python trong pi/ (xem README sau khi don):

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" \
  --threads 3 --add-clear-check-frames 3 --weight-trace-on-failure --show-ai
```

De doi chieu che do CLEAR 6 frame, them `--add-clear-check-frames 6`.
Khong chay dong thoi chuong trinh test HX711/ToF/camera voi app.
Neu ToF khong bao CLEAR, xem vat/khung co nam duoi 500mm lien tuc hay khong.

## Do toc do va do dung

Doc `HX711 AFTER`, `clock_faults`, `ADD/REMOVE LATENCY`, `AI2`, `AI2 time`.
`CLEAR->backend` la thoi gian den backend chap nhan, chua phai luc frontend ve xong.
Neu frontend van cham, can timestamp nhan event/render tren frontend.

Thu ADD/REMOVE tung mon 10 lan o toc do binh thuong va nhanh; thu them mon che
mon cu, lay mon bi che, xep lai do, dua vao roi rut lai. Doi chieu gio vat ly va
backend sau tung lan. Can khong duoc tu nhan moi thay doi la 1 SKU khi AI chua ro.
Khong the bao dam khong miss neu hai thao tac chong nhau, can dang bi ti tay,
ToF khong CLEAR, hoac camera khong nhin thay nhan hang.

Benchmark rieng AI khi da dung app (khong bao gom can, ToF, backend):

```bash
source ~/smartcart-litert/.venv/bin/activate
python ../tools/benchmark_add_inference.py --gate-model models/gate_v5_candidate.tflite --gate-calls 9 --cart-calls 6 --runs 3 --threads 2 3 4
```

9 gate calls la 6 ENTER + 3 CLEAR o ca ADD ro; ca kho se nhieu hon.
Nen dung `--image /duong/dan/frame_that.jpg`; anh random chi uoc luong CPU.
Chon threads theo wall time va log khi ca can/ToF cung chay.

## Model YOLO11 TFLite

Chua thay/retrain model trong ban sua nay. Can file .pt va dataset goc de
export/quantize dung. So luong anh train khong truc tiep quyet dinh thoi gian
inference; kien truc, input size, quantization va runtime moi can benchmark.

- Thu YOLO11n input 320 va 416 voi cung video test giu rieng. 320 co the nhanh
  hon nhung phai kiem tra mon nho/che khuat/tay che logo truoc khi thay.
- Thu FP32 va INT8 voi representative images tu HAI camera that; INT8 khong
  mac dinh nhanh hon tren moi Pi va co the giam do chinh xac.
- Dataset can anh cam giu mon, motion blur, tay khong, gio co nhieu mon, anh
  negative. Tach train/validation theo phien quay, khong chia frame ke nhau
  cung video sang ca hai tap. Nhan `tay` va thu tu class phai dung mapping.
- Adapter hien tai can YOLO detect raw output, batch=1, metadata names dung,
  khong export NMS/end2end. Chi so sanh confidence bang du lieu validation.
- Do ti le giao dich dung, them/xoa nham, fallback GM65 va p50/p95 latency;
  khong chi nhin FPS hay mot bounding box dung.

Tai lieu chinh thuc: https://docs.ultralytics.com/modes/export/
va https://github.com/ultralytics/ultralytics/blob/main/docs/en/integrations/litert.md
Cu phap export phu thuoc phien ban Ultralytics; khong doi runtime tren Pi chi
de export. Export tren may train, test file moi truoc khi thay model chinh.

HX711 timing: datasheet AVIA Semiconductor, PD_SCK HIGH max 50us,
HIGH tren 60us power-down:
https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/73/HX711.pdf

## Xac minh

187 unit tests pass tren Windows sau thay doi: can +/-10g, mau khong on dinh,
clock bi tre, freeze baseline khi main bi cham, raw CLEAR tre, ADD che khuat,
REMOVE mon bi che va backend retry. Day la test logic/mock; can do tren Pi de
xac nhan toc do, chat luong camera va do on dinh GPIO thuc.

## Sua ca Puri: basket_baseline_unavailable

Log can +85.5g, CAM2 Puri 0.97/2 frame gan tay, CAM0 AFTER Puri 0.94 x1
van bi bo vi CAM0 BEFORE khong dong nhat 3 frame. Them nhanh ADD khi BEFORE
khong hop le: can tang on dinh, CLEAR da xu ly, CAM2 chi co mot nhan cam tren
tay va it nhat 2 frame dat gate-conf, CAM0 AFTER on dinh/dat cart-conf.
So luong nhan do trong AFTER phai bang backend da khoa +1, va khong co
nhan khac tang so voi backend. Mon cu bi che van nam trong backend.
Khong tao baseline camera gia tu backend. Neu thieu chung cu, giu giao dich
cho GM65 ADD voi ly do cam0_before_unavailable_add, thay vi bo giao dich hoac
yeu cau REMOVE. Nhanh CAM2-only cu van duoc giu khi CAM0 AFTER khong kha dung.

## Sua ca sữa Vina: mon cu hien lai va AFTER dao dong

Log d71710c2: backend da co G7/Pho nhung BEFORE bi che, AFTER thay lai ca hai;
code cu nham la ADD G7 + Pho + sua. Log 5ba15358: backend da co Puri x1,
AFTER thay lai Puri va sua x2; code cu nham ADD Puri + sua.

Nay delta duong cua mon cu duoc coi la hien lai neu AFTER khong vuot so luong
backend va CAM2 khong thay mon do cam tren tay. Neu mon cu duoc cam tren tay
thi van giu lam ung vien giao dich. Neu AFTER vuot backend thi van la ung vien
ADD, khong bo qua. Chi ap dung doi chieu nay khi can da xac nhan ADD.

AFTER cho ADD co the chap nhan khac biet giua 3 frame o cac nhan cu, neu moi
frame deu khong vuot so luong backend cua nhan do. Lay so luong thap nhat cua
mon cu lam bang chung nhin thay, giu backend lam gio da xac nhan. Nhan vuot
backend van phai khop SO LUONG trong ca 3 frame. BEFORE va che do vision-only
van giu kiem tra dong nhat cu. Log CAM0 ghi cac nhan cu dao dong va CAM0 THAY
LAI ghi cac mon hien lai khong duoc ADD lan nua.

## Sua ca 6f78f5fe: them hop sua thu hai

Log them lan luot: event 382d0bd2 da them thanh sua x2. Lan 6f78f5fe khac
can +196.2g, backend sua x1, CAM0 AFTER sua x2 nhung BEFORE khong on dinh.
ENTER chi 1 frame sua 0.89 gan tay; EXIT da giu 2 frame sua 0.83/0.89.
Nhanh BEFORE unavailable truoc chi dung ENTER, nen yeu cau GM65 du chung cu.

Nay nhanh nay hop ENTER va EXIT cua cung interaction de xac nhan danh tinh.
Loai trung theo (timestamp, label); 1 frame co o ca hai noi van chi la 1 vote.
Chi lay frame gan tay/dat gate-conf, khong qua 5 giay so voi CLEAR, khong lay
frame cua event truoc. Phai co >=2 frame doc lap va chi 1 nhan, khong ambiguous.
Can phai ADD on dinh, CAM0 AFTER dat cart-conf va so luong backend +1.
EXIT o day chi bo sung danh tinh; huong giao dich van lay tu can.
Neu bang chung giu san da du, khong infer lai clip EXIT cuoi chi de xac nhan ADD.

## CAM2: buffer theo giao dich va AI bo sung (2026-10-06)

Van dung CAM0 best_4 va CAM2 gate_v5_candidate, cart-conf=0.90,
gate-conf=0.80, hand-conf=0.55. Can >=10g, 3 ToF va backend la cac chot
xac nhan cu. Ban nay khong train/thay model va khong tu dat ROI cat anh.

### Thu anh nhanh/cham

- Camera van thu lien tuc. BurstCollector dong bang anh tu 0.4s truoc RAW
  ENTER, roi tich luy anh trong CA passage; anh giua khong phu thuoc vao
  camera ring 3 giay con giu duoc hay khong.
- Sau confirmed CLEAR, thu it nhat 0.45s; neu can chua on dinh thi thu tiep,
  toi da 2.0s. Thread thu anh chi tham do can voi remember=False, khong thay
  last_settled cua thread quyet dinh. Neu co ENTER moi, cat duoi clip cu
  truoc raw ENTER moi de tranh muon anh cua luot sau.
- Moi clip toi da 96 frame va 96 MiB anh raw. Day thi giam mat do anh cu,
  giu dau/cuoi va nhieu moc giua, de danh cho frame moi. Viec nay co the
  loai mat mot khoanh khac rat ngan khi passage qua dai; khong bao dam 100%.
- Capture chi giu clip hoan tat gan nhat va clip dang thu. Main co the
  giu them mot clip dang phan tich. Gioi han tren khong bao gom camera ring,
  model va cua so preview. Main giai phong anh bo sung sau khi dung.

### Chon frame va quyet dinh

- Ca ADD ro va REMOVE da du bang chung giu luong cu, khong them luot AI.
- Ca yeu: tai su dung cache, chon theo khoang THOI GIAN chua co AI. Neu da
  thay tay + san pham, kiem tra frame lan can trong 0.25s; uu tien anh
  san pham lon hon/it cham bien. Diem thap nhu G7 0.53 chi la goi y CHON
  frame lan can, khong duoc coi la bang chung xac nhan.
- Tong AI bo sung toi da 6 calls va ngan sach 2.5s tren MOT event; nhieu
  ENTER/CLEAR trong event van dung chung ngan sach. Thoi gian duoc kiem tra
  giua cac calls: khong the ngat interpreter dang invoke, nen mot call
  co the ket thuc sau ngan sach. Van co event timeout cu.
- ADD yeu co clip ca passage: EXIT chi tai su dung cache, AI bo sung chuyen
  sang buffer ca passage; tranh chay them hai luot EXIT + BUFFER.
- ADD co the dung anh giua/duoi clip lam danh tinh. REMOVE bo sung van chi
  dung anh TRUOC raw CLEAR trong 0.8s gan nhat, mon phai co trong backend
  va can giam on dinh. Ca REMOVE recover moi can >=2 frame gan nhau co
  tay + san pham; anh cu hoac sau CLEAR khong duoc doi thanh bang chung REMOVE.
- Xung dot nhan/khong du bang chung van di GM65. Buffer phai khop clear_at
  va passage cua event; doi session/camera reconnect thi huy buffer.
- Khong chay AI theo moi frame camera. Neu nhan luon bi che hoac vat nam
  ngoai khung hinh, buffer nay khong tao duoc anh ro hon.

### Cap nhat Pi

Dung Ctrl+C dung chuong trinh tren Pi truoc khi chep file. Tren PowerShell:

```powershell
cd E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2
Get-ChildItem -Path .\pi -Filter *.py -File | ForEach-Object {
  scp $_.FullName vinh@192.168.1.36:~/release_tof_dual_v2/pi/
}
scp .\pi\run_v2_3tof.sh vinh@192.168.1.36:~/release_tof_dual_v2/pi/
```

Tren Pi, chay nhu cu; adaptive buffer mac dinh bat:

```bash
cd ~/release_tof_dual_v2/pi
bash run_v2_3tof.sh "https://reflex-swipe-placidly.ngrok-free.dev" --show-ai --status-log
```

Log khoi dong co `CAM2 BUFFER | whole passage`; ca yeu co:

```text
EVENT ... | CAM2 BUFFER | add_identity_weak | saved ... frames/...s | compacted ... | AI cached/new .../... | extra ...s
```

`saved` la anh giu lai, `compacted` la anh da loai khi day, `cached/new` la
ket qua tai su dung va calls bo sung. `ADD/REMOVE LATENCY` co `CAM2 buffer
extra AI` va `cam2_buffer_done` de do tac dong thuc te.

So sanh luong cu bang `--no-adaptive-gate`. Tuy chinh neu co clip/log chung minh can:

- `--gate-buffer-frames 96 --gate-buffer-mb 96`
- `--gate-tail-seconds 0.45 --gate-tail-max-seconds 2.0`
- `--gate-adaptive-max-inferences 6 --gate-adaptive-max-seconds 2.5`

Kiem thu tren may phat trien khong thay the test Pi. Can thu cung mon o
toc do nhanh/cham, giu vat giua passage, lay mon bi che, hai mon va tay khong.
Do rieng so lan dung, nham SKU, GM65 va CLEAR->backend; chua co so do
accuracy/latency moi tren Pi cho ban sua nay.

187 tests pass, gom 22 tests moi ve thao tac nhanh/cham, ring da het anh giua,
tail doi can/deadline, gioi han bo nho, cache va ngan sach AI, xung dot nhan,
frame luot khac, anh cu/sau CLEAR khong duoc REMOVE va probe can khong doi baseline.

## GM65: khoa giao dich, cho quet khong timeout (2026-10-06)

- Khi AI khong du bang chung va yeu cau GM65, `pending_scan` cho vo thoi han.
  Bo timeout 15 giay: khach cho 1 phut hay lau hon van quet cho dung event cu.
- Khong nhan giao dich ToF moi, khong chay AI moi; camera, can va ToF van doc nen.
  Khach can quet mon dang duoc yeu cau truoc khi tiep tuc bo/lay mon khac.
- Ma khong co trong catalog, sai class da xac dinh, hoac REMOVE ma khong co
  trong gio da khoa thi khong mo khoa. Can quet lai dung ma.
- Quet dung ma CHUA gui backend. V2 co HX711 vao `await_scan_placement`.
  ADD phai thay can giam it nhat 10g khi nhac mon ra quet, sau do dat mon lai.
  REMOVE thi mon phai giu ngoai gio, khong dat lai.
- Moc doi chieu la mat bang can on dinh tai yeu cau quet; neu vat da bi nhac
  ra truoc khi luong khoa doc moc thi dung mat bang AFTER da xac nhan cua
  chinh giao dich, khong lay trong luong dang thieu mon lam moc moi.
- Chi chap nhan can MOI sau quet, it nhat 5 mau / 0.35s, spread <=5g,
  mau cu hon 0.20s khong duoc dung. Can cuoi phai ve moc trong ±10g va
  van tang >=10g so voi BEFORE cho ADD, hoac giam >=10g cho REMOVE.
  ToF cung phai CLEAR du 5 mau. Can khong on dinh/khong khop thi cho vo thoi han.
- Sau can hop le moi POST, va giu khoa khi backend chua tra loi. Mat mang van giu pending
  payload va retry cung `client_event_id`, tranh gui them/xoa hai lan.
  Neu loi mang o GET session TRUOC khi POST, giu quyet dinh trong RAM de thu lai;
  kiem tra lai can sau GET, vi khach co the nhac mon ra trong luc cho mang.
- Backend tra `accepted` thi cap nhat gio; `rejected` thi bao ly do va giu gio
  khong doi. Ca hai la ket qua cuoi, roi doi ToF CLEAR du 5 mau moi mo khoa.
  Khong tu gui lai mot event da bi backend tu choi.
- Xoa burst/clip sinh ra trong luc khoa, bo ca burst cu den tre sau mo khoa.
  Chi giao dich ENTER moi sau mo khoa duoc xu ly; khong replay thao tac luc khoa.
- Theo session active cua frontend ca khi dang cho GM65: poll nen moi 1s,
  GET `/api/v1/sessions/active` ngay truoc POST. Khong tao session tren Pi.
  Frontend doi session thi huy giao dich CHUA gui cua session cu, xoa buffer,
  tai snapshot/catalog cho session moi; khong chuyen mon cu sang khach moi.
  Ket qua poll cu khong duoc ghi de lan kiem tra session moi hon.
- Payload DA gui chua co ACK van retry dung session va event_id cu. Xu ly xong
  moi theo session frontend moi; restart cung xac nhan payload cu truoc khi dong bo.
  `--session-id` la che do co dinh co chu dich; runner mac dinh khong dung flag nay.
  Camera mat ket noi khong huy cho GM65.
- `Policy.scan_seconds=15` chi con la tuoi toi da cua barcode quet SOM khi
  dang observing; khong phai gioi han thoi gian cho GM65.

Log khoi dong co `GM65 POLICY | ... no timeout` va `SESSION POLICY | follow frontend...`;
khi khoa co
`GM65 LOCK | waiting GM65 - LOCKED`, khi cho backend co
`waiting backend - LOCKED`, sau xu ly va CLEAR co `GM65 UNLOCK`.
Sau quet co `GM65 ĐÚNG MÃ`, sau dat lai/giu ngoai dung can co `GM65 WEIGHT OK`.
Preview hien thi trang thai cho quet/cho dat lai/cho can/cho backend.

Ban sua khoa GM65 them test cho ADD/REMOVE cho 24 gio, ma sai, giao dich moi
bi chan, scan lap, barcode som da cu, mat phan hoi backend va ToF CLEAR 5 mau.
Them test ±10g, he so can am/duong, ADD nhac-quet-dat lai, REMOVE giu ngoai,
can rung/cu, thay doi tai trong khi GET tre, session doi ngay truoc POST va restart.
Test vong lap main voi hardware mo phong: khong POST truoc dat lai, mat camera
khong huy barcode, frontend doi session thi khong POST event cu vao session moi.
Tong cong 218 tests pass tren Windows; kiem tra cu phap Python cung pass.
Chua test truc tiep tren Pi. Sau khi copy, thu cho >30 giay roi quet GM65;
ADD giu mon ngoai gio thi frontend chua tang; dat lai moi gui cap nhat.
REMOVE dat mon lai thi chua xoa; lay ra lai va giu ngoai gio moi gui xoa.
Thu frontend bat dau session moi khi dang cho GM65: Pi phai tai gio session moi,
khong gui mon cua session cu vao session moi.
