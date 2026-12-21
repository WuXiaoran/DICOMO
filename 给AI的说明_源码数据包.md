# DICOMO 交期订单看板 · 源码数据包交接说明

> 打包日期：2026-12-21
> 用途：把本压缩包交给其他软件 / 豆包 / 新的 WorkBuddy 会话，即可直接阅读源码、继续修改功能，**不影响现有已发布版本**。

---

## 一、包内结构

```
DICOMO交期订单看板_源码数据包/
├── 给AI的说明_源码数据包.md      ← 本文件（数据结构、修改指引）
├── 交期订单看板_使用说明.md      ← 功能与操作说明（含最新第九节）
├── 柜体报价工具_交接卡.md        ← 历史交接与踩坑记录
└── cabinet-checker/              ← Flask 项目源码（可直接运行）
    ├── app.py                    ← 应用入口，注册看板 Blueprint / 报价页路由
    ├── board.py                  ← 看板后端（核心：API、分组、图片、导出、校验）
    ├── board_data.json           ← 全部业务数据（订单 / 门店 / 标签 / 设计师 / 回收站…）
    ├── templates/
    │   ├── board_admin.html      ← 管理端（在线编辑）页面，含全部前端逻辑
    │   └── board.html            ← 客户端（发客户）页面
    ├── static/
    │   ├── dicomo_logo.png       ← 生成图片用的品牌 logo
    │   ├── board_img/            ← 订单附图（board_data.json 里 image 字段引用）
    │   └── board_gen/            ← 运行时自动生成的图片/表格（本包未带，运行后自动生成）
    ├── vendor/                   ← 报价页所需的本地前端库（pdf.js、xlsx 等）
    ├── requirements.txt
    ├── deploy_oracle.sh          ← Oracle 免费服务器部署脚本
    └── 其余 .py                  ← 智能报价模块（quote_ai.py 等，与看板并存）
```

---

## 二、如何本地运行

```bash
cd cabinet-checker
pip install -r requirements.txt
python app.py
```

- 默认端口 `5000`
- 入口（需带 sharecode 或缺省的代理参数）：
  - 客户端：`/board?sharecode=VJ74SJJEVZ`
  - 管理端：`/board/admin?sharecode=VJ74SJJEVZ`
  - 智能报价：`/quote?sharecode=VJ74SJJEVZ`
- 管理密码：`admin888`；门店代码：`DX250014`（奎屯永泰店）、`DZ260005`（吕梁离石居然店）

> 注意：`app.py` 里的 `app.secret_key` 与 `register_blueprint(board_module)` 不要改，否则看板登录会话会失效。

---

## 三、数据文件 `board_data.json` 结构

顶层键：

| 键 | 说明 |
|---|---|
| `admin_password` | 管理端登录密码 |
| `stores` | 门店列表 `[{code, name, note}]`，`code` 同时是客户端查看口令 |
| `orders` | 全部订单数组（见下） |
| `palette` | 8 组配色 `[{bg, bar, fg}]`，客户端/图片/表格共用 |
| `tags` | 分类标签 `{owner:[], supplement:[]}` |
| `designers` | 设计师标签库（字符串数组） |
| `image_titles` | 生成图片标题 `{owner, supplement}` |
| `trash` | 回收站订单（可在管理端还原） |
| `saved_at` | 最后保存时间 |

`orders` 单条记录（可空字段为空字符串）：

| 字段 | 含义 |
|---|---|
| `id` / `type` | 唯一 id；`owner`=业主订单，`supplement`=补单清单 |
| `store` | 所属门店代码 |
| `customer` / `address` | 业主名称 / 小区地址 |
| `order_no` | 订单号（标准 17 位：首字母 Y/C/M/R/B + 店铺代码8位 + 年月YYMM + 顺序号4位） |
| `cabinet` | 柜型 / 柜型名称 |
| `designer` | 设计师 |
| `progress` | 板件进度状态 |
| `finance_date` / `estimate_date` | 财务入账 / 预估完工 |
| `ship_date` / `logistics` | 发货时间 / 物流单号 |
| `short_ship` / `owe_items` / `ship2_date` / `logistics2` | 欠货发、还欠什么、补发时间、补发物流 |
| `same_batch` | 设置同发 |
| `image` | 订单附图文件名（对应 `static/board_img/`） |
| `hidden` | 手动隐藏标记 |
| `check_status` / `check_time` / `check_reason` | 订单号检测状态 / 时间 / 原因 |
| `order_type` / `parsed_store` / `order_year` / `order_month` / `order_ym` / `order_seq` | 订单号解析结果（检测通过时回写） |

