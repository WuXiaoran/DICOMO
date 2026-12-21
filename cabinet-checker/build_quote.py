# -*- coding: utf-8 -*-
"""把用户提供的“柜子报价生成器”HTML 与智能识别能力组合，生成 templates/quote.html。
以原报价器为主体，仅插入：①导航 ②CSS ③智能识别面板 ④识别JS。原导出/编辑/预设逻辑完全保留。
"""
import os

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = "/root/uploads/1797659074507412562-9e20f478899dc29eb19741386f9343c8_2015578717422494154_m.html"
DST = os.path.join(BASE, "templates", "quote.html")

with open(SRC, encoding="utf-8") as f:
    html = f.read()

# ---------- 1. 标题 ----------
html = html.replace("<title>柜子报价生成器</title>",
                    "<title>智能柜体报价工具 · 图片/CAD 自动识别</title>")

# ---------- 2. header 加导航 ----------
old_header = '''  <header class="no-print">
    <h1>柜子报价生成器</h1>
    <p>按空间分组录入 · 数据只保存在你自己的电脑浏览器里，不会上传</p>
  </header>'''
new_header = '''  <header class="no-print" style="display:block;">
    <div style="display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;">
      <h1>智能柜体报价工具</h1>
      <p>丢草图 / 图片 / CAD / 效果图链接 → 自动识别空间、尺寸、构件 → 生成报价单</p>
    </div>
    <div style="margin-top:8px;font-size:12px;color:var(--muted);">
      <b style="color:var(--primary);">智能报价</b> · 图片 / CAD / 酷家乐清单 / 方案链接 一次识别，自动整理空间、尺寸与内部小项
    </div>
  </header>'''
assert old_header in html, "header 未找到"
html = html.replace(old_header, new_header)

# ---------- 3. 插入 CSS ----------
css = '''
  /* ===== 智能识别面板 ===== */
  .ai-card{border:2px solid var(--gold);background:linear-gradient(180deg,#fffaf1,#fffdf8);}
  .ai-card h2::before{background:var(--primary);}
  .ai-drop{border:2px dashed #d9b98a;border-radius:9px;padding:20px 14px;text-align:center;background:#fffaf0;cursor:pointer;transition:.2s;}
  .ai-drop:hover,.ai-drop.drag{border-color:var(--primary);background:#fdf0e0;}
  .ai-drop .ic{font-size:30px;}
  .ai-drop .t{font-weight:700;color:var(--ink);margin:4px 0;}
  .ai-drop .s{color:var(--muted);font-size:12px;}
  .ai-drop input{display:none;}
  .ai-files{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:8px;margin-top:10px;}
  .ai-f{position:relative;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:#fff;}
  .ai-f img{width:100%;height:70px;object-fit:cover;display:block;background:#f5ecdd;}
  .ai-f .fn{font-size:10px;padding:3px 18px 4px 5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .ai-f .rm{position:absolute;top:2px;right:2px;width:19px;height:19px;border-radius:50%;border:none;background:rgba(90,58,36,.65);color:#fff;font-size:12px;line-height:19px;cursor:pointer;padding:0;}
  .ai-url{margin-top:10px;}
  .ai-url textarea{min-height:56px;font-size:12px;}
  .ai-bar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:12px;}
  .ai-diag{margin-top:12px;display:none;}
  .ai-diag.show{display:block;}
  .ai-diag h3{font-size:13px;margin:0 0 8px;color:var(--ink);}
  .diag-item{border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin-bottom:6px;background:#fff;font-size:12px;}
  .diag-item .dh{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:4px;}
  .diag-item .dh b{color:var(--primary);}
  .diag-tag{font-size:10px;padding:1px 7px;border-radius:10px;background:var(--gold-soft);color:var(--ink2);}
  .diag-tag.good{background:#e8f7f0;color:#1a9c6b;}
  .diag-tag.warn{background:#fff3e6;color:#c96a1b;}
  .diag-tag.err{background:#fdecec;color:#b23a2e;}
  .diag-item .ocr{color:var(--muted);font-size:11px;white-space:pre-wrap;word-break:break-all;max-height:56px;overflow:auto;}
  .spin{display:inline-block;width:14px;height:14px;border:3px solid #e8dcc9;border-top-color:var(--primary);border-radius:50%;animation:spin .8s linear infinite;vertical-align:middle;margin-right:5px;}
  @keyframes spin{to{transform:rotate(360deg)}}
  .ai-note{font-size:11px;color:var(--muted);margin-top:8px;line-height:1.6;}
  /* 联动提示 */
  .linkage-tip{background:#fff6e6;border:1px solid #f0c98a;color:#9a5b12;border-radius:7px;padding:7px 10px;font-size:12px;margin:6px 0;line-height:1.5;}
  .linkage-tip b{color:#b23a2e;}
  /* 尺寸偏大提示 */
  .size-warn{background:#fdecec;border:1px solid #f0b2ac;color:#b23a2e;border-radius:7px;padding:7px 10px;font-size:12px;line-height:1.5;}
  /* 预设同步提示条 */
  .sync-tip{font-size:11px;color:#1a9c6b;margin-left:8px;opacity:0;transition:opacity .25s;}
  .sync-tip.show{opacity:1;}
  /* 表格/图片自适应：表格内缩略图保持固定方形，仅限制最大宽度防止溢出 */
  .table-wrap{-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain;}
  .cell-img{max-width:96px;}
  .room-img{max-width:100%;object-fit:cover;}
  /* 图片单位选项 + 空间描述 */
  .ai-opts{display:grid;grid-template-columns:1fr 2fr;gap:12px;margin-top:12px;}
  @media(max-width:640px){.ai-opts{grid-template-columns:1fr;}}
  .ai-opt{border:1px solid #ecdcc4;border-radius:9px;padding:9px 11px;background:#fff;}
  .ai-opt > label{display:block;font-size:12px;font-weight:700;color:var(--ink);margin-bottom:6px;}
  .ai-opt .sub{font-size:11px;color:var(--muted);font-weight:400;margin-left:4px;}
  .ai-opt select,.ai-opt textarea{width:100%;box-sizing:border-box;border:1px solid var(--line);border-radius:7px;padding:7px 9px;font-size:13px;font-family:inherit;}
  .ai-opt textarea{min-height:52px;resize:vertical;}
  .ai-unit-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
  .ai-unit-row select{width:auto;min-width:130px;}
  .ai-unit-hint{font-size:11px;color:var(--primary);}
'''
html = html.replace("</style>", css + "\n</style>", 1)

