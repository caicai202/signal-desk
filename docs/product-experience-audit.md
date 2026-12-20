# 产品体验审计（Phase A）

- 审计对象：`caicai202/signal-desk`，线上 `https://sift.ccwu.cc`
- 审计分支：`product-experience`（自 `master` = `9d202b8` 新建）
- 审计日期：2026-12-20（UTC+8）
- 审计性质：只读。未推送时未改任何代码；未触发任何 workflow；未部署；未写生产库；未动 Cloudflare。

本文按任务书要求，把每一项结论归入五类之一：**已实现 / 部分实现 / 尚未实现 / 数据结构不支持 / 需要产品决策**。凡是从代码行为推导、没有逐条实测支撑的，标为「推断」；凡是无法观测的，标为「数据缺口」，不做补齐估计。

---

## 1. 数据来源与口径

| 数据 | 具体来源 | 覆盖 | 可信度 |
|---|---|---|---|
| 生产库只读快照 | `_prod/signal-desk-production-db-48217453905/signals.db`（workflow `Export production database`，run `48217453905`，2026-12-09T03:00Z） | 412 条 published 事件、20 篇 brief、267 个实体 | 生产真实数据，**止于 12-09** |
| 线上现况 | `https://sift.ccwu.cc` 首页 / `/latest/`（2026-12-20 09:50 实测） | 861 events | 生产真实数据，仅聚合数字 |
| 线上渲染快照 | `out_prod/`（401 events、21 briefs 的构建产物） | 页面级 HTML | 生产真实数据，**已过期**，仅用于核对模板输出 |
| 代码事实 | `src/site/generator.py`、`src/site/templates/*`、`config/site.yaml`、`src/pipeline/taxonomy.py`、`src/pipeline/briefs.py` | 当前 `master` | 代码事实 |

### 1.1 数据缺口（先讲清楚，后面所有比例都受它限制）

1. **没有 12-20 的整库快照。** 最新可下载快照是 12-09 的 412 条；线上现在是 861 条。所有「按分类的条数」都是 12-09 口径，只用于**证明结构性偏差**（来源标签 ≠ 内容主题），不用于描述今天的绝对供给量。补齐需要跑一次导出 workflow，而任务书禁止手动触发 workflow，故不补。
2. **`out_prod/` 是 401 events 时代的产物**，与线上 861 条不同步。凡涉及「页面里长什么样」的结论，我优先引代码与模板，`out_prod` 只作交叉验证。
3. **分类质量本身未经人工标注校验。** 本文使用的 `taxonomy.classify()` 是正则规则（`src/pipeline/taxonomy.py:24-109`），我只报告它的输出分布和与来源标签的偏差，不声称它准确。
4. **人工审核是否真实存在，无法从系统观测。** 见 §4.2，这是本轮最重要的一个「需要产品决策」。

---

## 2. 结论摘要

按严重度排序，每条后标注归类。

