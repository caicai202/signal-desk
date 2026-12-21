# Signal Desk

面向美国/英国读者的 AI 产业商业资讯站，以「可检索的事件数据库」形态做 SEO，靠 Google AdSense 变现。

一条完整的流水线：**采集 → 去重 → 实体抽取 → AI 原创化 → 静态站生成**。

## 技术栈

| 层 | 选型 | 理由 |
|---|---|---|
| 采集 | Python + httpx + feedparser + GDELT/HN API | 信息源生态最成熟，无需 API key 也能覆盖 20 个源 |
| 存储 | SQLAlchemy + SQLite（生产可切 Postgres） | 结构化事件/实体，便于长尾实体页聚合 |
| 处理 | 实体词典 + 自动发现 + 云端免密钥 LLM 重写 + 内容筛选 | 无需 API key，8 路并发重写；离线也可兜底 |
| 配图 | 抓原文 og:image，存本地持久目录 | 不热链、不被追踪，原站改版也不丢图 |
| 发布 | Jinja2 静态 HTML | 无前端构建、SEO 友好、schema.org JSON-LD 内嵌 |

## 快速开始

```bash
cd news-intel
python -m venv .venv
# Windows:
.venv/Scripts/python.exe -m pip install -r requirements.txt
# macOS/Linux:
.venv/bin/pip install -r requirements.txt

# 离线演示（用种子数据，无需网络）
python scripts/build.py --seed

# 真实采集（默认只跑 tier 1 的 AI 商业源，约 12 个）
python scripts/build.py

# 只跑指定源（含 tier 2 的社区/综合源）
python scripts/build.py --ids techcrunch hackernews the_register

# 跳过 og:image 抓取
python scripts/build.py --no-images

# 只重新生成站点（不采集、不抓图）
python scripts/build.py --build-only --no-images
```

源按 `tier` 分层：`tier: 1` 是定向 AI 商业源（Crunchbase、TechCrunch AI、Google News 定向搜索），默认运行；`tier: 2` 是社区/综合/讽刺源（Hacker News、The Register 等），需 `--ids` 显式启用——它们质量太杂，不适合做头条。

生成结果在 `out/`，用任意静态服务器打开：

```bash
.venv/Scripts/python.exe -m http.server 8000 -d out
# 访问 http://localhost:8000
```

## 开启 AI 重写

默认走 **WorkBuddy 云服务免密钥 LLM**，无需自己准备 API key。`.env` 里只需：

```
LLM_PROVIDER=cloud
LLM_MODEL=auto
CLOUD_ENDPOINT=<应用 publicConfig.endpoint>
CLOUD_ACCESS_KEY=<应用 publicConfig.publishableKey>
```

`auto` 会自动路由到可用模型（当前是 glm-5.3-flash）。调用走流式 SSE，8 路并发，40 条约 70 秒。也支持 `openai` / `deepseek`（填 `LLM_API_KEY` + `LLM_BASE_URL`）。没有云配置时使用离线启发式兜底，保证流程可验证。

## 配图（og:image）与 Google News 链接解码

`python scripts/build.py` 会自动抓取原文的 og:image（并发 16 路），存到 `data/images/` 持久目录。生成器每次清空 `out/` 后会把持久图片复制进去，不会丢失。头条优先选最近 40 条里有配图的事件，保证首屏有视觉锚点。

Google News 的 `/rss/articles/CBMi...` 是加密跳转链接，既抓不到原站图片，也让事件页的"Original report"指向 Google 而非发布方。`src/sources/gnews_decode.py` 解决这个问题：

- 旧版 token 离线解码（protobuf 里含明文 URL，零网络请求）
- 新版 `AU_yqL` token 用 `googlenewsdecoder` 包走一次批量 `batchexecute` RPC（整个 feed 一次请求，避免 429）
- 解码后把 `Item.url` 换成原站 URL，并重算 `Item.id`（用 URL 哈希做主键）
- 任何失败都保留原 Google URL，不影响采集

效果：云端配图从 4 张提升到 22 张，所有事件页的原文链接都指向发布方原站。注意 URL 改变会让同批事件在首次迁移时被当作新事件重算一次 ID，之后稳定。

## 上线前要做的事

1. **域名与主机**：Cloudflare Pages / Netlify / Vercel 均可托管静态站，零成本起步。
2. **AdSense**：`config/site.yaml` 里把 `adsense.enabled` 设为 true，填入真实 publisher ID 和广告位 ID。申请 AdSense 前先攒够 30–50 篇原创内容。
3. **定时运行**：用 cron / GitHub Actions 每天跑 `python scripts/build.py`，再把 `out/` 部署。
4. **数据库切换**：量起来后把 `Database` 的 SQLite URL 换成 Postgres，其余代码不变。

