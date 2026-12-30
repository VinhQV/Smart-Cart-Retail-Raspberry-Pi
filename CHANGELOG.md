# Changelog

## 2026-10-30 - V3 Final

- Gắn kết quả AI với lượt đang xử lý, loại ảnh cũ và cải thiện chẩn đoán GM65.
- Thêm còi xác nhận sau ACK, tùy chọn đọc pin UPS 2S và phím C để hủy lượt chưa xác nhận.
- Bổ sung công cụ đọc log, ghi dữ liệu thử nghiệm và kiểm tra cảm biến ToF.
- Chỉ nạp LiteRT khi khởi tạo bộ nhận diện để chạy kiểm thử giả lập trên máy phát triển.

## 2026-10-15 - Giảm thời gian kiểm máy chủ trong V3 Final

- Chạy đồng thời GET catalog và GET cart ở preflight, giữ GET kiểm phiên
  sau cả hai lượt đọc và kiểm lại bằng chứng cân/camera trước POST.
- Journal và thay đổi trạng thái BackendClient vẫn thuộc một actor; luôn
  chờ đọc nền kết thúc cả khi GET cart lỗi, trước khi xử lý thao tác kế tiếp.
- Thêm log `V3 FINAL LATENCY` theo event cho bằng chứng, preflight, POST/retry
  và tổng ENTER đến ACK; chưa đo thời gian hiển thị frontend hoặc tốc độ Pi thật.
- Chi tiết cách đọc log: `docs/V3_FINAL.md`.

## 2026-10-09 - Cân ổn định sớm, GM65 REMOVE trước AI và phím C

- Bỏ chờ cố định trước cửa sổ cân sau CLEAR; giữ 5 mẫu/0,35 giây, spread
  5 g và mẫu mới nhất trong 0,20 giây. Thử cửa sổ dài hơn có kiểm chứng khi
  một mẫu đơn lẻ làm thiếu plateau; vẫn loại nhiễu liên tục/reset ADC.
- Đọc GM65 trên worker riêng; barcode đúng giao dịch + cân giảm khớp SQL
  có thể REMOVE trước AI EXIT. Tái kiểm ToF/camera/cân/phiên trước POST,
  frontend chờ ACK. ADD đặt lại và GM65 fallback giữ chính sách hiện có.
- C/c hủy giao dịch chưa gửi, bỏ bằng chứng cũ, giữ giỏ và phiên, chờ ACK
  tắt cảnh báo + CLEAR để mở khóa. Không bỏ payload đang chờ ACK hoặc
  điều kiện giỏ trống của phiên mới.
- Tài liệu: `docs/GM65_REMOVE_VA_MO_KHOA.md`. Chưa đo tốc độ mới trên Pi.
- 410 kiểm thử qua; 15 module runtime và 55 tệp Python compile. Mô phỏng
  xác nhận REMOVE quét sớm không gọi AI EXIT, quét giữa inference dừng
  trước invoke tiếp theo, C không bỏ ACK hoặc yêu cầu cân 0 của phiên mới.

## 2026-10-09 - Entry thử ADD bằng cân ±5 g và một camera

- Thêm `gm65_tof_fast_add_2of3.py` / `run_fast_add_2of3.sh`, hook lựa chọn
  policy tắt mặc định trong V2 thường. Dùng chung runtime/REMOVE/session/GM65.
- ADD tự động cần cân ổn định khớp SQL trong min(5 g, dung sai SQL) và một
  AFTER CAM0 tăng SKU so với giỏ đã khóa, hoặc một CAM2 có sản phẩm gần tay.
  Cho phép box sát mép; không yêu cầu ảnh thứ hai khi SQL trùng khoảng cân.
- Dừng AI dư ngay khi một nguồn ảnh đủ. Kiểm lại cân ±5 g sau GET và trước
  POST; giữ bằng chứng tối đa 2 giây trong lúc thiếu plateau mới. Không sửa
  catalog, không suy nhãn từ cân, không nâng confidence; frontend đợi ACK.
