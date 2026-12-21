/* 本地版核心逻辑：字段识别 / 归一化 / 匹配 / 对比（纯JS，浏览器内运行） */

let _uid = 0;
const nextId = () => ++_uid;

const FIELD_LABELS = {
  size: ["尺寸","规格","长宽高","宽深高","规格尺寸","size","dimension"],
  color: ["颜色","色彩","色号","饰面颜色","柜体颜色","门板颜色","color","colour"],
  material: ["基材","材质","板材","材料","柜体材质","板材类型","material","基板"],
  key: ["柜号","编号","名称","柜名","型号","序号","项目","柜体名称","货品名称","name","no","id"]
};
const COLOR_RULES = [
  [["暖白","奶白","米白","象牙白","乳白"],"暖白色"],
  [["冷白","纯白","哑白","亮白"],"白色"],
  [["白色","白"],"白色"],
  [["黑","墨黑"],"黑色"],
  [["灰","雾灰","浅灰","深灰","银灰"],"灰色"],
  [["原木","木纹","橡木","胡桃木","柚木"],"木纹色"],
  [["红"],"红色"],[["蓝"],"蓝色"],[["绿"],"绿色"],
  [["黄"],"黄色"],[["香槟"],"香槟色"]
];
const MATERIAL_RULES = [
  [["多层实木","多层板","胶合板","夹板"],"多层板"],
  [["实木颗粒","颗粒板","刨花板"],"颗粒板"],
  [["欧松","osb"],"欧松板"],
  [["密度板","中纤板","mdf","中密度"],"密度板"],
  [["实木"],"实木"],
  [["铝","不锈钢","金属"],"金属"],
  [["pet","亚克力"],"亚克力"]
];
const FIELD_CN = {size:"尺寸",color:"颜色",material:"基材"};
const STATUS_CN = {match_ok:"一致",diff:"差异",only_pdf:"仅PDF",only_sheet:"仅报价"};
const STATUS_CLS = {match_ok:"ok",diff:"diff",only_pdf:"miss",only_sheet:"miss"};

function cleanText(s){
  if(s===null||s===undefined) return "";
  return String(s).normalize("NFKC")   // 兼容字符归一（如 粒→粒、‑→-）
                 .replace(/\u3000/g," ").replace(/\xa0/g," ")
                 .replace(/\s+/g," ").trim();
}
function guessField(text){
  if(!text) return null;
  const s = cleanText(text).toLowerCase();
  for(const f in FIELD_LABELS)
    for(const lb of FIELD_LABELS[f])
      if(s.indexOf(lb.toLowerCase())>=0) return f;
  return null;
}
function normColor(raw){
  const s = cleanText(raw).toLowerCase(); if(!s) return "";
  for(const [kws,std] of COLOR_RULES) for(const kw of kws) if(s.indexOf(kw)>=0) return std;
  return cleanText(raw);
}
function normMaterial(raw){
  const s = cleanText(raw).toLowerCase(); if(!s) return "";
  for(const [kws,std] of MATERIAL_RULES) for(const kw of kws) if(s.indexOf(kw)>=0) return std;
  return cleanText(raw);
}
function parseSize(text){
  const original = cleanText(text); if(!original) return {raw:"",norm:"",nums:[]};
  let tmp = original.toLowerCase().replace(/mm|厘米|cm/g," ").replace(/[宽深高厚长wdh]/g," ");
  const nums = (tmp.match(/\d+(?:\.\d+)?/g)||[]).map(Number).filter(n=>n>0).slice(0,4);
  if(!nums.length) return {raw:original,norm:"",nums:[]};
  const fmt = n => Number.isInteger(n) ? String(n) : String(Number(n.toFixed(2)));
  const norm = nums.slice().sort((a,b)=>a-b).map(fmt).join("*");
  return {raw:original,norm,nums};
}
function normKey(raw){
  return cleanText(raw).replace(/[（(].*?[)）]/g,"")
                       .replace(/[\s_\-\u2010\u2011\u2012\u2013\u2014—、,，.。/\\]/g,"");
}
function buildItem(key,size,color,material,source,lineNo,rawText){
  const sz = parseSize(size);
  return {
    _id:nextId(),
    key:cleanText(key), size_raw:sz.raw, size_norm:sz.norm, size_nums:sz.nums,
    color_raw:cleanText(color), color_norm:normColor(color),
    material_raw:cleanText(material), material_norm:normMaterial(material),
    source, line_no:lineNo, raw_text:cleanText(rawText)
  };
}