1. **深页有 37.5% 的数字，其唯一来源不在页面列出的来源里。** 20 篇 brief 共 120 个数字，75 个能对到页面列出的 8 条 dispatch，45 个只能对到未列出的 dispatch（`§4.1`）。页面却写着「Every figure above is drawn from one of these dispatches」。→ **事实性错误，P0**
2. **深页写着「reviewed by Signal Desk」，方法论页写着「checked by an editor」，而系统里没有任何审核状态。** `briefs.model` 恒为 `auto`，workflow 里没有人工环节，库里没有审核字段（`§4.2`）。→ **不可证明的声明，P0，需产品决策**
3. **全站分类用的是来源配置标签，不是内容分类。** 412 条里有 201 条内容是 chips，来源标签 chips 只有 4 条；119 条来源标签为 `tech` 的事件里 105 条实际是 chips（`§6`）。首页筛选、`/topics/` 里的事件署名、`/trending/` 的「By category」、公司页的「Coverage mix」全部受此影响。→ **数据正确性问题，P0**
4. **`/briefs/` 之外没有任何逐条引用入口，事件页也没有纠错入口。** 纠正路径只存在于 `/contact/` 正文里（`§5`、`§4.3`）。→ **部分实现**
5. **站内搜索实际只覆盖首页那 13 条。** 861 条档案里有 848 条搜不到；从任何内页按回车会被重定向回首页再过滤（`§8.1`）。→ **功能形同虚设，P0 级可用性**
6. **趋势页只有事件量柱状图，没有 7/30 天对比，没有样本量标注，零数据画成 2px 柱。** 分类条形图同样用来源标签（`§7`）。→ **未实现 + 误导性渲染**
7. **公司与主题之间有互链，但没有按类型的相关实体分区。** 公司页有「Often appears with」，主题页共用同一模板；缺「相关公司 / 相关主题」的显式分组（`§9`）。→ **部分实现**
8. **RSS 入口做得正确，newsletter 关闭时不留假表单。** 这一点不需要改（`§10`）。→ **已实现**
9. **移动端只有 CSS 断点，没有针对表格/图表/筛选的移动端结构。** `/trending/` 双栏在 900px 以下塌成单栏但图表仍按固定高度对齐；首页筛选按钮在窄屏换行后无横向滚动（`§11`）。→ **部分实现**
10. **`/about/`、`/methodology/`、`/contact/` 已存在且有实质内容，但缺独立的 Editorial Standards 与 Corrections 页**；且方法论中若干表述与系统能力不符（`§12`）。→ **部分实现 + 需产品决策**

---

## 3. 首页信息层次

**现状**（`src/site/templates/index.html`，生成逻辑 `generator.py:820-837`）

| 顺序 | 模块 | 内容 | 判断 |
|---|---|---|---|
| 1 | masthead | h1 = `site.positioning`、`site.description`、`861 events / 292 this week` | 定位句是「AI industry intelligence — deals, funding and launches」，是**品类描述**而非价值主张 |
| 2 | Featured intelligence | 1 条分析 + 3 条小卡（`analysis[:4]`） | 与 `Latest` 的区别靠 kicker 文案区分（"original analysis, built from the archive"），没有一句话说明「深挖 vs 快讯」 |
| 3 | The lead dispatch | 最新带图事件（`events[:40]` 内第一个有 `image_path`） | 「Why: …」标签来自 `lead_reason()`（`generator.py:712-719`），是模板句，不是编辑判断 |
| 4 | 订阅条 | newsletter 关闭 → RSS CTA | 已实现，见 §10 |
| 5 | Latest developments | `events[:14]` + 分类筛选按钮 | 分类按钮 = 来源标签（见 §6）；搜索框过滤的也是这 13 条（见 §8.1） |
| 6 | 侧栏 | Company intelligence / Topics / About | 公司按事件数排，只列 ≥2 条且有页面的 |
| 7 | By the numbers | 融资月度柱 + 30 天覆盖变化 | 有窗口标注（"last 30 days"），无样本量 |

**缺口**

- 首屏没有回答「这是什么、和普通 AI 新闻聚合站的区别、从哪开始」这三问。h1 是品类词，`lede` 是站点自我描述（"A searchable record of deals, launches, people and policy"），没有一句「谁该读、读完能做什么」。
- 「事件档案 / 公司情报 / 行业趋势 / 深度分析」四条主线在首屏没有并列入口，深度分析靠 1 条 lead 承担，趋势页只能从 `/data/` 或 footer 进入。
- `why_lead` 由 `category == "venture" and "$" in title` 之类的规则生成（`generator.py:712-719`），对一个「判断」标签来说依据太薄；一旦分类改成内容级，这段逻辑会连带失效，必须一起改。

→ **部分实现。** 模块顺序基本合理（分析在前的判断是对的），缺的是价值主张文案与四条主线的并列入口。