# ---------- 4. 插入智能识别面板（在“文字快速录入”卡片之前）----------
anchor = '''  <section class="card no-print">
    <h2>文字快速录入（按空间）</h2>'''
panel = '''  <section class="card ai-card no-print" id="aiCard">
    <h2>智能识别录入（图片 / CAD / 酷家乐清单 / 酷家乐链接）</h2>
    <div class="ai-drop" id="aiDrop">
      <div class="ic">🖼️</div>
      <div class="t">点击选择或拖入：草图 / 尺寸图 / CAD(dxf) / 酷家乐清单(Excel) / PDF（可多选、可三类一起传）</div>
      <div class="s">支持 png / jpg / webp / dxf / pdf / xlsx / xls / csv，一次最多 40 个</div>
      <input type="file" id="aiFiles" multiple accept=".png,.jpg,.jpeg,.bmp,.webp,.tif,.tiff,.dxf,.pdf,.xlsx,.xls,.csv">
    </div>
    <div class="ai-files" id="aiFileList"></div>
    <div class="ai-opts">
      <div class="ai-opt">
        <label>图片单位<span class="sub">图上数值按所选单位换算，表格统一用米</span></label>
        <div class="ai-unit-row">
          <select id="aiUnit">
            <option value="mm" selected>㎜ 毫米（默认）</option>
            <option value="cm">㎝ 厘米</option>
            <option value="m">米 m</option>
          </select>
          <span class="ai-unit-hint">1000㎜ = 1米</span>
        </div>
      </div>
      <div class="ai-opt">
        <label>空间描述<span class="sub">提前写好材质与构件，识别后自动选取并生成小项</span></label>
        <textarea id="aiDesc" placeholder="例：主卧衣柜，柜体按多层，柜门按烤漆，增加6个门铰，有灯带，2个抽屉"></textarea>
      </div>
    </div>
    <div class="ai-url">
      <label style="color:var(--muted);font-size:12px;">酷家乐方案链接（可选，每行一个；解析方案ID与类型作来源标注）</label>
      <textarea id="aiKjlUrls" placeholder="https://yun.kujiale.com/design/3FO4MKC713A7/show"></textarea>
    </div>
    <div class="ai-url">
      <label style="color:var(--muted);font-size:12px;">效果图链接（可选，每行一个，或逗号分隔；图片直链）</label>
      <textarea id="aiUrls" placeholder="https://example.com/客厅效果图.jpg&#10;https://example.com/主卧.jpg"></textarea>
    </div>
    <div class="ai-bar">
      <button class="btn btn-primary" id="aiBtn">🤖 识别并生成报价单</button>
      <button class="btn btn-ghost" id="aiClearBtn">清空</button>
      <span class="hint" style="margin:0;">识别后自动填入下方报价单，可继续修改。生成会替换现有内容。</span>
    </div>
    <div class="ai-note">说明：可<b>同时上传图片、CAD、酷家乐导出清单</b>三类不同文件，系统自动整理并<b>识别相同空间</b>，把柜子尺寸与内部小项分类归并到同一空间；按来源可信度（酷家乐清单 ＞ CAD ＞ 图片OCR）<b>自动同步矫正尺寸</b>，逐项在「识别诊断」显示矫正依据。构件从图上<b>文字标注</b>识别（柜体/柜门/门铰/抽屉/导轨/衣通/灯带/电源适配器/触摸开关/圆弧门/异形件）。内置联动：<b>抽屉→普通标配导轨</b>、<b>灯带→电源适配器+触摸开关</b>、<b>衣柜→衣通</b>、<b>餐边柜→灯带</b>。<b>尺寸明显偏大（超出家用柜常见范围）会高亮提示，方便人工更改。</b>酷家乐<b>分享链接</b>为动态渲染页，柜体尺寸需登录授权，仅作来源标注，请补充导出的清单(Excel)或图纸(DXF)用于矫正。<b>图片单位</b>默认 ㎜，若图纸用 ㎝ 或米，先选对应单位，图上数值会按该单位换算后填入表格（表格统一为米）。<b>空间描述</b>可提前写「柜体按多层、柜门按烤漆、增加6个门铰、有灯带」等，识别后自动选取对应材质项并生成所述构件及数量（灯带自动配电源适配器+触摸开关、抽屉自动配导轨）；描述里没定价的新材质项单价暂为 0，请到「小项价格预设」补价，补价后会自动同步。效果图无文字标注时，请在表格里手动补构件；数量与尺寸请按实际图纸核对。</div>
    <div class="ai-diag" id="aiDiag">
      <h3>识别诊断（逐项核对）</h3>
      <div id="aiDiagList"></div>
    </div>
  </section>

''' + anchor
assert anchor in html, "quickInput 锚点未找到"
html = html.replace(anchor, panel, 1)