- Giữ kiểm tra nhiều món, nhãn mâu thuẫn, SKU cũ hiện lại, event/CLEAR, ToF,
  camera, session và GM65. Ghi rõ rủi ro nhận sai một ảnh trong tài liệu thử.
- 390 kiểm thử qua; 15 module runtime, 54 Python files compile. Mô phỏng
  xác nhận CAM0 một AFTER / CAM2 không cần AFTER CAM0, không gọi consensus.
  Chưa triển khai hoặc đo latency của entry mới trên Pi.

## 2026-10-08 - Chồng thời gian AI với chờ cân và quyết định từ cache đang cập nhật

- Chuẩn bị một ảnh CAM0 AFTER trên worker hiện có khi cân có hướng tăng tạm
  thời sau CLEAR. Chỉ xác nhận sau plateau ổn định; tái dùng kết quả tối đa
  2 giây trong cùng event/CLEAR/kỷ nguyên camera.
- Xét cache ngay khi CAM2 có bằng chứng mới, kể cả worker đồng thuận CAM0 còn
  đang chạy. Khi đủ điều kiện, dừng inference còn dư giữa các lượt gọi model;
  không invoke đồng thời cùng interpreter.
- Bỏ lượt thử AFTER thừa cho xung đột số lượng; không refresh AFTER để sửa
  BEFORE đã đóng băng có tay hoặc sai thời gian. Giữ buffer/GM65 cho bằng
  chứng mâu thuẫn, món mới bị cắt khung hoặc bị che.
- Log tiếng Việt nêu tên sản phẩm sát mép ảnh; số AI0 lấy từ số invoke thực tế
  để bao gồm cả kết quả worker chưa hoàn tất. Log kỹ thuật thêm mốc chuẩn bị
  CAM0 trong thời gian chờ cân.
- Kiểm thử mô phỏng vòng lặp thực và worker đồng thời; kết quả đo trên Pi
  phải lấy sau khi triển khai bản này. Không sửa catalog, confidence, dung sai,
  session, chống trùng, GM65 hoặc điều kiện backend ACK.
- Xác minh: 369 kiểm thử qua; 14 module runtime liên kết được và 52 file
  Python biên dịch thành công. Chưa triển khai/đo bản này trên Pi.

## 2026-10-08 - Khôi phục đường nhanh khi HX711 nhiễu và món cũ sát mép ảnh

- Sửa đọc HX711: hạ SCK trước khi lấy bit, đánh dấu kỷ nguyên mới sau lỗi xung
  và loại conversion trong thời gian ADC ổn định lại; không ghép mẫu lỗi với
  plateau cũ.
- ADD một ảnh chỉ bỏ veto cắt khung cho sản phẩm cũ đã khóa trong backend và
  không đổi số lượng; sản phẩm mới vẫn phải rõ, đúng confidence, đúng cân SQL,
  đúng CAM2 và không có tay che.
- Giữ quyết định fusion chưa gửi tối đa 2 giây khi thiếu plateau mới; hết hạn,
  đổi ToF/session/camera hoặc lệch cân thì hủy và quay về buffer/GM65.
- 356 kiểm thử máy qua; chưa đo tốc độ thực tế trên Raspberry Pi.

## 2026-10-08 - Prioritize ADD and retain fresh AI during transient scale gaps