---

## 4. Deep Dive：证据链与审核表述（P0 核心）

### 4.1 证据透明度

**现状**

- 页面结构：标题 → `brief-meta`（作者/Based on N events/更新时间/回全记录）→ 正文（h2 + 段落）→ Sources 列表 → 广告 → 免责句 → 其他深页索引（`templates/brief.html`）。
- Sources 列表 = 该实体事件按发布时间倒序取前 8 条（`generator.py:894-907`，`owned[:8]`），每条含来源名、日期、标题、**原文链接**。这一点做对了。
- 正文与来源之间**没有行内关联**：没有 `[1]` 式引用，没有「这段的数字来自哪条」的映射。

**实测（12-09 快照，20 篇 brief，口径与 `briefs.py` 一致：语料 = 标题 + editor_note/so_what 的前 40 条事件）**

| 指标 | 数值 |
|---|---|
| brief 数 | 20 |
| 正文数字总数（`FIGURE_RE`） | 120 |
| 可追溯到**已列出** 8 条来源 | 75（62.5%） |
| 只能追溯到**未列出**的事件 | 45（**37.5%**） |
| 完全查不到来源 | 0 |
| 「全部数字都被列出来源覆盖」的 brief | 9 / 20 |

单篇最差：Nvidia 8 个数字全部只对到未列出的 dispatch；Megaspeed 11 个全部未列出；OpenAI 10 个里 8 个未列出。

**结论**：`brief.html` 里那句

> "Every figure above is drawn from one of these dispatches. The latest 8 of {{ brief.event_count }} tracked events are listed"

对 **37.5% 的数字是不成立的**。它不是「证据不足」，是**页面陈述与数据不符**——属于必须修的 P0，而不是体验优化。

**可行修法（不重写 LLM 系统）**

`untraced_figures()`（`briefs.py:329-340`）已经在做「数字 → 语料」的匹配，只是结果只写进运行日志。把它反过来用即可，全程不需要模型：

1. 构建期对每篇 brief 的数字做一次溯源：对每个 figure，找出该实体事件集合里含这些数字的事件，得到 `figure → event_id[]`。
2. 页面上新增「Figures and where they come from」表：数字 · 对应事件（站内链接）· 原始报道（外链）· 日期。
3. Sources 列表改为「本页引用到的全部事件」，而不是机械的「最新 8 条」；没有数字引用的事件降级为「More from this record」。
4. 把「Every figure above is drawn from one of these dispatches」改成按实测生成的分母句（例如「120 个数字中 118 个可定位到下列 dispatch」），不能定位的单独列「未能定位」——这是诚实状态，不是缺陷。

→ **部分实现**（来源列表有，数字级溯源无）→ 修法属 **已具备数据条件**。

### 4.2 编辑审核状态

**现状**

- `templates/brief.html` 末尾：`This analysis is generated from events tracked in our archive and reviewed by Signal Desk.`
- `/methodology/`（`generator.py:110-116`）：`Analysis pages are drafted by a language model from the tracked events, then checked by an editor: facts are traced back to the listed dispatches, numbers recalculated, and claims that cannot be supported are cut.`
- 系统侧：`Brief.model` 字段存在，实际值恒为 `auto`（12-09 快照 20 篇全部 `auto`；`briefs.py` 生成路径无人工环节）；表中无 `reviewed_at` / `reviewer` 之类字段；`daily.yml` 只有抓取→生成→构建→部署，没有审核闸门。

**判断**

- 「reviewed by Signal Desk」与「checked by an editor」是**对读者的事实性承诺**，而系统里没有任何东西记录过这件事。
- 按任务书 2.2 的要求，当前只允许标 `AI-assisted analysis`；`Editorially reviewed` 只有在确实经过人工审核时才能用。
- 同时，`/methodology/` 说「facts are traced back to the listed dispatches」——由 §4.1 可知这句话今天也不成立（45 个数字的来源不在 listed dispatches 里）。这是同一处缺陷的两种表述。