# ---------- 4b. 预设卡片加“同步提示” ----------
sync_anchor = '''      <button class="btn btn-primary btn-sm" id="savePresetBtn">保存预设</button>'''
sync_repl = '''      <button class="btn btn-primary btn-sm" id="savePresetBtn">保存预设</button>
      <span class="sync-tip" id="syncTip"></span>'''
assert sync_anchor in html, "savePresetBtn 锚点未找到"
html = html.replace(sync_anchor, sync_repl, 1)

# ---------- 4c. 预设卡片说明更新 ----------
old_hint = '改好后点“保存预设”，以后新建空间、选小项或改小项名称都会自动带出这里的单价。'
new_hint = '改价格或计价方式会<b>立即自动同步</b>到下方报价表里所有同名小项；“保存预设”供下次打开继续使用。'
html = html.replace(old_hint, new_hint, 1)

# ---------- 4d. 按用户价格清单整体替换默认预设 ----------
import re as _re
# 用户给定的 19 个小项：名称 / 计价方式 / 单价
USER_PRESETS = [
    ("柜体（颗粒板）", "projection", 260),
    ("柜体（多层板）", "projection", 360),
    ("柜门（颗粒板）", "unfold", 89),
    ("柜门（欧松板）", "unfold", 109),
    ("柜体（PET）", "unfold", 168),
    ("柜体（进口PET）", "unfold", 238),
    ("柜体（吸塑）", "unfold", 280),
    ("柜体（烤漆）", "unfold", 369),
    ("玻璃铝框门", "unfold", 298),
    ("标配门铰", "piece", 4.9),
    ("科尔门铰", "piece", 6.8),
    ("海蒂诗门铰（8848i）", "piece", 10),
    ("抽屉", "piece", 70),
    ("圆弧门", "unfold", 468),
    ("普通标配导轨", "piece", 14),
    ("衣通", "meter", 60),
    ("灯带", "meter", 44),
    ("电源适配器", "piece", 96),
    ("触摸开关", "piece", 48),
    # 空间描述可能选到的柜门材质：价目表未定价，单价暂 0，用户到预设里补价后会自动同步
    ("柜门（烤漆）", "unfold", 0),
]
_preset_js = "const DEFAULT_PRESETS=[\n" + ",\n".join(
    "  {name:'%s',method:'%s',price:%s}" % (n, m, p) for n, m, p in USER_PRESETS
) + "\n];"
html, _n = _re.subn(r"const DEFAULT_PRESETS=\[.*?\n\];", _preset_js, html, count=1, flags=_re.S)
assert _n == 1, "DEFAULT_PRESETS 未替换"