## 编辑声音（去 AI 味）

用户反馈"一看就是 AI 做的"。根因有两处，均已处理：

1. **内容**：原来每条下面是一句通用套话（"The financing environment for AI companies remains a key signal..."）——正确但零信息量。现在引入 `editor_note` 字段，由真人编辑写有判断的手记（带具体数字、态度、反直觉观点），流水线优先采用，LLM/离线生成只作兜底。
2. **视觉**：原来卡片套卡片、统一圆角、eyebrow 标签泛滥、完美对称。现在改成报纸式排版——横线分隔、衬线斜体手记、紧凑资讯流、编辑署名、去掉装饰性卡片。

## 对标改进（Techmeme / Crunchbase / Exploding Topics）

用户要求"都抄"，三项已落地：

1. **实体页做厚**（Crunchbase 式）：公司/人物/主题页现在有统计卡片（事件数、首末记录日期、类别数）、月度活动条形图、Coverage mix、Often appears with 关联实体。
2. **排序理由外显**（Techmeme 式）：头条显示 `Why: ...` 判断理由和 `N outlets on this company` 跟进媒体数，编辑判断透明化。
3. **趋势数据页**（Exploding Topics 式）：新增 `/trending/`，含热门公司排名、周度事件量、类别占比、活跃媒体。纯静态 HTML，全部可索引进 sitemap。

## 留存设计（首版之后重做）

首版只是信息列表，留不住人。现在加了四类留存机制：

- **编辑判断感**：Today's lead 头条精选 + 每日简报时间戳，让用户一眼看到"今天值得看什么"。
- **主动探索**：客户端搜索 + 类别筛选（无需后端），侧栏"Most tracked"趋势公司榜。
- **回来的理由**：首屏订阅框（邮件留存）；每天定时更新形成阅读习惯。
- **访问深度**：事件页底部"Related dispatches"，把单篇阅读引导到同一实体的历史记录。
- **视觉**：从深色脚手架换成亮色编辑部风格（Newsreader 衬线标题 + DM Sans 正文），新闻阅读场景留存更好。

## 深度综述页（Deep dives）

`/briefs/` 是为高频实体生成的原创深度分析——每篇 1100–1500 词，基于该实体在档案里的所有事件和编辑手记，由 LLM 综合成**一个明确判断**，而非事件罗列。这是真正能立住 E-E-A-T、吃长尾搜索流量的资产。

- `src/pipeline/briefs.py`：事件数 ≥5 的公司/人物/真实话题才能生成，每轮最多 18 篇（`MAX_ENTITIES`），排除普通词碎片和媒体机构（它们是被报道方而非事件主体）
- **智能刷新**：新增不足 20 条（`REGEN_THRESHOLD`）且旧文仍过门禁就标记 `current` 复用——日常运行不重复烧 token，也不会让同一个 URL 三天换一次标题
- **标题锁定**：刷新时用 `TITLE_LOCK_HINT` 保持已发布标题，除非新事件真的推翻了原判断
- **差异化**：两篇覆盖同一批事件的档案（公司与 CEO）会被 `DUPLICATE_OVERLAP` 判重；部分重叠时追加指令逼出各自独有的角度
- **质量门禁**：字数 <900、小节标题 <3 个都会触发一次补写；两次仍不达标则记录 `short` / `flat` 而不是静默丢弃
- `/briefs/index.html` 索引页 + 每篇带 JSON-LD（Article + about entity）、实体页交叉链接
- 构建时加 `--briefs` 启用；workflow 已默认开启

### 证据层（2026-12-09）

深页里的数字必须能回溯到事件，否则读者无从核对：

- 送进 prompt 的每条事件带**日期 + 媒体名**（`2026-12-03 · Bloomberg: 标题 — 编辑判断`），并要求模型在正文里第一次引用具体数字时点名媒体和日期
- 页面底部渲染 **Sources** 清单：最新 8 条出处（媒体、日期、标题、原文链接）+ 剩余条数指向实体全集页
- `untraced_figures()` 扫描正文数字，凡在来源文本里找不到的（`$2.1 billion`、`30%`）写进运行报告 `{key}:figures`——只报告不拦截，因为两个引用数字做算术同样会落进来，需要人看一眼而不是直接毙掉

## 运行健康信号（`[health]`）

Actions 显示绿色只说明作业跑完了，不说明今天有内容。`src/pipeline/health.py` 把一轮运行的数字翻成一两句人话，构建末尾输出一行 `[health] ...`，在 Actions 里同时发 `::warning::` 注解（不改变退出码，避免因源站抖动挡住已经构建好的档案发布）：

