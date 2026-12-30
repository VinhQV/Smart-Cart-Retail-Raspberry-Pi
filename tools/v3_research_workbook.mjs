import fs from 'node:fs/promises';
import path from 'node:path';
import {Workbook, SpreadsheetFile} from '@oai/artifact-tool';

const [source,out] = process.argv.slice(2);
const data = JSON.parse(await fs.readFile(source,'utf8'));
const wb = Workbook.create();
const products = data.manifest.products;
const names = ['Tong_hop','Poca','Ca_phe_G7','Giay_uot','Sua_Vina','Sua_dac','Du_lieu','Ke_hoach','Ma_tran','Phuong_phap'];
const sheets = Object.fromEntries(names.map(n=>[n,wb.worksheets.add(n)]));
const navy='#17324F',blue='#245BA6',amber='#D27A32';
const col = n=>{let x='';for(;n;n=Math.floor((n-1)/26))x=String.fromCharCode(65+(n-1)%26)+x;return x};
function safe(v){return typeof v==='string'&&v.startsWith('=')?"'"+v:v??null}
function write(sh,row,values){if(values.length)sh.getRange(`A${row}:${col(values[0].length)}${row+values.length-1}`).values=values.map(r=>r.map(safe));}
function base(sh,last=55,width=17){sh.showGridLines=false;sh.getRange(`A1:Q${last}`).format.font={name:'Arial',size:10,color:navy};sh.getRange(`A1:Q${last}`).format.rowHeight=21;sh.getRange('A:Q').format.columnWidth=width;sh.getRange('A:A').format.columnWidth=24;}
function header(sh,row,last){let r=sh.getRange(`A${row}:${last}${row}`);r.format.fill=navy;r.format.font={name:'Arial',size:10,bold:true,color:'#FFFFFF'};r.format.rowHeight=34;r.format.wrapText=true;r.format.horizontalAlignment='center';}
function title(sh,text,subtitle){sh.getRange('A2').values=[[text]];sh.getRange('A2').format.font={name:'Arial',size:16,bold:true,color:navy};sh.getRange('A2').format.rowHeight=28;sh.getRange('A4').values=[[subtitle]];sh.getRange('A4').format.font={name:'Arial',size:10,italic:true,color:'#536477'};}
const fields=['trial_id','slot','repetition','expected_product','expected_action','started_utc','finished_utc','run','conditions','completed','valid','primary','backend_correct','automatic_correct','assisted','manual_hold','outcome','observed_ack','ack_count','tof_enter_count','event_ids','session_ids','verification_mode','backend_latency_s','evidence_s','preflight_s','post_s','arm_to_ack_s','weight_delta_g','frontend_verified','frontend_correct','reason','source_start_seq','source_finish_seq','evidence_frames','frame_latency_mean_ms'];
const raw=sheets.Du_lieu;
raw.showGridLines=false;
write(raw,1,[fields,...data.trials.map(t=>fields.map(f=>['started_utc','finished_utc'].includes(f)&&t[f]?new Date(t[f]):t[f]))]);
raw.getRange(`A1:AJ${Math.max(2,data.trials.length+1)}`).format.font={name:'Arial',size:10,color:navy};
raw.getRange('A:AJ').format.columnWidth=19;raw.getRange('A:A').format.columnWidth=39;
raw.getRange('F:H').format.columnWidth=30;raw.getRange('Q:R').format.columnWidth=30;
raw.getRange('AF:AF').format.columnWidth=50;
header(raw,1,'AJ');raw.freezePanes.freezeRows(1);raw.freezePanes.freezeColumns(2);
if(data.trials.length){raw.tables.add(`A1:AJ${data.trials.length+1}`,true,'Trials');raw.getRange(`X2:AC${data.trials.length+1}`).setNumberFormat('0.000');raw.getRange(`F2:G${data.trials.length+1}`).setNumberFormat('yyyy-mm-dd hh:mm:ss');}
const end=Math.max(2,data.trials.length+1);
const ref=f=>`'Du_lieu'!$${col(fields.indexOf(f)+1)}$2:$${col(fields.indexOf(f)+1)}$${end}`;
function count(p,a,f){let args=[ref('primary'),'1'];if(p!=='ALL')args.push(ref('expected_product'),`"${p}"`);if(a!=='ALL')args.push(ref('expected_action'),`"${a}"`);if(f)args.push(ref(f),'1');return `COUNTIFS(${args.join(',')})`;}
function sum(p,a,f){let args=[ref(f),ref('primary'),'1'];if(p!=='ALL')args.push(ref('expected_product'),`"${p}"`);if(a!=='ALL')args.push(ref('expected_action'),`"${a}"`);return `SUMIFS(${args.join(',')})`;}
const summaryHeaders=['Sản phẩm','Thao tác','Mục tiêu','Đã thử (n)','Tự động đúng','Backend đúng','Thất bại backend','Tỷ lệ tự động','Wilson 95% dưới','Wilson 95% trên','Tỷ lệ backend','Latency n','Mean (s)','SD (s)','Median (s)','P95 (s)'];
function summaryRow(sh,row,s){
 write(sh,row,[[s.product,s.action,s.target,null,null,null,null,null,null,null,null,s.latency_n,s.mean_s,s.sd_s,s.median_s,s.p95_s]]);
 const formulas=[`=${count(s.product,s.action)}`,`=${sum(s.product,s.action,'automatic_correct')}`,`=${sum(s.product,s.action,'backend_correct')}`,`=D${row}-F${row}`,`=IF(D${row}=0,"n.a.",E${row}/D${row})`,
 `=IF(D${row}=0,"n.a.",MAX(0,(H${row}+1.959963984540054^2/(2*D${row})-1.959963984540054*SQRT(H${row}*(1-H${row})/D${row}+1.959963984540054^2/(4*D${row}^2)))/(1+1.959963984540054^2/D${row})))`,
 `=IF(D${row}=0,"n.a.",MIN(1,(H${row}+1.959963984540054^2/(2*D${row})+1.959963984540054*SQRT(H${row}*(1-H${row})/D${row}+1.959963984540054^2/(4*D${row}^2)))/(1+1.959963984540054^2/D${row})))`,
 `=IF(D${row}=0,"n.a.",F${row}/D${row})`];
 sh.getRange(`D${row}:K${row}`).formulas=[formulas];
 sh.getRange(`H${row}:K${row}`).setNumberFormat('0.0%');sh.getRange(`M${row}:P${row}`).setNumberFormat('0.000');
}
function chart(sh,categories,valueRanges,title,position,percent=false){
 const c=sh.charts.add('bar',[sh.getRange(categories),...valueRanges.map(r=>sh.getRange(r))]);
 c.title=title;c.titleTextStyle.fontSize=12;c.titleTextStyle.typeface='Arial';c.setPosition(...position);
 c.legend={position:'top',textStyle:{typeface:'Arial',fontSize:10}};
 c.xAxis={axisType:'textAxis',textStyle:{typeface:'Arial',fontSize:10}};
 c.yAxis={numberFormatCode:percent?'0%':'0.0',numberFormatSourceLinked:false,textStyle:{typeface:'Arial',fontSize:10}};
 c.series.items.forEach((s,i)=>{s.fill=[blue,amber][i%2]});
 return c;
}
for(const [index,p] of ['ALL',...products].entries()){
 const sh=sheets[names[index]];base(sh,65);sh.tabColor=navy;
 title(sh,p==='ALL'?'SmartCart V3 · Kết quả toàn hệ thống':`SmartCart V3 · ${p}`,
       '5 sản phẩm · 50 ADD + 50 REMOVE / sản phẩm · Kết quả đo thực nghiệm');
 sh.getRange('A5').values=[[data.trials.length?'KẾT QUẢ TẠM THỜI — xem tiến độ và cỡ mẫu bên dưới':'CHƯA THU THẬP — mẫu kế hoạch; không có kết quả giả lập']];
 header(sh,7,'P');write(sh,7,[summaryHeaders]);
 const ss=data.summaries.filter(s=>s.product===p);
 ss.forEach((s,i)=>summaryRow(sh,8+i,s));
 // Narrow, formula-backed chart source: counts for empty groups, rates only when n>0.
 write(sh,13,[['Thao tác','Tự động đúng','Backend đúng','Đã thử','Mục tiêu','Mean (s)','P95 (s)']]);header(sh,13,'G');
 for(let i=0;i<2;i++)sh.getRange(`A${14+i}:G${14+i}`).formulas=[[
   `=B${8+i}`,`=IF(D${8+i}=0,"",H${8+i})`,`=IF(D${8+i}=0,"",K${8+i})`,
   `=D${8+i}`,`=C${8+i}`,`=IF(L${8+i}=0,"",M${8+i})`,`=IF(L${8+i}=0,"",P${8+i})`]];
 sh.getRange('B14:C15').setNumberFormat('0.0%');sh.getRange('F14:G15').setNumberFormat('0.000');
 const hasData=ss.some(s=>s.n>0);
 chart(sh,'A13:A15',hasData?['B13:B15','C13:C15']:['D13:D15','E13:E15'],
       hasData?'Tỷ lệ giao dịch đúng':'Tiến độ thu thập / mục tiêu',['A18','H33'],hasData);
 if(ss.some(s=>s.latency_n))chart(sh,'A13:A15',['F13:F15','G13:G15'],'ToF ENTER → backend ACK (s)',['I18','Q33']);
 else sh.getRange('I20').values=[['Chưa có mẫu độ trễ hợp lệ.']];
 sh.getRange('A35').values=[['Tỷ lệ: mẫu hợp lệ đầu tiên mỗi slot; CI Wilson 95%. Latency chỉ tính giao dịch đúng có native timing.']];
 sh.getRange('A37').values=[['Frontend chưa được đo thời gian. Số lần quét GM65 và lượt sai quy trình giữ trong dữ liệu gốc.']];
 sh.getRange('A39').values=[['Mean / SD / median / P95 là kết quả phân tích tại thời điểm xuất; chạy lại exporter sau khi thu thêm dữ liệu.']];
 if(p==='ALL'){
   write(sh,43,[summaryHeaders]);header(sh,43,'P');
   data.summaries.filter(s=>s.product!=='ALL'&&s.action==='ALL').forEach((s,i)=>summaryRow(sh,44+i,s));
   sh.getRange('A51').values=[['Wilson là CI danh nghĩa; lặp cùng một mẫu vật không chứng minh tính độc lập hay khả năng khái quát.']];
   sh.getRange('A53').values=[[`Lượt chưa kết thúc: ${data.incomplete} · ACK ngoài lượt: ${data.unassigned_ack.length}`]];
 }
}
const plan=sheets.Ke_hoach;base(plan,505);write(plan,1,[['Thứ tự','Slot','Sản phẩm','Lần lặp','Thao tác','Trial ID','Kết quả'],
 ...data.plan.map(p=>[p.order,p.slot,p.product,p.repetition,p.action,p.trial_id,p.outcome])]);
