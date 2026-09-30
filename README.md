# SmartCart V2: hai camera + ToF + GM65

Ban thu nghiem tich hop tu V1. Camera 0 nhin toan gio bang `best_4.tflite`; camera 2 nhin mep gio bang `best_taycamvat.tflite`. Camera 2 **khong nhin thay ben trong gio**, nen khong duoc dung rieng de ket luan ADD/REMOVE. VL53L0X chay lien tuc; hai camera lay hinh lien tuc vao bo dem. Khi khong co su kien ToF, ca hai model deu khong suy luan. Camera 0 chay AI tren 3 frame truoc va 3 frame sau de so sanh so luong; camera 2 chay AI tren frame quanh cac canh ToF. Sau phim `r`, AI tam nghi 0.8 giay de luu toan bo frame CAM2, roi moi phan tich clip va theo doi toi da 5 FPS. Backend V1 van giu quyen quyet dinh cuoi cung qua `/api/v1/cart/decisions`; frontend hien co tiep tuc doc cart/session tu backend.

## Logic giao dich

| Truong hop | Dieu kien tu dong | Neu thieu chung cu |
|---|---|---|
| ADD | ToF co su kien; CAM0 thay mot lop moi +1 on dinh qua 3 frame voi nguong >=0.90; so luong truoc do khop backend va lop co 1 barcode. Neu mon cu bi che khuat, backend giu nguyen so luong da xac nhan; CAM2 can thay mon moi it nhat 1 frame de chap nhan ADD hon hop +1/-1 | Neu CAM0 khong on dinh, CAM2 thay lop khac gan tay, hoac mon cu chua co trong backend thi khong tu them |
| REMOVE | Nhan `r` truoc hoac trong su kien ToF (gia lap can giam); camera 2 thay dung mot loai san pham >=2 frame, co it nhat 1 frame gan tay, nguong >=0.80. Mot luot ToF du khi CAM0 sau cho thay so luong mon do giam dung 1 so voi CAM0 truoc, hoac so voi gio backend neu CAM0 truoc khong on dinh. Backend phai dang co mon do | Neu CAM0 sau van thay du so luong mon do, khong tu xoa sau mot luot ToF. Neu CAM0 khong doc duoc sau, giu luong hai luot ToF/GM65 de doi soat |
| Nhieu san pham, mau thuan, backend tu choi | Khong ghi cart | Bao canh bao, sau do tiep tuc nhan su kien moi |

`r` **khong phai** du lieu HX711; payload khong gui `delta_weight_g`. Khi lap can that, phai thay `r` bang su kien can am duoc loc nhieu va hieu chuan. Camera 2 khong xac dinh chieu vat di qua bang vi tri anh. Barcode `sua TH` duy nhat la `8935217400454`.

Trong ban thu nghiem, neu CAM0 truoc khong on dinh, CAM0 sau co the doi chieu voi so luong gio backend de xac nhan dung 1 mon giam. Neu CAM0 sau cung khong doc duoc, REMOVE co the duoc chap nhan dua tren `r` gia lap can giam + 2 luot ToF + CAM2 thay san pham di ra. Phim `r` khong phai chung cu can that; khong su dung ket qua nay nhu xac minh chong gian lan khi chua lap HX711. Neu CAM0 on dinh nhung ghi nhan tang san pham hoac giam mot lop khac, giao dich REMOVE bi chan.

Neu backend da co mot san pham x1 nhung CAM0 doc `truoc: trong`, `sau: x1`, Pi **khong gui ADD**: so luong sau su kien da bang backend x1. Quet GM65 cung khong duoc bien truong hop nay thanh ADD vi barcode chi xac nhan danh tinh, khong chung minh co them don vi thu hai. Log/cua so hien `already in cart x1`. Truoc khi thu mot gio vat ly moi, tao session moi va don gio cu de backend va camera cung bat dau o x0. Frontend can doc cung session active va cart tu backend.

## Cai dat tren Pi

Dung Python 3.11/3.12 phu hop voi ban `ai-edge-litert` tren Pi. Cai backend V1 theo huong dan V1. Tren Pi:

```bash
cd release_tof_dual_v2/pi
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
pip install -r requirements.txt
python verify_release.py
```

Neu dung CSI camera 2, cai `python3-picamera2` qua apt cua Raspberry Pi OS va chay voi `GATE_CSI=1`. Kiem tra ten thiet bi on dinh bang `ls -l /dev/v4l/by-id/ /dev/serial/by-id/` (CSI khong can V4L2). Kiem tra VL53L0X tren bus I2C va cap nguon truoc khi chay. Cac tham so ToF/camera phai hieu chuan tren gio that.

```bash
export BACKEND_URL=http://127.0.0.1:8000
export CART_CAMERA=/dev/v4l/by-id/CAMERA_0-video-index0
export GATE_CAMERA=/dev/v4l/by-id/CAMERA_2-video-index0
export GM65_PORT=/dev/serial/by-id/GM65
export PYTHON_BIN="$PWD/.venv/bin/python"
../scripts/run_pi_v2.sh --show-ai
```