- Defer ordinary EXIT analysis when HX711 has already confirmed ADD, as well as while direction is still unknown. Previously a late EXIT could consume REMOVE inference before live CAM0. Keep the frozen clip for fallback; explicit forced/cache exits bypass deferral and REMOVE retains its existing path.
- Keep an unsent fast ADD decision while waiting for a new stable HX711 plateau, bounded by the existing two-second AFTER freshness (both frames for overlapping SQL weights). Check hardware before session GET and again before POST; no POST during the gap. Expiry, a new ToF edge, changed scale/SQL, reconnect or changed frontend session invalidates the old proof. Check loop-start reconnect before an unsent fast POST.
- If scale samples are missing immediately after live CAM0 inference, retry that exact cached AFTER once scale settles rather than invoking AI again. Every loop keeps session/ToF/camera checks; existing confidence, stability, SQL, stock, barcode, GM65 and ACK rules remain.
- Add concise Vietnamese fallback/wait reasons. Technical logs include HX711 sample age/window/spread and reader faults during waits, CAM0 inference seconds alongside both camera call/cache counters, and extra pre-POST weight wait time. No catalog/calibration writes or Pi speed claim.
- Verification: all 344 tests pass, including actual-loop late EXIT, scale gaps after CAM0 and after session GET, exactly one POST without additional model calls, and retained-proof expiry/ToF/session/reconnect/SQL rejection. Existing ADD/REMOVE/GM65/session/read-only/idempotency tests pass; 14 runtime modules reachable and 52 Python files compile. Pi performance remains unmeasured.

## 2026-10-08 - Preserve startup failure diagnostics

- Replace the transaction fallback message used for fatal exceptions with a separate Vietnamese failure summary, exception type and source location. Save the full original traceback in pi/data/last_error.log; if saving fails, retain the original error and direct the operator to --technical-log.
- Annotate CAM0/CAM2 model loading without changing validation or exception type. Translate metadata, label order, input format, missing dependency/file and permission failures. Technical mode still raises the original exception with its full traceback.
- No ADD/REMOVE, model, confidence, calibration, session, GM65 or backend changes. The screenshot alone does not identify the actual Pi startup exception; a technical traceback is still required.
- Verification: 336 tests pass; 14 runtime modules reachable and 52 Python files compile. Tests cover preserved traceback/stage, unknown/model/dependency errors, failed diagnostic writes, normal exit status and original exception propagation in technical mode. The Pi startup failure itself is not yet diagnosed or resolved.

## 2026-10-08 - Require distinct CAM0 confirmation for overlapping SQL weights

- Enumerate all valid matching SKU weights in the loaded AI catalog, using unchanged SQL tolerances. The CAM2-miss path requires a second consistent live CAM0 AFTER when multiple SKU weights fit the measured delta. Matching hand/product CAM2 evidence and unique-weight one-camera ADD keep their one-AFTER path.
- Store event/CLEAR-owned first proof; require distinct sequence, >=0.12-second separation and <=2-second freshness, clean +1/locked stock and >=0.90 scores. Prevent cache reuse from counting as a second frame, reject opposing counts/labels rather than cherry-picking, clear proof on new edges/session/camera failure, and send the lower real confidence of two confirming frames.
- Keep stable scale, ToF, reconnect/session/post-GET guards, ACK, GM65 and catalog read-only policy. Add one concise Vietnamese message while confirming overlap; no automatic tare or tolerance changes.
- 330 simulated tests pass including SQL boundary/multiple matches, duplicate/adjacent/stale frame rejection, contradictory-frame lockout, cache reset and actual-loop two-AFTER confirmation without consensus. Runtime inventory compiles; new Pi speed remains unmeasured. Two consistent camera misclassifications or steady external mechanical force remain limitations.

## 2026-10-08 - Weight-triggered live CAM0 ADD with explicit CAM2-miss policy