**发货状态是派生的，不要直接写 `ship_status` 字段**：后端 `ship_status(o)` 按是否填物流/发货时间自动判定「已发货 / 已发货（欠货发）」，前端 `shipStatusOf()` 与之一致。

修改数据时请保持 JSON 格式合法、UTF-8、字段名不变；改完可直接用管理端保存，或直接编辑 `board_data.json` 后重启服务。

---

## 四、核心代码地图（改功能先看这里）

| 需求方向 | 对应位置 |
|---|---|
| 页面路由 / 鉴权 | `board.py`：`api_auth`、`api_admin_login`、`_require_admin` |
| 分组、状态、月份 | `board.py`：`group_key`、`ship_status`、`month_of`、`month_of_order`、`group_hidden` |
| 生成图片（长图/月份筛选/配色） | `board.py`：`render_board_image()`；配色函数 `assign_adjacent_colors()`（相邻 4 组不重复） |
| 合并导出 Excel / 预览 | `board.py`：`_export_sections()`、`render_board_excel()`、`api_admin_preview_excel()`、`api_admin_export_excel()` |
| 订单号解析与批量检测 | `board.py`：`parse_order_no()`、`api_admin_parse_no`、`api_admin_check_orders` |
| 快速同步 / 录入 | `board.py`：`api_admin_quick_sync`；管理端 `board_admin.html` 的 `#syncSect` 与 `doSync` |
| 聊天录入 | `chat_entry.py` 解析原文，`board.py` 的 `api_admin_chat` 处理预览、确认和撤销，管理端 `#chatPanel` 使用 `static/chat_entry.js` 和 `static/chat_entry.css`。在项目目录运行 `python -m unittest test_chat_entry`，测试使用临时数据。 |
| 管理端界面 / 表格 / 弹层 | `templates/board_admin.html`（约 92KB，样式+HTML+JS 全在一个文件） |
| 客户端界面 | `templates/board.html`（月份大项 → 业主卡片 → 订单行） |
| 管理端保存接口 | `board.py`：`api_admin_save`（只接受 `ALL_FIELDS` 里列出的字段） |

### 必须知道的坑
1. **Jinja2 注释陷阱**：模板里出现 `{#` 会被当注释起点导致整页 500，CSS/JS 中要写 `{ #...` 或避免紧邻。
2. **新增字段持久化**：新字段必须同时加入 `board.py` 的 `ALL_FIELDS`，否则管理端保存会丢字段。
3. **订单号格式**：`ORDER_NO_RE` 严格 17 位，首字母只允许 `Y/C/M/R/B`；不要自行放宽或增加规则。
4. **图片高度**：`render_board_image` 的画布高度必须用同一套 `card_height()` 推进，不能另写预算公式，否则页脚重叠。
5. **图片/表格配色**：`assign_adjacent_colors(seeds, n, window=3)` 保证相邻 4 组颜色不重复，改配色逻辑要保留该约束。
6. **修改后验证**：`python -c "import ast; ast.parse(open('board.py').read())"`；两端页面用浏览器检查无 JS 报错。

---

## 五、给 AI 的修改指令模板

> 这是 DICOMO 交期订单看板的完整源码与数据（附件压缩包）。请先阅读 `给AI的说明_源码数据包.md` 和 `交期订单看板_使用说明.md`。
> 要求：**不破坏现有功能**，只修改与需求相关的文件；改完给出修改说明和验证方法。
> 本次需求：______

---

*本数据包仅供内部使用，请勿公开分享含 `admin_password` 与门店口令的文件。*