Thay cac duong dan mau bang duong dan thiet bi that. Neu camera 2 CSI: `export GATE_CSI=1` va bo qua `GATE_CAMERA`. Phim `s` in cart, `r` gia lap can giam cho REMOVE hien tai hoac su kien ke tiep (hieu luc 20 giay neu bam truoc), `q` thoat. Khi bam `r`, ung vien CAM2 truoc do bi xoa; hai camera tiep tuc chay, AI nghi it nhat `--remove-capture-seconds` (mac dinh 0.8 giay), cho ToF CLEAR va gioi han boi `--remove-capture-max-seconds` (mac dinh 2 giay). Sau do AI phan tich toan bo clip, chon frame san pham gan tay tot nhat co frame lan can xac nhan, va doi chieu CAM0 truoc/sau cung gio backend truoc khi REMOVE. Su kien khong timeout trong luc phan tich clip. FPS capture phu thuoc driver; `--status-log` va dong `CAM2 r CLIP` do toc do thuc te. Giao dien frontend hien co can co active session truoc khi Pi khoi dong.

`--show-ai` mo hai cua so. Moi cua so hien video truc tiep va FPS capture ben trai; ben phai la frame **AI SNAPSHOT** cua su kien ToF gan nhat, co bounding box, nhan va diem tin cay. Snapshot co tuoi anh de tranh hieu nham la box theo doi truc tiep. Ket qua `LAST CONFIRMED: ADD/REMOVE` chi doi sau khi backend chap nhan; GM65 duoc ghi ro nguon. Khi khong co su kien ToF, AI khong chay va khong co box moi. Log `STATUS` 5 giay mac dinh tat; them `--status-log` chi khi can chan doan.

## Trang thai va gioi han

- FPS tren cua so la FPS **capture**, khong phai FPS suy luan; preview gioi han 15 lan ve moi giay de tranh them tai. Neu bat `--status-log`, `AI0/AI2 /s` la tan suat suy luan thuc te. Muc tieu la phan hoi theo su kien nhanh, khong khang dinh AI 60 FPS. Camera USB da kiem tra chi cong bo 30 FPS.
- Dong `EVENT <id> | ToF ENTER/CLEAR` chi bao co vat qua cam bien. Log `CAM2` hien ung vien AI, `CAM0` hien so luong truoc/sau va thay doi. Chi dong `XAC NHAN | DA THEM/DA XOA` sau phan hoi backend moi la giao dich da hoan tat. Neu khong du chung cu, log `CHUA XAC NHAN` hoac `KET THUC ... gio khong doi`.
- Cac frame cua ca hai camera duoc giu khi AI dang ban. Model camera 0 khong chay dinh ky khi gio dung yen; no chi doc mau anh truoc/sau ToF. Khi `r` duoc bam, bo thu hinh luu tat ca frame CAM2 trong cua so capture, sau do AI moi chay tren clip; moi canh ToF cung giu toi da 10 frame burst (`--remove-burst-frames`). Hai model chay tuan tu tren CPU de tranh tranh chap bo nho/tai nguyen. Can benchmark tren Pi that truoc khi tang so frame trong burst, thread va do phan giai.
- Mat backend thi dung giao dich moi; 1 giao dich chua co phan hoi duoc luu SQLite va gui lai cung `client_event_id`. Ban nay chua ho tro mua hang offline khi mat Wi-Fi.
- Khong con `REVIEW HOLD`: neu bang chung mau thuan, Pi bao canh bao va khong sua gio, sau do tiep tuc nhan su kien moi. Backend pending khi mat mang van duoc luu SQLite va cho phan hoi truoc khi xu ly giao dich tiep theo.
- Camera 0 lay toi da 3 mau "sau" cach nhau khi lan dau chua thay thay doi, nham tranh ket luan qua som luc tay/vat chua nam yen. Neu camera 2 thay san pham du so frame va gan tay nhung camera 0 khong thay doi, Pi bao canh bao.
- Neu USB camera tra ve `No such device`, Pi tam dung giao dich, huy su kien ToF dang do, va thu mo lai camera moi giay. Sau khi co lai frame, cho bo dem am 1.1 giay roi moi nhan su kien moi; can thu lai thao tac dang do. Dung duong dan `/dev/v4l/by-id/...-video-index0` cho camera 2 de tranh `/dev/video2` doi so sau khi cam lai. Neu camera van mat, kiem tra cap USB, nguon va `dmesg -T | tail -n 50` tren Pi.
- Bo khoa review co the de sot san pham neu camera 0 nhan dien sai. Ma frontend review/checkout khong nam trong repository nay; can them UI doi soat va chan checkout khi co canh bao truoc khi su dung thuong mai.
- Vung nhin camera 0 co the bi che, vat giong nhau/chong len nhau co the lam sai so luong. Neu AI khong chac chan, dung GM65/nhan vien; khong suy dien can that tu phim `r`.

## Kiem thu

```bash
python -m unittest discover -s pi -p 'test_fusion_*.py' -v
python pi/verify_release.py
```

Neu log idle cho thay camera 0 thap hon 30 FPS, dung chuong trinh V2 roi chay
`python pi/probe_dual_camera_fps.py --cam0 /dev/video0 --cam2 /dev/video2`.
Tool do tung camera va ca hai camera cung luc khi khong co AI hay cua so GUI;
dong khoi dong in fourcc thuc te (vi du `MJPG` hoac `YUYV`).

Sau do thu tren Pi voi tung san pham: ADD, tay rong vao roi cam vat ra, cam 2 vat, che camera, quet sai barcode, mat backend ngay sau khi backend commit, va doi session. Xem them `docs/V2_EVENT_FLOW.md`.