# 换用新的 localStorage key，强制让用户给的新价格生效（旧 key 数据不再覆盖）
html = html.replace("cabinet_quote_prices", "cabinet_quote_prices_v4")
# 默认房间的小项名同步为新预设名
# 默认处不要预置太多小项：每个新建空间只带 2 个主体项
html = html.replace("const base=['柜体','柜门','门铰五金','灯带'];",
                    "const base=['柜体（颗粒板）','柜门（颗粒板）'];")
# 首次打开只给 1 个示例空间，避免默认堆一堆小项
html = html.replace("const DEFAULT_ROOMS=['主卧1','次卧','餐边柜','橱柜'].map(newRoom);",
                    "const DEFAULT_ROOMS=['主卧'].map(newRoom);")
# 空房间自动补项也用新名
html = html.replace("room.items.push(newItem('柜体'));", "room.items.push(newItem('柜体（颗粒板）'));")
# reset 默认基材提示
html = html.replace("$('f_material').value='颗粒板';", "$('f_material').value='颗粒板';")
# 门型默认值：按用户要求由「平板（吸塑）」改为「平板」（含重置处）
html = html.replace('<label>门型：<input id="f_door" value="平板（吸塑）"></label>',
                    '<label>门型：<input id="f_door" value="平板"></label>')
html = html.replace("$('f_door').value='平板（吸塑）';", "$('f_door').value='平板';")
# 版本升级只补新增的默认预设项，不覆盖用户已改价格
html = html.replace("  migrateDoorMethods(presets,'cabinet_quote_presets_units_v2');\n}",
                    "  DEFAULT_PRESETS.forEach(function(dp){\n"
                    "    if(!presets.some(function(p){return p.name===dp.name;}))presets.push(Object.assign({},dp));\n"
                    "  });\n"
                    "  try{localStorage.setItem('cabinet_quote_prices_v4',JSON.stringify(presets));}catch(e){}\n"
                    "  migrateDoorMethods(presets,'cabinet_quote_presets_units_v2');\n}")