- At stable positive HX711 weight after CLEAR, infer one fresh CAM0 AFTER and reuse the frozen single BEFORE. Try up to three distinct live AFTER frames within a 1.25-second soft budget, evaluate each immediately and bypass CAM0 three-frame consensus and further CAM2 bursts when qualified.
- As explicitly requested, permit CAM0 clean +1 matching locked stock and SQL weight to confirm when CAM2 has no qualified identity. Use cached same-frame hand/product CAM2 proof when available; never fabricate it or use weight to generate a vision label. Observed contradictory CAM2 labels, multiple items, stock mismatch, missing/stale BEFORE, weak/clipped/hand-covered CAM0, invalid SQL and hardware/session changes still block confirmation. Confidence and SQL tolerances remain unchanged.
- Add --no-fast-cart-weight for comparison with the prior strict two-camera path; --no-fast-add disables both paths. Keep REMOVE, session zero, frontend ACK, durable pending, GM65 and catalog write guards. Include cam0_live_after timing and concise Vietnamese reasons for recheck failures.
- 322 tests pass with mocked hardware/backend, including single-AFTER submission without consensus/burst work, cached ENTER hand proof, same-SKU quantity, opposing labels and actual-loop ToF/scale/camera/session changes. Runtime check: 14 modules, 52 compiled Python files. No deployment or measured Pi realtime claim; one-camera fallback can still misclassify products with overlapping weights and requires hardware evaluation.

## 2026-10-08 - Manual empty-basket tare tool

- Add tools/tare_hx711.py for explicit empty-basket tare after stopping firmware. Require fresh continuous stable samples (at least 1.5 seconds, spread <=3 g), preserve factor/GPIO, back up the original calibration and atomically replace zero_offset. Reject changed configuration, invalid offset and unstable/missing samples. No network or automatic session tare.
- 313 tests pass, including negative gain, calibration preservation, backup, unstable/stale/short/gapped sample rejection and configuration change rejection. Runtime check passes with 14 modules and 52 compiled Python files. No Pi calibration or live catalog has been changed locally.

## 2026-10-08 - Refresh one CAM0 AFTER when qualified CAM2 proof arrives late

- Retry the existing strict one-frame FAST ADD with one fresh CAM0 AFTER when late qualified hand/product proof cannot use the old AFTER cache (stale, hand/clipped, missing identity or counts mismatch). Precheck passage, stock, conflicts and SQL weight before the extra inference; use the single CAM0 executor and allow only one extra sample per event/CLEAR.
- Preserve BEFORE/+1, confidence, geometry, stable scale, SQL tolerance, frontend session, ToF/reconnect, GM65 and backend ACK rules. Recheck hardware after the extra inference and before POST. Successful early ADD skips remaining CAM2 work; misses keep the existing fallback.
- Use the current cache retry reason instead of a persisted previous failure to schedule the refresh. Include cam0_fast_refresh in detailed timing, keep default Vietnamese logs concise.
- 310 simulated tests pass, including actual-loop stale AFTER recovery, exact extra inference count, no duplicate POST, missing/weak/conflicting proof, SQL/stock rejection and hardware changes after AI and before POST. No remote deployment or measured Pi latency claim.

## 2026-10-08 - Require calibrated zero after frontend session changes

- Add SessionZeroGuard: require fresh stable HX711 samples at calibrated 0 ±10 grams and ToF CLEAR after switching sessions, also check empty backend carts on startup. Never tare or rewrite calibration/catalog. Recheck placement while waiting for frontend clear acknowledgement.
- Block new vision/scanner transactions, discard locked-period movements and buffers, keep session polling and quit/reset controls available. Use the existing serialized anomaly sender with pi_cart_not_empty and a Vietnamese basket-empty instruction; GM65 alerts retain their own contract.
- Add VietnameseConsole: concise default Vietnamese state, weight, confirmation, latency and error output with deduplication; detailed diagnostics are opt-in via --technical-log. Successful cart messages still follow backend acknowledgement. Native library stderr remains separate.
- Update runtime inventory for fusion_console and add boundary, stale/unstable scale, ToF, calibration immutability, actual-loop reset/alert ACK failure, and log presentation checks. 303 tests pass; 14 runtime modules reachable and 50 Python files compile. Hardware and HTTP tests use simulated devices/server; not yet deployed to Pi or tested against the live frontend popup.

## 2026-10-07 - Improve FAST ADD frame search coverage