- 源大面积失败（≥25%）
- 本轮 0 条新事件（偶尔正常，连着两天就是信源枯竭）
- 抓到事件但 0 条发布——基本等于 LLM 掉线
- 判断门禁拦下一半以上——改写层在产套话
- 深页数字不可追溯
- 页面数异常偏少

## 来源质量门禁

Google News 聚合了成千上万家媒体，其中大量是改写通稿的 SEO 内容农场（wisevoter、kalkinemedia、247wallst、biggo 等）。让它们进入"事件数据库"会直接毁掉可信度。`src/pipeline/source_quality.py` 处理这个问题：

- **白名单**：可信发布商（通讯社、主流财经/科技媒体、一手来源），域名匹配支持子域
- **黑名单**：明确识别的内容农场与聚合站
- **按域名判定，不按 source_id 判定**：旧库里的条目 `source_id` 统一是 `archive`，拿它判断会让所有历史条目绕过门禁；现在先从 URL 解出域名，解不出才退回发布商名称
- **未解码的 Google 链接不再默认放行**：域名解析失败时按 `source_name`（发布商名）比对白/黑名单，所以借未解码链接混进来的农场（Kalkine 等）会被拦住
- **厂商新闻室单独一档**：Apple Newsroom、NVIDIA Blog 这类官方号只有文章带 AI/芯片信号时才收录，避免把纯公益/招聘稿当行业事件
- **直接配置的源也要过白名单**：TechCrunch、CNBC、Crunchbase、MIT TR 等在 `config/sources.yaml` 里人工挑过，域名本身在白名单内才放行

实际效果：308 条采集 → 192 条被过滤（62%），只留 113 条高质量事件。线上抽样验证：40/40 来自可信源，0 个低质量域名。域名清单在 `src/pipeline/source_quality.py` 顶部，可直接增删。

## SEO 质量控制

- **实体页门槛**：只有关联 2 条以上事件的实体才生成独立档案页并进 sitemap。单事件实体的档案页是薄内容，会被 Google 判定为低价值；它们仍作为标签出现在事件页上。
- **断链防护**：实体页的 "Often appears with" 和事件页的 "Filed under" 只链接到达标的实体，避免指向不存在的页面。构建后可用脚本扫描站内所有 `href` 验证，当前断链为 0。
- **实体词表**：自动发现会过滤普通形容词（funding、Chinese、American 等），避免生成 "funding 公司页" 这类荒谬页面。
- **三种归档口径**：公司 → `/companies/`，人物 → `/people/`，地理与政策概念 → `/topics/`。地名不再被当成公司页（`classify_kind` 负责），人物用人工词典兜底。
- **无扩展名规范 URL**：磁盘上的文件仍叫 `events/abc.html`（Cloudflare Pages 靠它做映射），但对外输出的站内链接、canonical、sitemap、feed/Atom、JSON-LD 一律用 `/events/abc`。原因是 Pages 会把 `/events/abc.html` 308 跳到 `/events/abc`，继续输出带后缀的链接等于给每个访客和爬虫加一跳。所有页面 URL 只能由 `pretty_path()` / `page_url()` / `entity_path()` 生成（注册为模板全局函数），模板里不写死路径；资源（图片、CSS、JS、feed、favicon、sitemap）保留真实扩展名。外部直接访问旧 `.html` 地址仍由 Cloudflare 308，属可接受行为。

验证：

```bash
python -m unittest tests.test_urls          # 13 项 URL 单测
python verify_urls.py --out out --site-url https://sift.ccwu.cc   # 本地爬虫（模拟 Pages 路由）
python verify_urls.py --remote https://signal-desk-97c.pages.dev \
    --site-url https://sift.ccwu.cc        # 线上爬虫
```

爬虫覆盖 7 项：站内链接规范、canonical 一致唯一、sitemap 无后缀且全部有效、sitemap URL 直接 200 无跳转、资源可加载、旧垃圾实体路径真 404、无重复 canonical/断链/失效收录。本地构建不含 CI 图片缓存时会如实列出缺失图片数量，并在线上模式逐一复核。

## 档案库清理（清理历史脏数据）

门禁只拦新数据，早先进库的无意义实体还会留在库里、每次构建被重新加载。`cleanup_db.py` 负责对账，默认只读：

```bash
# 1) 先看计划，不写任何东西
python cleanup_db.py data/signals.db

# 2) 确认后执行（自动备份 + 生成回滚文件，事务内校验 FK 与计数）
python cleanup_db.py data/signals.db --apply
```

它做四件事，原则是**不删有效新闻**：