→ **需要产品决策**：真实流程到底是「完全自动」还是「有人过一遍」？如果有人在合并前看过，需要把它变成一个可记录的字段（谁、何时、哪一版），页面才配写 reviewed；如果实际没有，就把表述改为 AI-assisted，并删掉方法论里那句。

### 4.3 纠错机制

**现状**

- `/contact/` 页有 "Corrections" 小节，指向 GitHub Issues（`generator.py:76-79`）。
- `/methodology/` 有 "Corrections" 小节，说明「错误在底层记录上修正，改动会体现在档案与数据页」。
- 但：**事件页、深页、公司页上都没有纠错入口**；读者读到错误时，要自己找到 footer → Contact。没有任何页面级 `Report an error` 链接，也没有「本条最后更新时间」以外的可追溯痕迹。

→ **部分实现**（有政策与渠道，无页面级入口）。

### 4.4 事实 / 分析 / 推断的分层

**现状**：全部混在一段散文里，只有 h2 分节。20 篇 brief **全部**有 `What to watch` 一节（12-09 快照实测 20/20），这部分语义上就是 Implications，但页面上无标注。

**可行修法**：按小节名与已知语义做结构化标注，不用模型：
- 每个 dispatch = **Verified fact**（日期 + 来源 + 外链），这一点本来就成立；
- 正文默认标签 = **Analysis**（AI-assisted synthesis）；
- `What to watch` / `The risk` / `Bottom line` 类小节 = **Implications**（推断），页面上加视觉区分与小字说明。

→ **尚未实现**，但**数据条件已具备**（小节名稳定）。

---

## 5. 事件页（dispatch）

**现状**（`templates/event.html`）：kicker（来源标签 + 日期）→ 标题 → byline → 大图 → Our take / Why it matters → 正文 → 原文链接 → 广告 → 深挖引导 → Filed under（实体标签）→ Keep reading（6 条相关）。

**缺口**

1. kicker 用的 `event.category` 是来源标签（`§6`）。
2. 无纠错入口（`§4.3`）。
3. `noindex` 判定基于 `is_boilerplate_note()`；被 noindex 的事件页仍可访问，这点合理。
4. 「Our take」是模型生成的 editorial note，未标注 AI 参与。

→ **部分实现。**

---

## 6. 分类体系：来源标签 vs 内容分类（P0）

### 6.1 现状链路

- 入库时 `Event.category` 直接继承来源配置：`config/sources.yaml` 的 `category:` 只有 7 个值（ai 8 源、tech 11、business 3、venture 5、enterprise 4、chips 1、policy 1）。
- 生成器**只**用这一个字段：`category_counts = Counter(e.category for e in events)`（`generator.py:628`），流向 4 处：
  1. 首页筛选按钮（`index.html:80-85`）
  2. 首页/档案/公司页的 byline（`index.html:100`、`latest.html`、`entity.html`）
  3. `/trending/` 的「By category」条形图（`trending.html`）
  4. 公司页侧栏「Coverage mix」（`entity.html`）
- `taxonomy.classify()` 只在运行期被 `source_metrics.py` 用来写报告（`source_metrics.py:218`），**从不进入数据库，也从不进入站点生成**（全仓引用已核）。报告落 R2/本地文件，站点读不到。

### 6.2 实测偏差（12-09 快照，412 条 published）

| 来源标签 | 条数 | | 内容 primary | 条数 |
|---|---|---|---|---|
| ai | 128 | | chips | 201 |
| tech | 119 | | unknown | 58 |
| business | 98 | | funding | 31 |
| venture | 54 | | models | 31 |
| policy | 8 | | enterprise_ai | 28 |
| chips | 4 | | ma | 27 |
| enterprise | 1 | | talent | 12 |
| | | | 其余 6 类 | 24 合计 |