- Reselect CAM2 candidates after each inference so a newly discovered clipped/weak product hint can redirect the remaining bounded trial to adjacent unseen images. Cached failures do not consume fresh candidate slots. SQL-compatible hints rank image searches without excluding rivals or changing scores.
- Spread ENTER prefetch across up to three distinct frames with a 1.25-second soft inference budget: wait at least 0.12 seconds from raw ENTER and 0.16/0.35 seconds between product-hinted/empty samples. Qualified evidence still stops sampling.
- Report cache retry rejection reasons only when they change. Preserve original stock, geometry, hand, passage, confidence, stable-scale/SQL, hardware recheck, session, backend ACK and GM65 rules.
- Verification: 294 tests pass; 13 runtime modules reachable and 48 Python files compile. Actual-loop regression redirects from a clipped anchor to an initially unplanned good neighbor, confirms one ADD with 2 CAM0 / 2 CAM2 calls and no consensus worker. These new results are simulated; no deployment, real cart/catalog write or measured Pi speed claim.

## 2026-10-07 - Reduce V2 scheduling latency without relaxing fusion gates

- Retry strict FAST ADD from event/frame caches when a qualified CAM2 frame appears after the first trial; require the original BEFORE/AFTER, stock, passage, threshold and SQL constraints. Cached retry performs no model invocation.
- Prioritize starting/consuming the CAM0 worker before deferred ADD burst work. Observe stable HX711 results before queued AI; provisional REMOVE direction starts EXIT work but cannot authorize a cart change.
- Reevaluate EXIT candidates after each new frame and retain the existing three tail probes and ambiguity checks. Stop adaptive inference only after an actual successful decision; failed early probes do not trigger GM65 prematurely.
- Rank adaptive neighbor searches by SQL-compatible candidates without excluding other labels or changing confidence. Recheck fresh ToF, camera/restarts, scale and product tolerance after session preflight for scale-based fusion decisions.
- Add explicit CLEAR-to-weight timing and CAM0/CAM2 cache counts. Tests exercise late-frame ADD through the actual loop, one POST, skipped CLEAR work, EXIT tail conflicts, SQL overlaps and changed hardware. All measurements here are simulated; no Pi deployment or live cart/catalog mutation performed.
- Verification: 289 tests pass; runtime layout reports 13 reachable modules and 48 Python files compiling. The late-frame ADD loop uses 6 CAM0 / 5 CAM2 calls with no CLEAR AI; the synthetic EXIT fixture uses 4 calls instead of the previous 7, including all three tail probes.

## 2026-10-07 - Apply measured gross weights for the ten V2 products

- User supplied a measured-weight photo: Puri 97.7, Premier 72.6, TH 201.5, condensed milk 176.8, Poca 39.1, pho 79.8, Vinamilk 197.7, salt 523.1, Coca 349 and G7 62.5 grams.
- Add an explicit administration tool/profile outside firmware. Preview by default; --apply verifies exact V2 barcode coverage, backs up previous rows, preserves product metadata/tolerance, skips unchanged weights and reads all products back. Firmware remains read-only for the catalog.
- Applied to the user-provided live backend: 8 PUT updates, 2 already correct; GET verification confirmed all 10 weights and unchanged other fields. Backup saved at backups/product_weights_before_20261006T194807185418Z.json (UTC filename, 07/10/2026 Vietnam time).
- 276 tests pass, including backup-before-write, missing/duplicate barcode rejection, preservation of price/tolerance and failed-ACK detection. Pi should receive SQL values through its existing catalog refresh; no Pi model/calibration change or remote deployment performed.

## 2026-10-07 - Audit changing SQL weights and enforce read-only firmware catalog