| 动作 | 说明 |
|---|---|
| 概念合并 | `chip` 合并进 `chips`，关联去重，综述跟着改键 |
| kind 修正 | 地名→topic、人物→person（`Musk` 从公司页移到人物页） |
| 删除垃圾实体 | 只删实体行与提及关联，事件一条不少 |
| 重复报道合并 | 同一标题同一发布商（一条是未解码的 Google 跳转）合并，保留直链那条，关联转移过去 |

`apply` 前用 SQLite backup API 备份到 `database_backups/`，执行时在**单个事务**里先跑一遍保存点预演，计数、`PRAGMA foreign_key_check`、`integrity_check` 全部通过才提交；任一失败整笔回滚。回滚文件 `*_undo_*.json` 记录被删的每一行和新建的关联 ID，`restore_undo()` 可原样还原。

2026-12-01 对生产库实测：91 事件 / 110 实体 / 239 关联 → 90 / 91 / 210（唯一减少的事件是 Nuvacore 的重复报道），站内垃圾实体页清零，`chips` 档案页的关联事件从 11 条增至 16 条。

## 实体门禁加固（2026-12-01 线上漏网案例）

每日抓取曾生成三个低质量实体页。先只读回放生产库、确认来源，再决定修提取规则还是发布门禁，避免为消灭三个页面误杀真实实体：

| 页面 | 真实来源 | 根因 | 修法 |
|---|---|---|---|
| `/companies/install` | Bloomberg 标题 `Israel to Install 200,000 Nvidia Chips...` | 普通动词，只因标题是 Title Case 才首字母大写，`_also_lowercase` 看不到小写形式 | `COMMON_WORDS` 补 `install`（证据驱动，不是按名称猜测） |
| `/companies/york` | 发布商尾巴 `- The New York Times` | 候选 `The New York` 被 `STOPWORDS` 削掉 `The`/`New`，剩 `York`；坏行入库后又匹配 `New-York` 标题自我强化 | **修提取规则**：多词候选一旦被停用词削词就跳过（截断片段，不是名字）。**不屏蔽 `York`**——它是真实地名 |
| `/topics/acquisition` | `config/site.yaml` 里手工加的 curated topic | `derived=0` 被门禁无条件放行；名字是泛词，3 条关联全来自标题里的普通名词 | 从词表移除该条；`is_publishable_entity(..., curated=False)` 让「词表已删但库里还在」的孤儿行不再发布；`cleanup_db.py` 按当前词表删除孤儿行 |

存量 `York` 行由 `cleanup.py` 的 `TRUNCATION_ARTIFACTS` 定向清理：**只有每一条关联都能被 `New York` 这类更长的名字解释时才删**；只要有一处独立提及（如 `York-based startup`）就保留，因此不会误杀将来真正出现的 York 公司。回归测试见 `tests/test_leak_cases.py`（三个案例 + 真实公司/人物/地点/主题防误伤 + 孤儿行不渲染 + 截断片段定向清理）。

## 设计重构（实访标杆站后）

实际截图研究了 Techmeme、Stratechery、Platformer、Exploding Topics 的首页后，按观察到的真实做法重做设计系统：

- **署名前置**：每条资讯的来源与日期独立成行放在标题上方（Techmeme 式），不再和类别挤在一行灰字里。
- **链接色标题**：资讯标题改为深蓝 `#1c3d70`，砖红只留给按钮和 kicker——之前整片砖红标题是"模板感"的主要来源。
- **去掉卡片感**：列表用细线分隔、13px 紧凑内边距，编辑手记改为深灰斜体（去掉红色左边框）。
- **侧栏 The wire**：加最近 9 条快讯流（Techmeme 式），让侧栏从"3 行统计"变成有信息密度的实时流。
- **阅读页**：编辑手记改成衬线 pull quote，正文 18.5px/1.8 行高（Stratechery 式），栏目宽 720px。
- **数据页配色**：排名条与柱状图改用深蓝/墨黑，不用砖红——砖红是编辑强调色，不是数据色。

同时修了一个真实 bug：`config/site.yaml` 的 `navigation` 是顶层键，但 `Settings.load()` 没加载它，导致 `<nav>` 渲染为空、用户无法点进其他页面。已加入 `Settings.navigation` 字段并在生成器里兼容回退。

## 设计要点

- **失败隔离**：单源 429 / 502 / 超时不会中断整批采集；并发 8 路，单源 3 次指数退避重试。
- **去重**：URL 哈希 + 标题规范化双重去重。
- **实体页是护城河**：每家公司/人物/主题有独立归档页，随事件累积持续吃长尾流量。
- **价值增量**：每条事件必须经过重写层，不直接搬运原文，规避低价值内容判定。

## 云端每日自动运行（GitHub Actions + Cloudflare Pages）