- 「来源标签 = tech」的 119 条里，内容 primary 是 chips 的 **105 条**（88%）。
- 内容口径：mention coverage 0.859、multi_label_share 0.559、mentions_per_event 1.55 —— 与 12-10 首份 v2 生产报告的量级一致，说明这批数据和线上统计同源。

**结论**：今天全站展示的「分类」是**这条新闻从哪个 feed 来**，不是**这条新闻在讲什么**。任务书 3.1 的判断在当前代码上完全成立。

### 6.3 数据结构是否支持

- **不支持把 v2 报告直接喂给站点**：报告是运行产物，不落库，站点生成时读不到（`§6.1`）。
- **但支持在构建期重算**：`classify(title, summary)` 是纯函数、无副作用、无网络、结果确定（`taxonomy.py:119-128`），而 `generator.py` 手上就有全部 `title`/`summary`。这意味着 P0 的 3.2 **不需要数据库迁移、不需要改 CI、不需要重跑 daily**，只在 `SiteGenerator.generate()` 里多算一遍即可。
- 需要固定的口径（与 v2 报告一致，避免站点与报告两套数字）：
  - `primary_categories`：一条事件一个主分类，和为 inserted（站点上即 published 总数）；
  - `mentioned_categories`：每条事件的每个命中分类各计一次，同一分类在一事件内只计一次，和可大于事件数；
  - `unknown` 只进 primary，不进 mentioned；
  - 两个 share 分母不同：`primary_share = primary/N`，`mention_rate = mentioned/N`，且页面必须写清用哪个。

→ **数据结构不支持（报告未落库）**，但 **构建期可重算**，因此 P0 可做。

### 6.4 需注意的连带影响

- 首页 `why_lead` 依赖 `category == "venture"`（`generator.py:715`）——改成内容级后 `venture` 不再是合法值，这段必须同时改（否则 lead 理由永远退化到兜底分支）。
- `event.category` 仍应保留在数据库与 JSON-LD 中吗？建议：页面上不再把它展示为「主题」，但**保留字段与历史数据**，不做回填、不做删除（避免动生产库）。

---

## 7. 趋势页与数据页

**现状**（`templates/trending.html`，`generator.py:747-781`）

| 模块 | 口径 | 问题 |
|---|---|---|
| Most tracked companies · 本月 | 当月事件数 | 有月份标注，无样本量；`maxc` 用 `or 1` 兜底，空数据也画 |
| Event volume by week | 最近 8 周（`generator.py:769-779`） | 每周窗口未在页面上写明「周一至周日 / 滚动 7 天」；最后一周是不完整周，图上无标记 |
| By category | 来源标签 | 见 §6 |
| Most active sources | top 10 来源名 | 没有「独立来源数 / 集中度」指标 |
| 30 天覆盖速度 | 最近 30 天 vs 前 30 天 | 这块口径写得最清楚（`_coverage_context`），可作范式 |

**缺口（对应任务书 3.3）**

1. 无 7 天 / 30 天**主题**变化（只有公司维度）。
2. 无「活跃 vs 升温」区分（公司维度有 rising，主题维度没有）。
3. 无样本量、无统计窗口文案（除 30 天覆盖）。
4. **零数据渲染成图形**：`funding.series` 里 `total == 0` 时高度写死 2px（`index.html:159`、`data_hub.html:24`），视觉上等于「有但很小」，而不是「无数据」。
5. 无「数据不足」状态。

→ **未实现（主题维度）** + **部分实现（公司维度）** + **误导性渲染（零值）**。

---

## 8. 信息发现与搜索

### 8.1 Archive 搜索（当前是失效的）

