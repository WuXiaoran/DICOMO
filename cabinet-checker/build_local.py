# -*- coding: utf-8 -*-
"""把解析库 + 核心逻辑 + 界面打包成一个完全离线的单文件 HTML"""
import base64, os

BASE = os.path.dirname(os.path.abspath(__file__))
V = os.path.join(BASE, "vendor")

with open(os.path.join(V, "pdf.min.js"), encoding="utf-8") as f:
    pdf_js = f.read()
with open(os.path.join(V, "xlsx.full.min.js"), encoding="utf-8") as f:
    xlsx_js = f.read()
with open(os.path.join(V, "local_core.js"), encoding="utf-8") as f:
    core_js = f.read()

# worker 用 base64 内联，运行时转 blob URL（file:// 下 worker 不能用普通路径）
with open(os.path.join(V, "pdf.worker.min.js"), "rb") as f:
    worker_b64 = base64.b64encode(f.read()).decode("ascii")

UI = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>柜体报价核对助手 · 本地版</title>
<style>
  :root{
    --bg:#f4f6fb; --card:#fff; --ink:#1f2733; --muted:#6b7688; --line:#e3e8f0;
    --brand:#2f5fe0; --brand-d:#2449b8; --ok:#1a9c6b; --ok-bg:#e8f7f0;
    --warn:#d9822b; --warn-bg:#fff3e6; --err:#d23b3b; --err-bg:#fdecec;
    --info:#3a7bd5; --info-bg:#eaf2fd; --shadow:0 6px 24px rgba(30,50,90,.07);
  }
  *{box-sizing:border-box}
  body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
    background:var(--bg);color:var(--ink);line-height:1.6}
  .wrap{max-width:1100px;margin:0 auto;padding:32px 20px 60px}
  header{text-align:center;margin-bottom:26px}
  header h1{font-size:28px;margin:0 0 6px}
  header h1 .dot{color:var(--brand)}
  header p{color:var(--muted);margin:0;font-size:14px}
  .badges{margin-top:10px;display:flex;gap:8px;justify-content:center;flex-wrap:wrap}
  .badge{display:inline-block;background:var(--info-bg);color:var(--info);font-size:12px;
    padding:3px 10px;border-radius:20px;font-weight:600}
  .badge.local{background:var(--ok-bg);color:var(--ok)}
  .card{background:var(--card);border:1px solid var(--line);border-radius:14px;
    box-shadow:var(--shadow);padding:26px;margin-bottom:22px}
  .uploads{display:grid;grid-template-columns:1fr 1fr;gap:18px}
  .drop{border:2px dashed #c9d4e6;border-radius:12px;padding:28px 18px;text-align:center;
    background:#fafbff;transition:.2s;cursor:pointer;position:relative}
  .drop:hover,.drop.drag{border-color:var(--brand);background:#f0f5ff}
  .drop .icon{font-size:34px;margin-bottom:8px}
  .drop h3{margin:0 0 4px;font-size:16px}
  .drop .hint{color:var(--muted);font-size:12px}
  .drop input{display:none}
  .drop .file-chip{display:none;margin-top:12px;font-size:13px;color:var(--brand);
    background:#e8f0ff;border-radius:8px;padding:6px 12px;word-break:break-all}
  .drop.filled .file-chip{display:inline-block}
  .drop.filled .icon,.drop.filled .hint{display:none}
  .action{text-align:center;margin-top:22px}
  button.primary{background:var(--brand);color:#fff;border:none;border-radius:10px;
    padding:13px 44px;font-size:16px;font-weight:600;cursor:pointer;transition:.2s;
    box-shadow:0 4px 14px rgba(47,95,224,.3)}
  button.primary:hover{background:var(--brand-d);transform:translateY(-1px)}
  button.primary:disabled{background:#a9b6d6;cursor:not-allowed;transform:none;box-shadow:none}
  .msg{margin-top:12px;font-size:14px;min-height:20px}
  .msg.err{color:var(--err)}
  .result{display:none}
  .stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:22px}
  .stat{border-radius:12px;padding:16px;text-align:center;border:1px solid var(--line)}
  .stat .num{font-size:30px;font-weight:800;line-height:1.2}
  .stat .lbl{font-size:13px;color:var(--muted);margin-top:2px}
  .stat.total{background:#f7f9fc} .stat.total .num{color:var(--ink)}
  .stat.ok{background:var(--ok-bg)} .stat.ok .num{color:var(--ok)}
  .stat.diff{background:var(--err-bg)} .stat.diff .num{color:var(--err)}
  .stat.miss{background:var(--warn-bg)} .stat.miss .num{color:var(--warn)}
  .toolbar{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px}
  .toolbar h2{font-size:19px;margin:0}
  .filters{display:flex;gap:8px;flex-wrap:wrap}
  .filter{padding:6px 14px;border-radius:20px;border:1px solid var(--line);background:#fff;
    cursor:pointer;font-size:13px;color:var(--muted)}
  .filter.active{background:var(--brand);color:#fff;border-color:var(--brand)}
  button.export{background:#fff;border:1px solid var(--brand);color:var(--brand);
    padding:8px 16px;border-radius:8px;cursor:pointer;font-size:13px;font-weight:600}
  button.export:hover{background:#eef3ff}
  button.recheck{background:none;border:none;color:var(--muted);cursor:pointer;font-size:13px;text-decoration:underline}
  table{width:100%;border-collapse:collapse;font-size:13px}
  th,td{padding:11px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
  th{background:#f7f9fc;color:var(--muted);font-weight:600;position:sticky;top:0}
  .row-diff{background:#fffafa} .row-ok{background:#fbfefc} .row-miss{background:#fffdf8}
  .pill{display:inline-block;padding:2px 10px;border-radius:12px;font-size:12px;font-weight:700;white-space:nowrap}
  .pill.ok{background:var(--ok-bg);color:var(--ok)}
  .pill.diff{background:var(--err-bg);color:var(--err)}
  .pill.miss{background:var(--warn-bg);color:var(--warn)}
  .field-grid{display:flex;gap:10px;flex-wrap:wrap}
  .fcell{border:1px solid var(--line);border-radius:8px;padding:6px 10px;min-width:120px}
  .fcell .fk{font-size:11px;color:var(--muted)}
  .fcell .fv{font-size:13px}
  .fcell.bad{background:var(--err-bg);border-color:#f3c4c4}
  .fcell.bad .fv{color:var(--err);font-weight:700}
  .fcell.good .fv{color:var(--ok)}
  .arrow{color:#b6c0d0}
  .empty{text-align:center;padding:40px;color:var(--muted)}
  .notice{font-size:12px;color:var(--muted);background:#f7f9fc;border-radius:8px;padding:10px 14px;margin-top:16px}
  .loading{display:none;text-align:center;padding:30px;color:var(--brand);font-weight:600}
  .spinner{display:inline-block;width:18px;height:18px;border:3px solid #dbe4f5;border-top-color:var(--brand);
    border-radius:50%;animation:spin .8s linear infinite;vertical-align:middle;margin-right:8px}
  @keyframes spin{to{transform:rotate(360deg)}}
  .parsed{font-size:12px;color:var(--muted);margin-top:8px}
  @media(max-width:760px){
    .uploads{grid-template-columns:1fr} .stats{grid-template-columns:repeat(2,1fr)}
    .wrap{padding:20px 12px 40px} header h1{font-size:23px}
    .card{padding:18px} th,td{padding:8px;font-size:12px}
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>柜体报价<span class="dot">核对助手</span></h1>
    <p>上传 PDF 柜体清单与报价表格，自动识别相同项，尺寸 / 颜色 / 基材不一致立即预警</p>
    <div class="badges">
      <span class="badge local">✔ 完全本地运行 · 数据不上传</span>
      <span class="badge">✦ 智能匹配 · 同义词归一 · 差异高亮</span>
    </div>
  </header>

  <div class="card" id="uploadCard">
    <div class="uploads">
      <label class="drop" id="dropPdf">
        <div class="icon">📄</div>
        <h3>PDF 柜体清单</h3>
        <div class="hint">点击选择或拖拽 PDF 文件到此处<br>（含尺寸 / 颜色 / 基材）</div>
        <input type="file" id="filePdf" accept=".pdf">
        <div class="file-chip" id="chipPdf"></div>
      </label>
      <label class="drop" id="dropSheet">
        <div class="icon">📊</div>
        <h3>报价表格</h3>
        <div class="hint">点击选择或拖拽表格到此处<br>（支持 xlsx / xls / csv）</div>
        <input type="file" id="fileSheet" accept=".xlsx,.xls,.csv">
        <div class="file-chip" id="chipSheet"></div>
      </label>
    </div>
    <div class="action">
      <button class="primary" id="btnCompare" disabled>开始核对</button>
      <div class="msg" id="msg"></div>
      <div class="loading" id="loading"><span class="spinner"></span>正在本地解析文件并对比，请稍候…</div>
      <div class="parsed" id="parsedInfo"></div>
    </div>
    <div class="notice">提示：全部解析在你自己的浏览器内完成，文件不会上传到任何服务器。自动识别“暖白/奶白→暖白色”“颗粒板/刨花板→颗粒板”等同义词，并忽略尺寸书写顺序差异。</div>
  </div>

  <div class="card result" id="resultCard">
    <div class="stats">
      <div class="stat total"><div class="num" id="sTotal">0</div><div class="lbl">核对项总数</div></div>
      <div class="stat ok"><div class="num" id="sOk">0</div><div class="lbl">完全一致</div></div>
      <div class="stat diff"><div class="num" id="sDiff">0</div><div class="lbl">存在差异</div></div>
      <div class="stat miss"><div class="num" id="sMiss">0</div><div class="lbl">单边缺失</div></div>
    </div>
    <div class="toolbar">
      <h2>核对明细</h2>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <div class="filters">
          <button class="filter active" data-f="all">全部</button>
          <button class="filter" data-f="diff">仅差异</button>
          <button class="filter" data-f="only">仅缺失</button>
          <button class="filter" data-f="ok">仅一致</button>
        </div>
        <button class="export" id="btnExport">⬇ 导出报告(CSV)</button>
        <button class="recheck" id="btnRecheck">重新上传</button>
      </div>
    </div>
    <div style="overflow-x:auto">
      <table>
        <thead><tr>
          <th style="width:90px">结果</th>
          <th style="width:150px">柜号 / 名称</th>
          <th>尺寸 · 颜色 · 基材 对比（PDF → 报价表）</th>
        </tr></thead>
        <tbody id="resultBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>__PDFJS_LIB__</script>
<script>__XLSX_LIB__</script>
<script>__CORE_JS__</script>
<script>
/* 内联 worker：file:// 下不能从路径加载，转为 blob URL */
(function(){
  const b64 = "__WORKER_B64__";
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for(let i=0;i<bin.length;i++) bytes[i]=bin.charCodeAt(i);
  const url = URL.createObjectURL(new Blob([bytes],{type:"text/javascript"}));
  pdfjsLib.GlobalWorkerOptions.workerSrc = url;
})();

const $ = id => document.getElementById(id);
let allData=[], pdfFile=null, sheetFile=null;

function bindDrop(dropId,inputId,chipId,setter){
  const drop=$(dropId),input=$(inputId),chip=$(chipId);
  drop.addEventListener("click",e=>{ if(e.target.tagName!=="INPUT") input.click(); });
  input.addEventListener("change",()=>{ if(input.files[0]){ setter(input.files[0]); renderChip(chip,input.files[0]); checkReady(); }});
  ["dragenter","dragover"].forEach(ev=>drop.addEventListener(ev,e=>{e.preventDefault();drop.classList.add("drag");}));
  ["dragleave","drop"].forEach(ev=>drop.addEventListener(ev,e=>{e.preventDefault();drop.classList.remove("drag");}));
  drop.addEventListener("drop",e=>{
    const f=e.dataTransfer.files[0];
    if(f){
      const dt=new DataTransfer(); dt.items.add(f); input.files=dt.files;
      setter(f); renderChip(chip,f); checkReady();
    }
  });
}
function renderChip(chip,f){
  chip.textContent="✓ "+f.name+" ("+(f.size/1024).toFixed(1)+" KB)";
  chip.closest(".drop").classList.add("filled");
}
bindDrop("dropPdf","filePdf","chipPdf",f=>pdfFile=f);
bindDrop("dropSheet","fileSheet","chipSheet",f=>sheetFile=f);
function checkReady(){ $("btnCompare").disabled=!(pdfFile&&sheetFile); $("msg").textContent=""; }

function readBuf(file){ return new Promise((res,rej)=>{
  const r=new FileReader(); r.onload=()=>res(r.result); r.onerror=rej; r.readAsArrayBuffer(file);
}); }

$("btnCompare").addEventListener("click",async()=>{
  const msg=$("msg"); msg.className="msg"; msg.textContent="";
  $("btnCompare").disabled=true; $("loading").style.display="block"; $("parsedInfo").textContent="";
  try{
    const [pdfBuf,sheetBuf]=await Promise.all([readBuf(pdfFile),readBuf(sheetFile)]);
    const pdfItems=await parsePdf(pdfBuf);
    const sheetItems=parseSheet(sheetBuf);
    $("parsedInfo").textContent="识别到：PDF "+pdfItems.length+" 项，报价表 "+sheetItems.length+" 项";
    if(!pdfItems.length && !sheetItems.length)
      throw new Error("未能识别出有效数据，请确认 PDF 含尺寸/颜色/基材表格，报价表含对应列。");
    allData=matchAndCompare(pdfItems,sheetItems);
    const s=summarize(allData);
    $("sTotal").textContent=s.total; $("sOk").textContent=s.match_ok;
    $("sDiff").textContent=s.diff; $("sMiss").textContent=s.only_pdf+s.only_sheet;
    drawRows("all");
    $("resultCard").style.display="block";
    $("resultCard").scrollIntoView({behavior:"smooth"});
  }catch(e){
    msg.className="msg err"; msg.textContent="处理失败："+e.message;
    console.error(e);
  }finally{
    $("btnCompare").disabled=false; $("loading").style.display="none";
  }
});

function esc(s){ return String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }
function drawRows(filter){
  const body=$("resultBody"); body.innerHTML="";
  let rows=allData.filter(r=>{
    if(filter==="all") return true;
    if(filter==="diff") return r.status==="diff";
    if(filter==="only") return r.status==="only_pdf"||r.status==="only_sheet";
    if(filter==="ok") return r.status==="match_ok";
    return true;
  });
  const order={diff:0,only_pdf:1,only_sheet:1,match_ok:2};
  rows.sort((a,b)=>(order[a.status]??3)-(order[b.status]??3));
  if(!rows.length){ body.innerHTML='<tr><td colspan="3" class="empty">没有符合筛选条件的记录</td></tr>'; return; }
  rows.forEach(r=>{
    const tr=document.createElement("tr");
    tr.className = r.status==="diff"?"row-diff":r.status==="match_ok"?"row-ok":"row-miss";
    const pill=`<span class="pill ${STATUS_CLS[r.status]}">${STATUS_CN[r.status]}</span>`;
    let detail="";
    if(r.status==="match_ok"||r.status==="diff"){
      let cells="";
      for(const fk of ["size","color","material"]){
        const f=r.fields[fk]||{}; const bad=!f.equal;
        cells+=`<div class="fcell ${bad?"bad":(r.status==="diff"?"good":"")}">
          <div class="fk">${FIELD_CN[fk]}</div>
          <div class="fv">${esc(f.pdf||"—")} <span class="arrow">→</span> ${esc(f.sheet||"—")}${bad?" ⚠":""}</div></div>`;
      }
      const diffFields=["size","color","material"].filter(k=>r.fields[k]&&!r.fields[k].equal).map(k=>FIELD_CN[k]);
      const note = r.status==="diff" ? `<div style="color:var(--err);font-weight:700;font-size:12px;margin-bottom:6px">⚠ 不一致：${diffFields.join("、")}</div>` : "";
      detail=note+`<div class="field-grid">${cells}</div>`;
    } else if(r.status==="only_pdf"){
      const it=r.pdf_item||{};
      detail=`<span style="color:var(--warn)">报价表中未找到此项</span>　尺寸 ${esc(it.size_raw||"—")} · ${esc(it.color_raw||"—")} · ${esc(it.material_raw||"—")}`;
    } else {
      const it=r.sheet_item||{};
      detail=`<span style="color:var(--warn)">PDF 清单中未找到此项</span>　尺寸 ${esc(it.size_raw||"—")} · ${esc(it.color_raw||"—")} · ${esc(it.material_raw||"—")}`;
    }
    tr.innerHTML=`<td>${pill}</td><td><b>${esc(r.key)}</b></td><td>${detail}</td>`;
    body.appendChild(tr);
  });
}
document.querySelectorAll(".filter").forEach(b=>b.addEventListener("click",()=>{
  document.querySelectorAll(".filter").forEach(x=>x.classList.remove("active"));
  b.classList.add("active"); drawRows(b.dataset.f);
}));

$("btnExport").addEventListener("click",()=>{
  let csv="\uFEFF核对结果,柜号/名称,字段,PDF值,报价表值,说明\n";
  const q=v=>'"'+String(v==null?"":v).replace(/"/g,'""')+'"';
  allData.forEach(r=>{
    const st=STATUS_CN[r.status];
    if(r.status==="match_ok"||r.status==="diff"){
      for(const fk of ["size","color","material"]){
        const f=r.fields[fk]||{};
        if(r.status==="diff" && f.equal) continue;
        csv+=[q(st),q(r.key),q(FIELD_CN[fk]),q(f.pdf||""),q(f.sheet||""),q(f.equal?"相同":"★ 不一致")].join(",")+"\n";
      }
    } else if(r.status==="only_pdf"){
      const it=r.pdf_item||{};
      csv+=[q(st),q(r.key),q("整项"),q(it.size_raw||""),q(""),q("报价表中未找到该项")].join(",")+"\n";
    } else {
      const it=r.sheet_item||{};
      csv+=[q(st),q(r.key),q("整项"),q(""),q(it.size_raw||""),q("PDF 中未找到该项")].join(",")+"\n";
    }
  });
  const blob=new Blob([csv],{type:"text/csv;charset=utf-8"});
  const a=document.createElement("a");
  a.href=URL.createObjectURL(blob);
  const d=new Date(); const stamp=d.getFullYear()+("0"+(d.getMonth()+1)).slice(-2)+("0"+d.getDate()).slice(-2)+"_"+("0"+d.getHours()).slice(-2)+("0"+d.getMinutes()).slice(-2);
  a.download="核对报告_"+stamp+".csv";
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
});
$("btnRecheck").addEventListener("click",()=>{
  $("resultCard").style.display="none"; $("uploadCard").scrollIntoView({behavior:"smooth"});
});
</script>
</body>
</html>
'''

html = (UI.replace("__PDFJS_LIB__", pdf_js)
          .replace("__XLSX_LIB__", xlsx_js)
          .replace("__CORE_JS__", core_js)
          .replace("__WORKER_B64__", worker_b64))

out_path = os.path.join(BASE, "柜体核对助手_本地版.html")
with open(out_path, "w", encoding="utf-8") as f:
    f.write(html)
print("已生成:", out_path)
print("文件大小: %.2f MB" % (os.path.getsize(out_path) / 1024 / 1024))