`.github/workflows/daily.yml` 已配好：定时任务写在 **21:30 UTC（北京时间 05:30）**，在 GitHub 的无代理 runner 上跑完整流水线，再发布到 Cloudflare Pages。**本地代理会 502 的 7 个 Google News 定向源，在 GitHub runner 上正常。**

> **为什么不是 06:30 UTC**：GitHub 的定时任务在高峰期排队，本仓库 11-30 至 12-06 实测延迟 1h28m～13h05m，且几乎总是迟到。按 06:30 UTC（北京 14:30）申请，实际落点在 15:10～15:51 UTC——已经错过它本该领先的美国早间。提前九小时申请，队列健康时前一晚就跑完，队列拥堵时也仍落在 06:30 UTC 之前。延迟若超过 14h 再重新评估。

关键点：
- **数据库持久化**：用 `actions/cache` 按日期滚动缓存 `data/signals.db` 和 `data/images`，每天只处理新增事件，历史档案不丢、LLM 成本可控。restore 与 save 拆成两步（`cache/restore` + `cache/save`），保存前先跑 `scripts/verify_archive.py` 校验归档，部署失败也照常保存；`purge`（空库重建）同样走校验并在 pipeline 跑完后保存新快照，否则下一次又会把旧缓存恢复回来。
- **异地备份（R2）**：每日构建把快照推到 Cloudflare R2 的 `signal-desk-backups`（`daily/` 前缀），与 GitHub cache 完全解耦——cache 会被覆盖、会过期，R2 上的那份才是"昨天坏了能回滚一天"的凭据。`scripts/verify_restore.py` 会把备份真的下载回来校验表结构，不只比对文件存在。`r2-maintenance.yml` 只手动触发，负责声明 `daily/` 的三十天过期规则并打印桶里实际有哪些对象（`monthly/` 无过期规则，长期保留）。`monthly/` 只存 `signals.db` 与配套 manifest（manifest 里不含 `images_*`，并写明 `images_archived=no`）：月度快照回答的是"某个覆盖缺口从哪个月开始"，这部分信息全在库里，而图片包每天都是同样几百 MB，写进永不回收的 `monthly/` 会让它成为桶里唯一无上限增长的部分。
- **先跑门禁测试**：`python -m unittest discover -s tests`（279 项），实体词表、来源白名单、外键级联、清理计划、URL 规范化、清缓存降级、证据可追溯任何一处回归都会在部署前失败。
- **构建前对账**：`cleanup_db.py --apply` 幂等执行，干净库不写任何东西；失败只告警不阻断，渲染期门禁仍然兜底。
- **图片不重复抓**：`fetch_images` 只处理 `image_path == ""` 的事件。
- **部署后清 CDN 缓存**：`scripts/purge_cache.py` 调用 Cloudflare Cache Purge API 清掉 zone 缓存。Pages 部署只替换文件，不会主动让"已删除 URL"的旧边缘响应失效（旧垃圾实体页、改版前的 sitemap 会继续按 7 天 TTL 返回），所以部署后必须清一次。脚本优先读 `CLOUDFLARE_ZONE_ID`，否则按 `SITE_URL` 自动发现 zone；**任何失败只发 `::warning::` 并退出 0，绝不阻断部署**。
- **部署后推 IndexNow**：`scripts/indexnow.py` 把 sitemap 里的 URL POST 到 `api.indexnow.org`（Bing / Yandex / Seznam 共用）。密钥写在 `config/site.yaml` 的 `site.indexnow_key`，构建时会写出 `<key>.txt` 到站点根——IndexNow 靠这个文件验证提交方，**密钥本身就是公开的，不是秘密**。URL 列表只从 `out/sitemap.xml` 读，所以不会把索引策略挡掉的页面偷偷推给引擎。2026-12-06 首次运行返回 `HTTP 202`（已接收，密钥待对方校验）。Google 没有对应接口，仍靠 sitemap。
- **`llms.txt`**：构建时生成，给 AI 检索系统一张结构图（12 个深页 + 过 `MIN_HUB_WORDS` 的实体页 + 说明页），选取范围与 sitemap 一致。
- **MIME 事故档案**：`sift.ccwu.cc` 这个 zone 上曾有一条 Response Header Transform Rule（id `91c9ba7dfbd442ba865ae5cdc4ac7fa5`，Match `Hostname equals sift.ccwu.cc`，Action 把 `Content-Type` 改成 `text/html`），导致 `/sitemap.xml`、`/ads.txt`、`/feed.xml`、`/favicon.svg` 全部以 HTML 类型返回、Search Console 拒绝抓取 sitemap。该规则**已停用（0 active），未删除**；`_headers` 无法覆盖 zone 级 Transform Rule，只有后台能改。停用后连续多次部署四个路径的 Content-Type 均正确，规则可以安全删除；留着它的唯一代价是以后误开。
- 手动触发：GitHub 仓库 Actions 页点 "Run workflow" 可立即验证。