/* ---------- PDF 解析（用 pdf.js 提取按坐标排布的文本行，再表头重建） ---------- */
async function parsePdf(arrayBuffer){
  const pdf = await pdfjsLib.getDocument({data:new Uint8Array(arrayBuffer)}).promise;
  let allLines = [];
  for(let p=1;p<=pdf.numPages;p++){
    const page = await pdf.getPage(p);
    const tc = await page.getTextContent();
    const items = tc.items.filter(it=>it && it.str && it.str.trim());
    // 按 y 坐标分行（容差 3）
    const rows = [];
    items.forEach(it=>{
      const y = Math.round(it.transform[5]);
      let row = rows.find(r=>Math.abs(r.y-y)<=3);
      if(!row){ row={y,cells:[]}; rows.push(row); }
      row.cells.push({x:it.transform[4], str:it.str});
    });
    rows.sort((a,b)=>b.y-a.y); // y 大在上
    rows.forEach(r=>{
      r.cells.sort((a,b)=>a.x-b.x);
      const line = r.cells.map(c=>cleanText(c.str)).filter(Boolean).join("|");
      if(line) allLines.push(line);
    });
  }
  return itemsFromLines(allLines,"pdf");
}

function splitCells(line){
  // parsePdf 用 "|" 拼接同一行的多个文本片段；也兼容 tab / 多空格
  if(line.indexOf("|")>=0) return line.split("|").map(cleanText).filter(Boolean);
  if(line.indexOf("\t")>=0) return line.split("\t").map(cleanText).filter(Boolean);
  const parts = line.split(/\s{2,}/).map(cleanText).filter(Boolean);
  return parts.length>=2 ? parts : [cleanText(line)];
}
function headerRun(cells,i){
  const cols=[]; let j=i;
  while(j<cells.length){
    const ft=guessField(cells[j]);
    if(!ft) break;
    if(cells[j].indexOf(":")>=0||cells[j].indexOf("：")>=0) break;
    cols.push(ft); j++;
  }
  if(cols.length>=2 && new Set(cols).size>=2) return {cols,end:j};
  return {cols:[],end:i};
}
function itemsFromLines(lines,source){
  const items=[];
  const cells=[];
  lines.forEach(l=> splitCells(l).forEach(c=>cells.push(c)));
  const n=cells.length; const consumed=new Set();
  let i=0;
  while(i<n){
    const hr=headerRun(cells,i);
    if(!hr.cols.length){ i++; continue; }
    const cols=hr.cols, width=cols.length;
    for(let x=i;x<hr.end;x++) consumed.add(x);
    let k=hr.end;
    while(k+width<=n){
      const nxt=headerRun(cells,k);
      if(nxt.cols.length) break;
      const chunk=cells.slice(k,k+width);
      const rec={key:"",size:"",color:"",material:""};
      for(let c=0;c<width;c++){
        const ft=cols[c];
        if(!(ft in rec)) continue;
        if(ft==="key"){                       // 多个 key 列（柜号+名称）合并
          rec.key = (rec.key ? rec.key+" " : "") + cleanText(chunk[c]);
        } else if(!rec[ft]) rec[ft]=chunk[c];
      }
      if(rec.size || (rec.material&&rec.color))
        items.push(buildItem(rec.key,rec.size,rec.color,rec.material,source,1,chunk.join(" | ")));
      for(let x=k;x<k+width;x++) consumed.add(x);
      k+=width;
    }
    i=k;
  }
  // 键值行兜底："颜色: 暖白色"
  let buf={key:"",size:"",color:"",material:""}, bufLines=[];
  const flush=()=>{
    if(buf.size||(buf.material&&buf.color))
      items.push(buildItem(buf.key,buf.size,buf.color,buf.material,source,1,bufLines.join(" / ")));
  };
  lines.forEach(line=>{
    const m=line.match(/^([^:：]+)[:：](.*)$/);
    if(m && guessField(m[1])){
      const ft=guessField(m[1]);
      if(ft in buf && !buf[ft]){ buf[ft]=m[2].trim(); bufLines.push(line); return; }
    }
    flush(); buf={key:"",size:"",color:"",material:""}; bufLines=[];
  });
  flush();
  return items;
}