- User confirmed expected_weight_g changes in the server API. Audit V2: catalog is GET only; cart decisions send measured delta, not product standard weights. Add a BackendClient guard against product catalog writes and against standard-weight fields in cart decision bodies.
- Log old/new expected weight and tolerance when GET products differs from cached catalog, including server update timestamp and local read timestamp. This identifies the incoming server value without guessing the writer or overwriting it.
- Live health reports PostgreSQL, and G7 currently reads 63 g / 15 g tolerance. A catalog seeding script outside this release uses GET then PUT with previous weight values, but no evidence links its execution to the reported resets. Shared server handlers/jobs still need auditing.
- 272 tests pass, including firmware write guards, catalog change provenance, and unchanged SQL product weights after local backend ADD/REMOVE/GM65 acceptance and rejection. No live SQL update or firmware deployment was performed.

## 2026-10-07 - Explicit Ctrl+C cart reset and stale GM65 alert cleanup

- User requested Ctrl+C to empty the active cart and release GM65. Add a shutdown context that stops the anomaly sender, completes the active session, cancels its journal only after confirmed completion, creates and verifies an empty new active cart, and clears the frontend alert. q preserves the session.
- Do not automatically replay session creation after lost ACK; failed reset exits with a clear message and code 1. Normal GM65 continues using the same session as AI ADD/REMOVE.
- When following a changed frontend session, cancel the old unsubmitted physical event and clear an alert owned by Pi; a new event supersedes an unsent clear. Read-only live status confirmed pi_unrecognized_item was still set. No live reset/clear was executed by the agent.
- 269 tests pass, including actual-loop Ctrl+C while GM65 is locked, empty-cart verification, pending cancellation, missing completion/create ACKs and stale alert cleanup. Not yet deployed to Pi.

## 2026-10-07 - Synchronize GM65 hold with frontend anomaly API

- Add asynchronous AnomalyReporter in fusion_backend; use the configured backend URL and the supplied detected/code/reason/message contract. Deduplicate state, verify active frontend session before sending, cancel obsolete queued work and retry failures after two seconds with a separate HTTP transport.
- Send detected=true when GM65 hold begins. Send false only after cart acceptance and ToF CLEAR. Preserve local hold for wrong barcode, missing placement/SQL checks, lost cart ACK and definitive GM65 rejection. Startup/shutdown never automatically clear server warnings.
- Session/event identifiers remain local to the reporter. The global endpoint cannot atomically guard session changes during an in-flight request; document server scoping requirements and volatile retry limitations.
- Add integration and concurrency tests, deployment instructions and frontend responsibilities. Live status GET was reachable; no test anomaly POST was sent to the live customer session.
- 257 tests pass, including missing placement, wrong SQL weight, lost cart ACK, definitive rejection, ToF reentry, asynchronous cancellation and anomaly retry. Not yet deployed to Pi.

## 2026-10-06 - Search beside cached weak or clipped gate frames

- Prefer unprocessed neighboring CAM2 frames around cached product hints over fixed ENTER/midpoint anchors. Hints at 0.60 only guide image selection; confirmation still requires the original confidence, hand association, complete boxes, stock agreement and SQL weight.
- Preserve the three-frame/soft-time fast search budget and ignore hints outside the current passage. Confirmed cached evidence remains the first choice.
- The user's Pi log for the preceding prefetch revision confirms one Puri ADD at 1.432 s CLEAR-to-decision and 2.118 s CLEAR-to-backend; other items fell back at 5.853-8.749 s. It also shows a camera-empty BEFORE with four prior backend SKUs, preventing stock agreement for many fast candidates.
- 246 tests pass; all 13 runtime modules are reachable and 42 Python files compile. The new neighboring-frame selection has not yet been timed on Pi.

## 2026-10-06 - Event prefetch and cheaper ADD fallback