需要配置的 GitHub Secrets（仓库 Settings → Secrets and variables → Actions）：

| Secret | 值 |
|---|---|
| `CLOUD_ENDPOINT` | 应用 publicConfig.endpoint |
| `CLOUD_ACCESS_KEY` | 应用 publicConfig.publishableKey |
| `SITE_URL` | Cloudflare Pages 分配的域名（须与线上一致，用于 canonical 和 sitemap） |
| `ADSENSE_PUB_ID` | 真实 AdSense publisher ID（未申请可留默认占位） |
| `CLOUDFLARE_API_TOKEN` | Cloudflare API token，需 **Pages:Edit + Zone > Cache Purge**（自动发现 zone 时还需 Zone:Read） |
| `CLOUDFLARE_ACCOUNT_ID` | Cloudflare 账户 ID |
| `CLOUDFLARE_ZONE_ID` | 可选但推荐：域名概览页右侧的 Zone ID；设置后清缓存无需 Zone:Read 权限 |

> **实测（2026-12-01，run `46580825892`）**：部署用的 Pages token 只有 Pages:Edit，调用 `POST /zones/{id}/purge_cache` 返回 **HTTP 401 "Authentication error"**（Cloudflare 对 token 权限不足也可能回 401）。此时 `daily.yml` 的清缓存步骤打印带控制台路径的告警并继续，部署不受影响。修复：Cloudflare 控制台 → My Profile → API Tokens → 编辑该 token → Permissions 增加 **Zone / Cache Purge / Purge**、Zone Resources 勾选该域名（token 值不变，无需改 GitHub secret）；再配置 `CLOUDFLARE_ZONE_ID` 可省掉 Zone:Read 依赖。应急可在控制台手动 Purge Everything。
>
> **边界**：zone purge 覆盖自定义域（真实站点 `sift.ccwu.cc`）。`*.pages.dev` 是 Cloudflare 自有域、不属于该 zone，其旧 URL 边缘缓存无法由此清除，会随 7 天 TTL 自然过期；本次部署的独立 deployment URL 与源站内容均已验证为正确，不影响 canonical / sitemap / 站内链接的规范化目标。

部署成功后 Pages 项目 `signal-desk` 会自动创建，线上地址形如 `https://signal-desk-97c.pages.dev`。记得把该地址（或后续绑定的自定义域名）回填到 `SITE_URL` secret，否则 canonical 与 sitemap 会指向错误域名。首次全量构建约 7 分钟，之后缓存命中只需约 1.5 分钟、只处理当日新增事件。

上生产前把 `config/site.yaml` 的 `adsense.enabled` 设为 true 并填真实广告位 ID；Google AdSense 要求自有域名，用 Cloudflare Pages 绑定一个自定义域名再申请。

## 当前真实采集结果（2026-11-30）

清库后用 tier1 配置重跑：4/12 源成功、70 条采集 → 65 条 LLM 重写发布、56 张原图、98 个页面（断链 0）。失败的 7 个 Google News 源和 VentureBeat 429 都是本地代理/限流问题，GitHub Actions 上会恢复。

之前的记录（2026-11-27）：20 源中 11 成功、240 条事件、57 秒。

## 变现改造：从资讯流改成判断型数据库（2026-12-04）

问题不是"能不能挂 AdSense"，而是页面本身值不值得挂。改之前的状态：90 个事件页每页 370–400 词、全是同一条新闻的改写，真正有判断的只有 10 篇 briefs（占 8%）。AdSense 评审对这类页面的定性是 thin / low-value，而这套定性一旦落到站级，损伤的是整站排名，不只是广告被拒。

改造遵循一条原则：**事件流是原料，分析页和数据页才是产品。** 具体落地：