/* ---------- Excel 解析 ---------- */
function parseSheet(arrayBuffer){
  const wb = XLSX.read(new Uint8Array(arrayBuffer),{type:"array"});
  const ws = wb.Sheets[wb.SheetNames[0]];
  const grid = XLSX.utils.sheet_to_json(ws,{header:1,defval:"",raw:false});
  const rows = grid.filter(r=>r.some(c=>cleanText(c))).map(r=>r.map(cleanText));
  if(!rows.length) return [];
  let headerIdx=0,best=-1;
  for(let i=0;i<Math.min(10,rows.length);i++){
    const score=rows[i].filter(c=>guessField(c)).length;
    if(score>best){ best=score; headerIdx=i; }
  }
  const cols=rows[headerIdx].map(guessField);
  const items=[];
  for(let r=headerIdx+1;r<rows.length;r++){
    const vals=rows[r];
    const rec={key:"",size:"",color:"",material:""};
    for(let c=0;c<cols.length && c<vals.length;c++){
      const ft=cols[c];
      if(ft && ft in rec) rec[ft]=(rec[ft]+" "+vals[c]).trim();
    }
    if(Object.values(rec).some(v=>v))
      items.push(buildItem(rec.key,rec.size,rec.color,rec.material,"sheet",r+1,vals.filter(Boolean).join(" | ")));
  }
  return items;
}

/* ---------- 匹配 + 对比 ---------- */
function fieldPair(p,s){
  const pv=p===undefined||p===null?"":String(p);
  const sv=s===undefined||s===null?"":String(s);
  return {pdf:pv, sheet:sv, equal: pv.trim()===sv.trim()};
}
function similarity(a,b){
  if(a===b) return 1;
  if(!a||!b) return 0;
  const m=a.length,n=b.length;
  const dp=Array.from({length:m+1},()=>new Array(n+1).fill(0));
  for(let i=0;i<=m;i++) dp[i][0]=i;
  for(let j=0;j<=n;j++) dp[0][j]=j;
  for(let i=1;i<=m;i++) for(let j=1;j<=n;j++)
    dp[i][j]=Math.min(dp[i-1][j]+1,dp[i][j-1]+1,dp[i-1][j-1]+(a[i-1]===b[j-1]?0:1));
  return 1 - dp[m][n]/Math.max(m,n);
}
function matchAndCompare(pdfItems,sheetItems){
  const results=[]; const used=new Set();
  const disp=it=> it.key || (it.raw_text?it.raw_text.slice(0,20):"") || "未命名项";
  // 第一遍：按 key
  pdfItems.forEach(p=>{
    const pk=normKey(p.key); let bi=-1,bs=0;
    if(pk) sheetItems.forEach((s,si)=>{
      if(used.has(si)) return;
      const sk=normKey(s.key); if(!sk) return;
      if(pk===sk){ bi=si; bs=1; return; }
      const sc=similarity(pk,sk);
      if(sc>bs && sc>=0.6){ bi=si; bs=sc; }
    });
    if(bi>=0){ used.add(bi); results.push(comparePair(p,sheetItems[bi],disp(p))); }
  });
  // 第二遍：按尺寸
  pdfItems.forEach(p=>{
    if(results.some(r=>r._pid===p._id)) return;
    if(!p.size_norm) return;
    let bi=-1,bs=0;
    sheetItems.forEach((s,si)=>{
      if(used.has(si)||!s.size_norm) return;
      if(p.size_norm===s.size_norm){ bi=si; bs=1; return; }
      const sc=similarity(p.size_norm,s.size_norm);
      if(sc>bs && sc>=0.75){ bi=si; bs=sc; }
    });
    if(bi>=0){ used.add(bi); results.push(comparePair(p,sheetItems[bi],disp(p))); }
  });
  // 只在 PDF
  pdfItems.forEach(p=>{
    if(!results.some(r=>r._pid===p._id))
      results.push({key:disp(p),status:"only_pdf",fields:{},pdf_item:p,sheet_item:null,_pid:p._id});
  });
  // 只在报价表
  sheetItems.forEach((s,si)=>{
    if(!used.has(si))
      results.push({key:disp(s),status:"only_sheet",fields:{},pdf_item:null,sheet_item:s,_pid:null});
  });
  results.forEach(r=>{
    if(r.status==="match"||r.status==="diff")
      r.status = Object.values(r.fields).some(f=>!f.equal) ? "diff" : "match_ok";
  });
  return results;
}
function comparePair(p,s,key){
  return {
    key, status:"match", _pid:p._id,
    fields:{
      size:fieldPair(p.size_norm||p.size_raw,s.size_norm||s.size_raw),
      color:fieldPair(p.color_norm||p.color_raw,s.color_norm||s.color_raw),
      material:fieldPair(p.material_norm||p.material_raw,s.material_norm||s.material_raw)
    }, pdf_item:p, sheet_item:s
  };
}
function summarize(results){
  const c={total:results.length,match_ok:0,diff:0,only_pdf:0,only_sheet:0};
  results.forEach(r=>{ if(r.status in c) c[r.status]++; });
  return c;
}