- Warm the frozen last CAM0 BEFORE on the existing single worker during ENTER; cache up to two live CAM2 frames within the event and stop on a qualified frame. Keep capture and HX711 filtering independent, and retain stable weight/session preflight before committing.
- Reuse a recent fast AFTER in the normal three-frame consensus, together with the latest image and spaced independent frames. Without usable cache retain the recent 0.8-second selection; do not discard missed detections to force agreement.
- Yield a gate burst when the CAM0 worker finishes so its result can enable the existing clean ADD CLEAR screen; resume the same burst through the deduplicated cache. Keep simultaneous inference while the worker is still running.
- Add --no-add-prefetch for Pi comparison, cam0_before_prefetched timing, gate rejection diagnostics, and distinct unstable/direction/delta weight recheck reasons.
- 243 tests pass, including real main-loop ENTER prefetch reuse and normal fallback after a missed fast trial. No deployment or Pi latency measurement yet. Generated flowchart line references have not been refreshed for this revision.
- The subsequent pasted Pi log shows no CAM2 product/hand detections even at the display threshold. Add a separate raw-output/captured-image diagnostic for the deployed gate model; it never submits cart mutations. This new diagnostic has not been executed because shell approval review hit an account usage limit.

## 2026-10-06 - Parallel fast ADD search and persistent HTTP

- Replace the single midpoint CAM2 trial with up to three prioritized cached/ENTER/passage frames and a 1.25 second soft search budget; stop when one frame qualifies.
- Run the two single-frame CAM0 views on the existing worker alongside CAM2 search, joining before fallback can use that interpreter. Reuse all detections for fallback.
- Align fast ADD with the existing edge buffer: up to 0.35 s before raw ENTER and 0.45 s after confirmed CLEAR, after the frozen BEFORE image; reentry/freshness guards still apply. REMOVE timing remains unchanged.
- Reuse verified HTTP/TLS connections per thread, retain proxy support and session preflight, and reconnect once only for failed GET. Never automatically replay uncertain POST; durable pending retains the original event.
- Split preflight GET and POST durations in latency logs. Read-only requests to the deployed backend succeeded from Windows: first /health 1.226 s, subsequent session GET 0.249 s and catalog GET 0.307 s. These are not Pi/front-end ADD measurements.
- 237 tests pass, including real threaded AI overlap, missed-first-frame recovery in main, edge-tail capture, transport reuse, thread isolation, status errors and uncertain POST handling.

## 2026-10-06 - Fast single-item ADD with two cameras and SQL weight

- Try one CAM0 BEFORE, one CAM0 AFTER and one hand-associated CAM2 passage frame before scheduling the normal six-frame cart worker.
- Require a clean +1 of the same SKU, locked-stock agreement, unchanged passage, fresh images and signed stable weight within that SKU's SQL tolerance; otherwise retain the existing buffer fallback.
- Recheck ToF edges, camera availability and stable weight after AI and after the frontend session GET, before persisting or sending a fast decision.
- Reuse cached CAM0 detections by sequence/timestamp and count only new inference calls; retain the normal REMOVE, GM65 and delivery paths. Add --no-fast-add for comparison.
- 225 tests pass. Actual-loop simulations confirm 2 CAM0 + 1 CAM2 calls, no normal cart worker on successful fast ADD, and no POST after reentry, stale cameras or SQL weight changes. Hardware/frontend latency is not measured here.

## 2026-10-06 - Synchronize SQL product weights with V2

- Preserve expected_weight_g and weight_tolerance_g from the backend catalog; refresh it in the background while idle or holding for GM65.
- Require valid per-product weights in the HX711 runner by default, compare signed stable delta with one product, and hold for GM65 on mismatch without guessing another SKU.
- Send AI + HX711 decisions as fusion with backend class and confidence. Recheck GM65 final placement against the scanned product's SQL weight, retaining the indefinite lock on failure.
- Validate barcode_only + HX711 weight on the local backend too; old barcode clients without measured delta keep their existing behavior.
- 207 tests pass, including actual-loop catalog refresh, missing/mismatched weights, tolerance boundaries, double-item rejection and backend checks.