- 搜索框在 `base.html:243`，逻辑在 `base.html:247-264`：回车 → 若在首页则触发 `input` 事件；否则写 `sessionStorage.sd_query` 并跳到 `/`。
- 首页脚本（`index.html:183-220`）只过滤 `document.querySelectorAll('.story')` —— 而首页只渲染 `events[:14]`（`generator.py:822`），其中 1 条是 lead，故实际可搜索条目 **13 条**。
- `search_json`（含全部事件的索引，`generator.py:784-795`）仍在构建时序列化并传入 context，但**模板从未引用**（全仓 grep 确认），是死数据。
- 覆盖率：13 / 861 ≈ **1.5%**（12-09 快照下 13/412 ≈ 3.2%）。

→ **已实现的是「首页筛选器」，未实现「档案搜索」。** 任务书 4.1 的每一条（公司/主题/关键词/时间/事件类型、相关性排序、空结果状态）都还没有。

### 8.2 可用的现成条件

- 每条事件都有 `title / summary / source_name / published / entities`，`/latest/` 已渲染全量（861 条），但**无任何筛选控件**。
- 实体链接齐全（12-09：412 条里 393 条有实体链接）。
- 因此「静态站全量搜索」不需要引入服务端：可以在构建期为 `/archive/` 生成全量列表 + 客户端过滤（数据量 861 条，DOM 约 1MB 以内可接受），或按主题/公司/时间预切分页。**推断**：861 条规模下，纯前端过滤足够，不需要索引服务。

### 8.3 空结果状态

- 首页有 `#noResults`（「Nothing matches that.」），文案与行为都对。全量搜索页需要同等处理。

---

## 9. 公司与主题的关联浏览

**现状**

| 路径 | 是否存在 | 实现 |
|---|---|---|
| 事件 → 公司 | 有 | `Filed under` 标签（`event.html`，只链有页面的实体） |
| 公司 → 相关事件 | 有 | 公司页全量时间线 |
| 公司 → 相关主题 | **部分** | 「Often appears with」混排公司/人物/主题，最多 6 条（`generator.py:655-666`），且只含「有页面」的实体 |
| 主题 → 相关公司 | **部分** | 同上，主题页共用 `entity.html` |
| 公司 → 相关公司 | 有（同上混排） | 无类型分组 |
| Deep Dive → 相关事件 | 有 | Sources 8 条 + 「View full record」 |
| Deep Dive → 相关主题 | **无** | 深页没有主题维度 |

→ **部分实现。** 数据齐全（`event_entities` 关联），缺的是「按 kind 分组的 Related companies / Related topics / Related people」区块。无需新数据模型。

---

## 10. 留存入口

- **RSS / Atom**：`/feed.xml`、`/atom.xml` 存在；`base.html:11-12` 有 `<link rel=alternate>`；footer 有入口；首页与 `/briefs/` 有 RSS CTA（`index.html:66-74`）。→ **已实现**。
- **Newsletter**：`config/site.yaml:70-77` `enabled: false` → `_newsletter.html` 整体不渲染，页面回落到 RSS CTA，**不会出现假表单**。→ **已实现（且做法正确）**。
- **缺口**：没有任何「每日/每周摘要」的可见承诺或页面；RSS 的条目范围、更新节奏没有在页面上说明（feed 由 `_write_feeds` 生成，模板内未标注订阅后能拿到什么）。

→ **部分实现**（渠道有，说明与承诺缺）。按任务书 5，本阶段只做设计与可见性，不接第三方、不配密钥。

---

## 11. 移动端

- `base.html:207-234` 两个断点（900px / 600px）：首页双栏塌单栏、侧栏隐藏、分析三栏塌单列、标题字号降级、顶栏隐藏更新时间。
- **问题**
  1. 900px 以下 `aside{display:none}` —— 公司情报/主题侧栏在移动端**整块消失**，没有替代入口（首页底部有 By the numbers，但公司榜没了）。
  2. `/trending/` 的 `grid-template-columns:1fr 1fr` 在 900px 断点**没有覆盖**（该样式写在模板内联 style，不在 base 的媒体查询里），窄屏会出现两列被压缩的图表。
  3. 筛选按钮组（`index.html:80-85`）在窄屏换行，无横向滚动容器。
  4. 事件页/深页正文行宽与字号已适配（`.brief-body` 17.5px @600px），这块没问题。
  5. 表格（`/data/funding/`）无横向滚动包裹，窄屏会溢出。