header(plan,1,'G');plan.getRange('B:C').format.columnWidth=24;plan.getRange('F:F').format.columnWidth=39;
plan.freezePanes.freezeRows(1);plan.tables.add(`A1:G${data.plan.length+1}`,true,'Plan');
const cm=sheets.Ma_tran;base(cm,23);title(cm,'Ma trận giao dịch backend','Hàng là nhãn thực tế; cột là kết quả ACK. Không phải ma trận phát hiện ảnh.');
cm.getRange('K:K').format.columnWidth=25;
const confusionFields=Object.keys(data.confusion[0]);write(cm,7,[confusionFields,...data.confusion.map(r=>confusionFields.map(k=>r[k]))]);header(cm,7,'K');
cm.getRange('C8:K17').setNumberFormat('0');
cm.getRange('A20').values=[['NO_ACK_OR_LATE gồm không ACK, ACK muộn, reset hoặc event không gắn được với lượt. Giữ đầy đủ trong Du_lieu.']];
const method=sheets.Phuong_phap;base(method,46);method.getRange('A:A').format.columnWidth=32;method.getRange('B:B').format.columnWidth=115;
title(method,'Phương pháp và nguồn số liệu','Một lượt vật lý ≠ một ảnh AI ≠ một giao dịch backend');
const notes=[
 ['Thiết kế',data.manifest.protocol],
 ['Cỡ mẫu kế hoạch','5 lớp sản phẩm × 50 ADD × 50 REMOVE = 500 lượt hợp lệ. Mỗi cặp ADD rồi REMOVE, thứ tự các cặp xáo trộn với seed cố định.'],
 ['Đơn vị quan sát','Một thao tác vật lý được người thử định nhãn trước. Không suy nhãn thực tế từ kết quả AI hoặc ACK.'],
 ['Ground truth','Bắt đầu lượt trên dashboard trước thao tác; xác nhận đúng sản phẩm/chiều thao tác khi kết thúc.'],
 ['Cửa sổ ACK',`${data.manifest.deadline_s} s từ lúc bấm bắt đầu. Thao tác ngay sau khi bấm; giữ cửa sổ cố định cho toàn nghiên cứu.`],
 ['Backend đúng','Chính xác một ACK đúng sản phẩm, đúng ADD/REMOVE, đúng cửa sổ, có event ID gắn với lượt. ACK dư, sai chiều, sai lớp hoặc reset không tính thành công.'],
 ['Tự động đúng','Backend đúng + mode=fusion + không có GM65, can thiệp người thử hoặc manual hold trong lượt.'],
 ['Lượt hợp lệ đầu tiên','Dùng attempt hợp lệ đầu tiên của mỗi slot. Lượt thất bại không bị thay bằng một lần thử thành công sau đó.'],
 ['Sai quy trình','Loại chỉ khi có nguyên nhân bên ngoài hệ thống và lý do ghi trước phân tích; tất cả attempt vẫn giữ trong journal.'],
 ['Độ trễ chính','enter_to_now từ V3: bắt đầu lượt ToF đến nhận backend ACK. Đơn vị giây. Không phải thời gian frontend hiển thị.'],
 ['Độ trễ thành phần','evidence, preflight, post từ log firmware; không cộng cưỡng bức vì có khoảng lập lịch không được đo riêng.'],
 ['Thống kê latency','Chỉ giao dịch đúng có timing. SD mẫu (n−1); median/P95 nội suy tuyến tính theo vị trí (n−1)q; không có timing thì để trống.'],
 ['Khoảng tin cậy','Wilson score 95%, z=1.959963984540054. Giả định Bernoulli độc lập; các lượt cùng mẫu vật/người thử có thể tương quan.'],
 ['Tổng hợp','Micro = tổng lượt đúng / tổng lượt hợp lệ. Không lấy trung bình tỷ lệ với cỡ mẫu không đều.'],
 ['Giới hạn','Không suy mAP/precision/recall phát hiện ảnh từ log giao dịch; chưa có annotation ảnh. Không đo thời gian cập nhật frontend.'],
 ['Log cũ','Chỉ phân tích ACK và latency thăm dò; thiếu ground truth và mẫu số nên không dùng để suy tỷ lệ thành công.'],
 ['Chưa đo','CPU, RAM, điện năng, mạng, lux và jitter phần cứng không tự suy từ dữ liệu có sẵn. Ghi điều kiện đo riêng khi cần.'],
 ['Phiên bản',data.report_schema],
 ['Study ID',data.manifest.study_id],
 ['Journal SHA256',data.journal_sha256],
 ['Seed',data.manifest.seed],
 ['Nguồn','manifest.json + journal.jsonl + firmware.log trong thư mục thí nghiệm; Du_lieu lưu seq để truy về bản ghi.'],
 ['Phần mềm gốc','Fingerprint SHA256 cho firmware, model, mapping và hiệu chuẩn nằm trong manifest; bộ ghi không sửa quyết định V3.'],
 ['Tài liệu Wilson','NIST/SEMATECH §7.2.4.1: https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm'],
 ['Giới hạn số liệu',data.interpretation]
];
write(method,7,[['Mục','Định nghĩa'],...notes]);header(method,7,'B');
method.getRange(`B8:B${7+notes.length}`).format.wrapText=true;
method.getRange(`A8:B${7+notes.length}`).format.rowHeight=43;
wb.recalculate();
const inspection=await wb.inspect({kind:'table',range:'Tong_hop!A7:P10',include:'values,formulas',tableMaxRows:4,tableMaxCols:16,maxChars:4000});
const errors=await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!',options:{useRegex:true,maxResults:50},maxChars:2000});
await fs.mkdir(path.join(out,'_qa'),{recursive:true});
await fs.writeFile(path.join(out,'_qa','inspection.json'),JSON.stringify({summary:inspection.ndjson,errors:errors.ndjson},null,2));
// Independently reconcile formula outputs with the Python analysis.
for(let i=0;i<3;i++){
 const r=sheets.Tong_hop.getRange(`D${8+i}:F${8+i}`).values[0];
 const s=data.summaries[i];
 if(r[0]!==s.n||r[1]!==s.automatic_correct||r[2]!==s.backend_correct)throw Error('Count reconciliation failed '+JSON.stringify({r,s}));
 if(s.n){const rates=sheets.Tong_hop.getRange(`H${8+i}:K${8+i}`).values[0];
  [s.auto_rate,s.auto_ci_low,s.auto_ci_high,s.backend_rate].forEach((x,j)=>{if(Math.abs(x-rates[j])>1e-9)throw Error('Rate/CI reconciliation failed')});}
}
for(const name of names){
 const range=name==='Du_lieu'?'A1:H9':name==='Ke_hoach'?'A1:G12':name==='Ma_tran'?'A1:K20':name==='Phuong_phap'?'A7:B14':'A1:Q34';
 const preview=await wb.render({sheetName:name,range,scale:1,format:'png'});
 await fs.writeFile(path.join(out,'_qa',name+'.png'),new Uint8Array(await preview.arrayBuffer()));
}
// Native chart exports remain editable; PNG/SVG/PDF figures are standalone outputs.
const file=await SpreadsheetFile.exportXlsx(wb);
await file.save(path.join(out,'SmartCart_V3_Research.xlsx'));
console.log(JSON.stringify({xlsx:path.join(out,'SmartCart_V3_Research.xlsx'),sheets:names.length}));