| 层 | 改动 | 位置 |
|---|---|---|
| 信息架构 | 导航首项改为 Analysis；首页首屏是 deep dive（判断句标题 + verdict 首段），事件 lead 降为 "The lead dispatch" | `config/site.yaml`、`index.html` |
| 发布门禁 | `publishing.require_judgment`：离线兜底引擎产出的条目只有类别套话，一律不发布，留在 draft 队列 | `run.py`、`rewrite.py` |
| 页面权重 | 锅炉话事件页输出 `noindex,follow`，且不进 sitemap；sitemap 优先级分层（首页 1.0 / briefs 0.9 / data 0.8 / 实体 0.6 / 事件 0.4） | `generator.py`、`sitemap.xml` |
| 数据资产 | 新增 `/data/`、`/data/funding/`（月度融资额与笔数、最大轮次）、`/data/coverage/`（公司 30 天 vs 前 30 天报道频次） | `generator.py` + 三个新模板 |
| E-E-A-T | 新增 `/methodology/`：来源、剔除规则、AI 使用披露、数字口径、更正、独立性与赞助披露 | `STATIC_PAGES` |
| 广告就绪 | 真实 publisher ID 时自动生成 `ads.txt`；占位 ID 时**不**生成（假的授权文件比没有更糟） | `ads_txt_line()` |
| 第二变现腿 | `monetization.newsletter` / `monetization.sponsor`：配了表单 action 就渲染真实订阅框，没配就回退到 RSS；brief 页带赞助位 | `_newsletter.html`、`brief.html` |
| 内链 | 每条事件页指向其所属实体的 deep dive（"The bigger picture"），把事件页的权重导向分析页 | `event.html`、`deep_slug` |

briefs 生成同时扩容：门槛 4→3 条事件、每轮上限 8→12 篇、篇幅 800–1200→1100–1500 词，并要求开头是可证伪的判断（带数字）、结尾给出可核查的观察信号；topic 也能锚定 deep dive（`chips`、`AI regulation`），但"funding"这类纯类别词被排除。

### 内容质量门禁（改完实测后补的）

第一版改造把页面结构做对了，但拿真实库跑 deep dive 时，三篇稿件暴露了三个问题，于是生成器加了四道门禁（都在 `src/pipeline/briefs.py`）：

| 门禁 | 拦的问题 | 行为 |
|---|---|---|
| `strip_meta_framing` | 模型爱用 "The most important thing to understand is that…" 开头，读者点进来先读一句自我说明 | 只处理首段、只剥一层，剥完首字母大写，段落结构保留 |
| `word_count` + `EXPAND_HINT` | 首稿 877 词就交 | 低于 900 词要求二次扩写（扩分析、不许加形容词、不许引入 EVENTS 之外的事实）；仍不足则回报 `key:short`，不静默发布 |
| `jaccard` + `is_duplicate_angle` | 证据集重叠 ≥0.7 的两篇，本质是一篇发了两次 | 事件量大的先接受，重复者记 `duplicate of <key>` 并跳过 |
| `companion_for` + `DIFFERENTIATE_HINT` | 0.3–0.7 的部分重叠：证据不同、论点相同（公司与其 CEO 最典型） | 不删页，但给后写的那篇喂一句"这一篇必须只对本人成立、用对方没用的那批事件" |

第四道是实测逼出来的：nvidia 与 jensen huang 的证据集 Jaccard 只有 0.6x，硬阈值拦不住，两篇却都在讲"治理风险"。加约束后，同一批事件产出了两个不同论点——公司篇写"三重压力同时到期"，人物篇写"他拒绝安排继任，是主动把自己做成单点故障"。

实测（本地库，`MAX_ENTITIES=3`，force 重跑）：nvidia 1193 词 / jensen huang 1245 词 / musk 1108 词，元叙述 0 处，三篇论点互不重复。

验证（本地库 65 事件）：

```bash
python -m unittest discover -s tests        # 202 项全绿（test_monetization 31 项 + test_brief_quality 17 项）
python cleanup_db.py data/signals.db --apply # 既有库 122 实体 → 78，修掉 Musk 被当成公司
python verify_urls.py --out <dir> --site-url https://sift.ccwu.cc   # 7 项检查全部通过（97 页 / 93 条 sitemap）
```

`cleanup_db.py` 会自己备份到 `database_backups/`，并以 `signals_undo_*.json` 记录可回滚的数据改动。

### 批量生产（2026-12-04 第二轮）

补内容时发现两件比"写不够"更要紧的事，都改在代码里而不是靠人工挑：

1. **旧稿会赖着不走。** `REGEN_THRESHOLD` 只数新事件，一篇 567 词的旧 dossier 只要该实体没新增 3 条事件就永远不会重写，而它恰恰在导航最显眼的位置。新增 `needs_rebuild()`：现存 brief 低于 `MIN_WORDS` 或首段带元叙述，本轮就重建，不管事件差多少。
2. **垃圾实体也在烧 LLM。** brief 候选只按事件数筛，不看这个实体最终会不会有页面，于是 `run`（Baseten 融资新闻里的动词）拿到一篇 1193 词的 dossier。候选构造现在先过 `is_publishable_entity()`，与页面渲染用同一道门。

同一轮把审计出来的 35 个抽取垃圾（`run` / `mind` / `barron's` / `chinese` / `america` …）写进 `entity_rules.hold`，每条带原因，随时可单独放行。

实数（本地库，00:00 起跑完整流水线）：