→ **部分实现**（CSS 断点有，结构性问题未处理）。

**说明**：本轮无法提供真机截图，只能以 CSS 与模板结构判断；移动端视觉验收需在 PR 里附无头浏览器窄屏截图（Phase B/C 交付时补）。

---

## 12. 品牌与方法论页

| 页面 | 状态 | 问题 |
|---|---|---|
| `/about/` | 有，实质内容 | 「rebuilt every day at 06:30 UTC」与实际窗口（`14:00Z` / `21:30Z` + 2.5–5h 漂移）不符；「roughly forty publishers」对上 `TRUSTED_NAMES`(39) / `ALLOWLIST`(51) 量级接近，但不可核对，建议改成可指认的口径 |
| `/methodology/` | 有，写得比多数同类站诚实 | 但「checked by an editor」「facts are traced back to the listed dispatches」两处与系统不符（§4.1、§4.2） |
| `/contact/` | 有，含 Corrections 政策 | 只有 GitHub Issues 一个渠道 |
| Editorial Standards | **无独立页** | 内容散落在 methodology / advertise |
| Corrections | **无独立页** | 只有段落 |

另：`/advertise/` 里「Dataset licensing」承诺「date, company, category, amount where parsed」——`category` 一旦从来源标签换成内容分类，这句话的含义会变，需同步措辞。

→ **部分实现 + 需产品决策。**

---

## 13. 不能破坏的既有资产（Phase B–D 的硬约束）

- canonical / og:url 由 `request_path` 推出（`generator.py:1138-1147`），改动模板时不能绕过 `_write()`。
- 事件页默认不进 sitemap（`MIN_HUB_WORDS` 策略），公司/主题页只有过字数线才进 sitemap。新增页面要遵守同一策略。
- JSON-LD：`_site_jsonld` / `_event_jsonld` / `_entity_jsonld` / `_brief_jsonld` / `_dataset_jsonld` 五处，测试应覆盖。
- URL 形态：`page_url()` + `_redirects`（kind 变更时的旧地址重定向）。新增分类页不要占用已有 slug（`chips`、`funding`、`data-center`、`regulation` 等已被实体占用）。
- 现有 424 个测试必须保持绿（`Ran 424 tests / OK (skipped=1)` 是合并 #15 时的基线）。

---

## 14. 五类归类矩阵

| 需求 | 归类 | 依据 |
|---|---|---|
| 深页来源列表（含原文链接与日期） | 已实现 | `brief.html` Sources |
| 数字级溯源 | 尚未实现（数据条件具备） | §4.1，`untraced_figures` 已有能力 |
| 事实/分析/推断分层 | 尚未实现（数据条件具备） | §4.4，`What to watch` 稳定存在 |
| 审核状态真实表达 | **需产品决策** | §4.2 |
| 纠错入口（页面级） | 部分实现 | §4.3 |
| 内容级分类进前端 | 数据结构不支持（可构建期重算） | §6.3 |
| 分类双口径（primary / mentioned） | 尚未实现 | §6.3 |
| 趋势 7/30 天主题变化 | 尚未实现 | §7 |
| 零数据不得渲染成图形 | 未实现（且当前有误导） | §7.4 |
| 档案全量搜索 | 未实现（`/latest/` 是全量列表，无控件） | §8.1 |
| 时间/主题/公司/类型筛选 | 未实现（类型可由 taxonomy 派生） | §8 |
| 公司↔主题分组互链 | 部分实现 | §9 |
| 首页价值主张与四入口 | 部分实现 | §3 |
| RSS 可见性 | 已实现 | §10 |
| Newsletter 关闭时不留假表单 | 已实现 | §10 |
| 移动端关键布局 | 部分实现 | §11 |
| About / Methodology | 部分实现（含不符表述） | §12 |
| Editorial Standards / Corrections 独立页 | 未实现 | §12 |