# ---------- 5. 插入识别 JS（在 init(); 之前）----------
js = r'''
// ================= 预设价格 → 报价表格 自动同步 =================
(function(){
  // 把某个预设的价格/计价方式同步到 rooms 里所有同名小项
  function syncPresetToRooms(p){
    if(!p||!p.name)return 0;
    let n=0;
    rooms.forEach(r=>r.items.forEach(it=>{
      if(String(it.name||'').trim()===p.name){
        it.price=num(p.price);
        it.method=p.method||it.method;
        n++;
      }
    }));
    return n;
  }
  function flashSync(msg){
    const tip=$('syncTip');
    if(!tip)return;
    tip.textContent=msg;tip.classList.add('show');
    clearTimeout(flashSync._t);
    flashSync._t=setTimeout(()=>tip.classList.remove('show'),2600);
  }
  // 预设区任意 input/change：价格或计价方式改动后实时同步
  const body=$('presetBody');
  if(body){
    body.addEventListener('input',e=>{
      const pk=e.target.getAttribute('data-pk'),pi=e.target.getAttribute('data-pi');
      if(pi===null||!pk)return;
      // 改价格/计价方式/名称都同步；新增预设项输入名称时，自动套到下方同名类目
      if(pk==='price'||pk==='method'||pk==='name'){
        const p=presets[+pi];
        const n=syncPresetToRooms(p);
        if(n){render();flashSync('已同步 '+n+' 处“'+p.name+'”到报价表');}
      }
    });
    body.addEventListener('change',e=>{
      const pk=e.target.getAttribute('data-pk'),pi=e.target.getAttribute('data-pi');
      if(pi===null||pk!=='method')return;
      const n=syncPresetToRooms(presets[+pi]);
      if(n){render();flashSync('已同步 '+n+' 处“'+presets[+pi].name+'”到报价表');}
    });
  }
  // 保存预设时：全量同步一次
  const saveBtn=$('savePresetBtn');
  if(saveBtn){
    const old=saveBtn.onclick;
    saveBtn.onclick=function(){
      let total=0;
      presets.forEach(p=>{total+=syncPresetToRooms(p);});
      if(old)old();
      if(total){render();flashSync('已同步 '+total+' 处小项价格到报价表');}
    };
  }
  // 供识别流程调用：用当前预设价覆盖识别出的小项价格
  window.__applyPresetsToRooms=function(targetRooms){
    let total=0;
    targetRooms.forEach(r=>r.items.forEach(it=>{
      const p=findPreset(String(it.name||'').trim());
      if(p){it.price=num(p.price);it.method=p.method||it.method;total++;}
    }));
    return total;
  };

  // 业务联动：手动添加某小项时，自动补充关联小项
  // 抽屉→导轨；灯带→电源适配器+开关。链式补充：若补充项本身有联动也会继续处理。
  // 名称必须与「小项价格预设」一致，否则联动补出的项取不到预设价
  const LINKAGE_MAP={
    '抽屉':[{name:'普通标配导轨',tip:'有抽屉必有导轨'}],
    '灯带':[{name:'电源适配器',tip:'有灯带需配电源适配器'},{name:'触摸开关',tip:'有灯带需配触摸开关'}]
  };
  let pendingAdd=null;
  // 捕获阶段：在输入框被原 handler 清空前读取名称，记录“哪个房间加了哪个小项”
  document.addEventListener('click',function(e){
    pendingAdd=null;
    const quick=e.target.closest('button[data-quickitem]');
    const addBtn=e.target.closest('button[data-act="itemAdd"]');
    let name='',r=null;
    if(quick){r=+quick.dataset.r;name=quick.dataset.quickitem;}
    else if(addBtn){r=+addBtn.dataset.r;const inp=addBtn.parentNode.querySelector('.add-item-name');name=(inp&&inp.value||'').trim();}
    if(LINKAGE_MAP[name]&&r!==null&&!isNaN(r))pendingAdd={r:r,name:name};
  },true);
  // 冒泡阶段：原 handler 已添加小项，此时补关联项
  document.addEventListener('click',function(){
    if(!pendingAdd)return;
    const {r,name}=pendingAdd;pendingAdd=null;
    setTimeout(function(){
      if(!rooms[r])return;
      let added=[];
      (LINKAGE_MAP[name]||[]).forEach(function(rule){
        const exists=rooms[r].items.some(function(it){return String(it.name||'').trim()===rule.name;});
        if(!exists){rooms[r].items.push(newItem(rule.name));added.push(rule.name);}
      });
      if(added.length){render();toast('已按联动规则补充：'+added.join('、')+'（'+LINKAGE_MAP[name].map(x=>x.tip).join('；')+'），请核对数量',3800);}
    },0);
  },false);
})();

// ================= 智能识别录入 =================
(function(){
  const aiFiles=$('aiFiles'), aiDrop=$('aiDrop'), aiList=$('aiFileList');
  let picked=[];
  function renderPicked(){
    aiList.innerHTML='';
    picked.forEach((p,i)=>{
      const d=document.createElement('div');d.className='ai-f';
      const isImg=/\.(png|jpe?g|bmp|webp|tiff?)$/i.test(p.file.name);
      const ftag=/\.dxf$/i.test(p.file.name)?'CAD':(/\.(xlsx?|csv)$/i.test(p.file.name)?'酷家乐清单':(/\.pdf$/i.test(p.file.name)?'PDF':'文件'));
      d.innerHTML=(isImg?'<img src="'+p.url+'" alt="">':'<div style="height:70px;display:flex;align-items:center;justify-content:center;color:var(--muted);font-size:11px;background:#f5ecdd;text-align:center;padding:4px">'+ftag+'</div>')
        +'<div class="fn">'+esc(p.file.name)+'</div><button class="rm" data-i="'+i+'">×</button>';
      aiList.appendChild(d);
    });
    aiList.querySelectorAll('.rm').forEach(b=>b.addEventListener('click',e=>{
      e.preventDefault();const i=+b.dataset.i;if(picked[i]&&picked[i].url)URL.revokeObjectURL(picked[i].url);
      picked.splice(i,1);renderPicked();
    }));
  }
  function addFiles(fl){
    for(const f of Array.from(fl||[])){
      if(picked.length>=40)break;
      if(picked.some(p=>p.file.name===f.name&&p.file.size===f.size))continue;
      const isImg=/\.(png|jpe?g|bmp|webp|tiff?)$/i.test(f.name);
      picked.push({file:f,url:isImg?URL.createObjectURL(f):''});
    }
    renderPicked();
  }
  aiFiles.addEventListener('change',()=>{addFiles(aiFiles.files);aiFiles.value='';});
  ['dragenter','dragover'].forEach(ev=>aiDrop.addEventListener(ev,e=>{e.preventDefault();aiDrop.classList.add('drag');}));
  ['dragleave','drop'].forEach(ev=>aiDrop.addEventListener(ev,e=>{e.preventDefault();aiDrop.classList.remove('drag');}));
  aiDrop.addEventListener('click',e=>{if(e.target!==aiFiles)aiFiles.click();});
  aiDrop.addEventListener('drop',e=>addFiles(e.dataTransfer.files));
  $('aiClearBtn').onclick=()=>{picked.forEach(p=>{if(p.url)URL.revokeObjectURL(p.url);});picked=[];renderPicked();$('aiUrls').value='';$('aiKjlUrls').value='';$('aiDesc').value='';if($('aiUnit'))$('aiUnit').value='mm';$('aiDiag').classList.remove('show');};

  function fileToDataURL(file){return new Promise(res=>{const r=new FileReader();r.onload=()=>res(r.result);r.readAsDataURL(file);});}

  $('aiBtn').onclick=async()=>{
    const urls=$('aiUrls').value.split(/[\n,，]+/).map(s=>s.trim()).filter(Boolean);
    const kjlUrls=$('aiKjlUrls').value.split(/[\n,，]+/).map(s=>s.trim()).filter(Boolean);
    if(!picked.length&&!urls.length&&!kjlUrls.length){toast('请上传图片/CAD/酷家乐清单，或粘贴效果图 / 酷家乐链接');return;}
    const btn=$('aiBtn');btn.disabled=true;btn.innerHTML='<span class="spin"></span>识别中…';
    // 本地图片 dataURL，用于回填示例图
    const imgMap={};
    for(const p of picked){if(p.url)imgMap[p.file.name]=await fileToDataURL(p.file);}

    const fd=new FormData();
    picked.forEach(p=>fd.append('files',p.file));
    urls.forEach((u,i)=>fd.append('url_'+i,u));
    if(kjlUrls.length)fd.append('kujiale_urls',JSON.stringify(kjlUrls));
    fd.append('unit',$('aiUnit')?$('aiUnit').value:'mm');
    fd.append('space_desc',$('aiDesc')?$('aiDesc').value:'');
    try{fd.append('prices',JSON.stringify(presets));}catch(_e){}
    try{
      const res=await fetch('/api/quote/analyze',{method:'POST',body:fd});
      const data=await res.json();
      if(!res.ok)throw new Error(data.error||'识别失败');
      if(!data.rooms||!data.rooms.length){
        renderDiagnostics(data.diagnostics||[]);  // 即使失败也显示诊断，让用户看到失败原因
        toast('没识别到有效内容，请查看下方「识别诊断」的原因，或在表格里手动录入',4000);
        btn.disabled=false;btn.textContent='🤖 识别并生成报价单';return;
      }

      // 把识别的 rooms 直接设为报价器数据（保留图片、精确数值）
      const newRooms=data.rooms.map(r=>{
        const meta=r._meta||{};
        return {name:r.name,img:imgMap[meta.filename]||'',items:r.items.map(it=>({...it}))};
      });
      // 用当前小项价格预设覆盖识别出的默认价（预设优先）
      const syncN=(window.__applyPresetsToRooms?window.__applyPresetsToRooms(newRooms):0);
      rooms=newRooms;
      render();
      // 同步“文字快速录入”框，方便用户查看/复制文本版
      const text=newRooms.map(r=>'#'+r.name+'\n'+r.items.map(it=>{
        let u='';if(it.method==='meter')u=' '+fmtQty(it.width)+'米';else if(it.method==='piece')u=' '+fmtQty(it.width)+'个';else u=' '+dimText(it.width)+'×'+dimText(it.height);
        return it.name+u+' '+it.price;
      }).join('\n')).join('\n');
      $('quickInput').value=text;
      // 用识别到的基材/颜色更新报价头信息
      const mats=[...new Set(data.rooms.map(r=>(r._meta&&r._meta.material)||'').filter(Boolean))];
      if(mats.length&&$('f_material'))$('f_material').value=mats.join('/');
      renderDiagnostics(data.diagnostics||[]);
      let tip='已生成 '+newRooms.length+' 个空间，请在下方表格核对修改（图片已附到对应空间）';
      if(syncN)tip+='；已按小项价格预设同步 '+syncN+' 处单价';
      const warns=data.size_warnings||[];
      if(warns.length)tip+='；⚠ 有 '+warns.length+' 个空间尺寸偏大，请在下方表格手动更改（详见识别诊断）';
      toast(tip,warns.length?6500:4000);
      $('quoteTable').scrollIntoView({behavior:'smooth',block:'start'});
    }catch(e){toast('识别失败：'+e.message,4000);}
    finally{btn.disabled=false;btn.textContent='🤖 识别并生成报价单';}
  };

  function renderDiagnostics(diags){
    const box=$('aiDiagList');box.innerHTML='';
    diags.forEach(d=>{
      const div=document.createElement('div');div.className='diag-item';
      if(d.merge_note){
        div.innerHTML='<div class="dh"><b>'+esc(d.filename||'去重')+'</b><span class="diag-tag">'+esc(d.space)+'</span></div>'
          +'<div class="linkage-tip">'+esc(d.merge_note)+'</div>';
      }else if(d.size_warning){
        div.innerHTML='<div class="dh"><b>'+esc(d.filename||'尺寸偏大')+'</b><span class="diag-tag">'+esc(d.space||'')+'</span>'
          +'<span class="diag-tag warn">需人工核对</span></div>'
          +'<div class="size-warn">⚠ '+esc(d.size_warning)+'</div>'
          +'<div style="margin-top:4px;color:var(--muted)">请在下方报价表格对应空间，按实际图纸把宽/高数值改正。</div>';
      }else if(d.source_note){
        div.innerHTML='<div class="dh"><b>'+esc(d.filename||'来源')+'</b><span class="diag-tag">'+esc(d.space||'')+'</span></div>'
          +'<div class="linkage-tip">'+esc(d.source_note)+'</div>';
      }else if(d.error){
        div.innerHTML='<div class="dh"><b>'+esc(d.filename||'链接')+'</b><span class="diag-tag err">失败</span></div><div>'+esc(d.error)+'</div>';
      }else{
        const conf={high:'高',medium:'中',low:'低',none:'无'}[d.confidence]||'?';
        const confCls=d.confidence==='high'?'good':(d.confidence==='medium'?'warn':'err');
        const dim=d.dim_mm||{};
        const dimtxt=[dim.width?'宽'+dim.width:null,dim.height?'高'+dim.height:null,dim.depth?'深'+dim.depth:null].filter(Boolean).join(' / ')||'未识别到尺寸';
        div.innerHTML='<div class="dh"><b>'+esc(d.filename)+'</b><span class="diag-tag">'+esc(d.space)+'</span>'
          +'<span class="diag-tag '+confCls+'">置信度'+conf+'</span></div>'
          +'<div>'+esc(dimtxt)+' mm'+(d.color?' · 颜色 '+esc(d.color):'')+(d.material?' · 基材 '+esc(d.material):'')+'</div>'
          +'<div style="margin-top:3px;color:var(--primary)">构件：'+esc((d.detected||[]).join('、')||'无')+'</div>'
          +(d.dim_source_note?'<div class="linkage-tip">📐 '+esc(d.dim_source_note)+'</div>':'')
          +((d.linkage_notes||[]).length?'<div class="linkage-tip">⚠ '+esc(d.linkage_notes.join('；'))+'</div>':'')
          +(d.ocr_text?'<div class="ocr">图上文字：'+esc(d.ocr_text)+'</div>':'');
      }
      box.appendChild(div);
    });
    $('aiDiag').classList.add('show');
  }
})();

'''
html = html.replace("init();\n</script>", js + "init();\n</script>", 1)

with open(DST, "w", encoding="utf-8") as f:
    f.write(html)
print("已生成:", DST, "大小:", round(os.path.getsize(DST) / 1024, 1), "KB")