| 指标 | 值 |
|---|---|
| 事件 | 124 条（`--no-publish` 补采 59 条，改写 124/124） |
| 过发布门禁 | 120 条，4 条无判断留在 draft |
| deep dive | 14 篇，938 / 1230 / 1427 词（min / 中位 / max），元叙述 0 处 |
| 站点 | 170 页，sitemap 166 条，verify_urls 7 项全过 |

```bash
python scripts/build.py --no-publish --no-images   # 只补采，不花 LLM
python scripts/build.py --briefs --no-images       # 改写 + 门禁 + 深页 + 出站
python -m unittest discover -s tests               # 206 项
python verify_urls.py --out out --site-url https://sift.ccwu.cc
```

**还没做、需要人工决策的**：真实 AdSense publisher ID 与广告位、newsletter 服务商（Buttondown / beehiiv / MailerLite）的表单 action、EEA/UK 流量的同意管理平台（Google 认证 CMP，AdSense 对欧洲流量强制要求）。这三项都无法用代码替代。


## 2026-12-09 首页改为"编辑首页"，新增 /latest/ 与品牌实体

索引复核发现：首页是 Google 唯一认识的 URL（2026-07 抓取一次），判定为"已抓取 - 尚未编入索引"；13 个深页在 GSC 里显示"Google 无法识别此网址"。原因是发现链断裂——首页未被收录、sitemap 从未被成功读取（12-06 的 MIME 事故已修好，但 Google 尚未重读）。技术层已经没有硬伤，问题在首页本身不像一个值得收录的页面。

改动三件，全部本地、未部署：

1. **结构化数据**：首页新增一段 JSON-LD `@graph`，Organization 与 WebSite 通过 `@id` 关联，Organization 带 logo（`/logo-512.png`，构建时从 `brand/` 复制到站点根）。`sameAs` 目前**有意留空**：它的语义是"这个 URL 指向同一个实体"，而代码仓库是代码所在地，不是 Signal Desk 这个品牌的身份页，放进去属于语义错误；等有真实的品牌主页或官方资料再填，未配置时标记里完全不出现该字段。没有搜索 URL，所以不写 SearchAction——站点搜索是纯前端的，编一个 `/search?q=` 就是假声明。
2. **首页信息架构**：从"全量事件流"改成三层——Featured intelligence（4 篇深页）→ The lead dispatch + Latest developments（12 条）→ By the numbers；侧栏换成 Company intelligence / Topics / About。当天首页可见正文从 3,867 词 / 180 条内链降到约 1,000 词 / 73 条，事件链接 80 → 14。
3. **Title / Description / H1**：`site.seo_title`、`site.seo_description`、`site.positioning` 三个配置项，只被首页使用；品牌口号继续留在 `tagline` 里给顶栏和 feed 用。

配套：新增 `/latest/`（完整时间线，列出全部 dispatch，首页只放 12 条，任何被移出首页的事件都还在这一页），导航 `Latest` 指向 `/latest/`；`/latest/` 进 sitemap 但同样受 `MIN_HUB_WORDS` 约束。

测试：279 → 299（新增 `tests/test_homepage_ia.py` 20 条，锁死结构化数据、标题来源、首页选择上限、`/latest/` 完整性、canonical/sitemap/feed/ads 不受影响）。

### 发布前审计：链接图与生产快照

`scripts/verify_linkgraph.py` 读构建目录，只认静态 `<a href>`，按完整 origin（scheme + host + 有效端口）区分站内外，对每个 sitemap URL 报入站来源页面数，并分类 `DUPLICATE` / `INVALID` / `FOREIGN` / `MISSING` / `WEAK`。`--site-url`（默认取 `$SITE_URL`）是权威 origin，sitemap 不能扩张允许集合。对生产快照审计：

```bash
SITE_URL=https://sift.ccwu.cc python scripts/build.py --build-only --no-images \
  --db _prod/.../signals.db --out out_prod
SITE_URL=https://sift.ccwu.cc python scripts/verify_linkgraph.py --out out_prod \
  --min-inbound 2 --fail-on-orphans
```

`--db` 用 SQLite backup API 取一致性快照（WAL 中未 checkpoint 的事务也会包含），在临时目录副本上渲染，源库只读打开、结束后删除临时目录。

**preview 部署的预期 FOREIGN**：`--site-url` 默认是正式站 `https://sift.ccwu.cc`。如果产物其实来自 `*.pages.dev`（sitemap 写的是 preview 域），审计会报 FOREIGN——这是在说"当前构建不是正式 canonical origin"，不是链接图回归故障。此时要么不带 `--site-url` 跑（要求 sitemap 只有一个 origin），要么把这些 FOREIGN 行当预期结果读。