---

## 15. 实施建议（Phase B 起）

**P0 顺序（建议）**

1. **分类进前端**（影响面最大，且是其他统计的地基）：在 `SiteGenerator.generate()` 里对每篇事件重算 `classify()`，产出 `event_taxonomy[event_id] = (primary, matches)`；首页筛选、byline、trending、公司页统一改用 primary；`/trending/` 与新增分类模块同时给 primary_share 与 mention_rate，并在页面写死口径。
2. **深页证据层**：数字溯源表 + Sources 改为「本页引用集合」+ 分母句；`What to watch` 标为 Implications；页面顶部加 `AI-assisted analysis` 标签。
3. **审核表述修正**：等产品决策后一并改 `brief.html` 与 `/methodology/`。
4. **纠错入口**：事件页/深页/公司页脚加 `Report an error` → `/corrections/`（新页），页内给出渠道与原则，链到 GitHub Issues。

**P1**：`/archive/` 全量搜索（前端过滤 + 时间/主题/公司/类型筛选 + 空结果态）；实体页按 kind 分组的相关区块；首页首屏文案与四入口；RSS 说明。

**P2**：`/editorial-standards/`、`/corrections/` 成页；methodology 全面对齐真实流程与当前时间窗口。

**测试计划**（对应任务书第九节）：taxonomy 主/多标签展示、share 分母与窗口、无分类事件（`unknown`）、无来源事件（无 `source_name`）、深页来源链接与数字溯源、搜索筛选组合、空结果、移动端断点渲染、SEO 元数据与内链、历史 URL 兼容。新增逻辑全部走 `tests/`，不允许用 mock 让构建「看起来成功」。

---

## 16. 需要产品方决定的问题

1. **人工审核到底存不存在？** 若存在，需要落成可记录字段（reviewer + 时间 + 版本），页面才写 `Editorially reviewed`；若不存在，深页与 methodology 的表述改为 `AI-assisted analysis`。这是唯一一个会改变页面「可信度措辞」的决策，其余都能按审计结论直接做。
2. **事件类型是否要独立字段？** 建议不新增字段，直接用 taxonomy 的 primary 派生（`funding` / `ma` / `regulation` / `models` 即融资/并购/政策/发布），避免第二套分类。
3. **`unknown`（12-09 口径 58/412，14.1%）在页面上是否单列？** 建议单列且可点，作为「未归类」入口，而不是隐藏——隐藏会让分类覆盖率看起来比实际高。
4. **`/archive/` 是否接受一次性渲染 861 条？** 纯前端方案下首屏 HTML 约增加 0.6–1 MB（推断）。若不能接受，改为按时间分段（如最近 30 天全量 + 更早按月分页）。
5. **是否保留「来源标签」作为第二维度展示？** 建议彻底从前端移除，仅保留在数据库与 JSON-LD。若要保留，必须改名（如 `feed`），否则读者会当主题读。

---

## 17. 复现命令

```powershell
# 分支与基线
git log --oneline -3 origin/master

# 分类偏差（12-09 快照，只读）
.\.venv\Scripts\python.exe $env:TEMP\sd_audit\audit_metrics.py

# 深页数字溯源（口径与 briefs.py 一致）
.\.venv\Scripts\python.exe $env:TEMP\sd_audit\figure_provenance.py

# 站点当前内容
(Invoke-WebRequest https://sift.ccwu.cc/latest/ -UseBasicParsing).Content -match "December \d+, 2026"
```

审计脚本为一次性核对工具，未入库。若需要在 Phase B 复用，应改写为 `tests/` 下的测量用例而非独立脚本。