## 2026-10-06 - Keep only the V2 runtime

- Back up the original workspace before removing V1, AI-only, dual-side and nested release files.
- Extract the scanner, labels, image helpers and detectors into focused V2 modules; preserve their algorithms and update imports.
- Move V2 tests into `tests/` and diagnostics into `tools/`; update the launch instructions and learning flowcharts.
- Verify all 13 runtime modules are reachable, all Python files compile, and 195 V2 tests pass. Pi hardware validation is still required after copying the complete new module set.

## 2026-10-06 - GM65 placement confirmation and frontend session synchronization

- In V2 with HX711, barcode validation keeps the transaction locked until fresh stable weight confirms the scanned product's final placement within 10 g of the request reference.
- ADD requires a detected lift for scanning and return to the cart; REMOVE requires the product to stay outside. Signed net change must still match the original action, and ToF must be clear.
- Follow the frontend active session during scan holds and verify it immediately before POST. Cancel unsent events on session changes rather than copying them to another customer's cart.
- Centralize submission, retry pre-POST failures, and revalidate weight after the session GET. Preserve original IDs/session for already persisted uncertain requests, including restart recovery.
- Keep the finite freshness check for early barcodes and preserve legacy vision-only behavior. Add placement, session, and actual main-loop regression tests.

## 2026-10-06 - Indefinite GM65 transaction lock in V2

- Remove the 15 second fallback scan timeout; keep the original event and direction until a valid barcode resolves it.
- Pause new ToF transactions and AI work while waiting for GM65 or its backend acknowledgement. Continue reading sensors and the scanner, including during camera reconnects. The later placement update above restores frontend session following during scan holds.
- Resume after a definitive backend result and debounced ToF CLEAR; discard queued events captured during the lock and ignore late old bursts.
- Preserve the finite freshness check for barcodes scanned early during observation, barcode validation and idempotent backend retries.
- Document Pi update commands and add regression tests for long waits, invalid scans, lost acknowledgements and release conditions.

## 2026-10-06 - Bounded CAM2 interaction buffer

- Capture the entire ToF passage, including pre-ENTER images and a tail that ends when HX711 settles or reaches its deadline.
- Limit retained raw frames and bytes, reuse cached detections, and inspect temporal gaps and neighboring hand/product frames for weak events.
- Share the extra inference and time budget across repeated ToF passages in one event. Weak ADD uses the passage buffer instead of a second uncached EXIT pass.
- Preserve confidence thresholds and cart decision rules; supplemental REMOVE evidence remains restricted to recent frames before raw CLEAR.
- Clear capture on session/camera reset and document Pi update commands, diagnostics and hardware validation limits in `pi/TOI_UU_V2_EDGE_AI.md`.

## 2.0.0-prototype - ToF dual-camera pilot

- Added ToF-triggered inference on both buffered cameras; neither model runs while the cart is idle.
- Added conservative ADD/REMOVE event coordinator; REMOVE needs a second ToF passage, carried product evidence, stable basket decrease and simulated negative-weight key `r`.
- Added GM65 fallback for uncertain single-item events, durable idempotent backend delivery, model asset verification and Pi launch script.
- Added per-event camera evidence and explicit backend-confirmed product ADD/REMOVE messages; ToF edges are labeled as movement only.
- Removed persistent review hold at user request; uncertain events now warn without cart mutation and the next event may proceed.
- Corrected the sole `sua TH` barcode to `8935217400454`.
- Hardware validation, real HX711 and frontend review flow remain pilot gates.

## 1.0.0 - V1 research release candidate

- Added Raspberry Pi edge-AI product detection using a TFLite model.
- Added AI-based product insertion with backend-authoritative cart state.
- Added immediate GM65 barcode removal without an `r` keyboard command.
- Added idempotent online journal and restart recovery.
- Added FastAPI backend with PostgreSQL and SQLite support.
- Added benchmark runner, trial plan and release verification documentation.
