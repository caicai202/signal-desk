# 内容供给升级：阶段 2–3 交付与验证记录

- 分支：`content-supply-upgrade`（自 `master` = `789b5ec`）
- 日期：2026-12-10（UTC+8）
- 前序文档：`docs/content-supply-audit.md`（阶段 1 只读审计）
- 权限边界：本分支未合并、未推送 master、未触发 `daily.yml`、未写生产库、未部署、未改 Cloudflare。

---

## 1. 这一轮改了什么

| 文件 | 性质 | 作用 |
|---|---|---|
| `src/pipeline/source_metrics.py` | 新增 | 逐来源漏斗统计 + 机器可读运行报告 |
| `src/pipeline/taxonomy.py` | 新增 | 内容级题材分类（取代 `events.category` 的来源静态标签） |
| `src/pipeline/filter.py` | 改 | 抽出 `reject_reason()` / `attribute()`，保留 `filter_items()` 原行为 |
| `src/pipeline/source_quality.py` | 改 | 抽出 `credibility_reason()`，`is_credible()` 改为其薄包装；准入名单补 3 个域名 |
| `src/pipeline/fetch.py` | 改 | `dedupe_report()` 返回"被谁挤掉"的归因；`dedupe()` 行为不变 |
| `src/storage/db.py` | 改 | `save_items_detailed()` 区分"新插入"与"档案已有"；`save_items()` 行为不变 |
| `src/pipeline/run.py` | 改 | 管线串联统计；`RunReport.filtered_out` 语义与原值一致 |
| `scripts/build.py` | 改 | 打印逐来源表 + 落盘 JSON；写盘失败只警告 |
| `config/sources.yaml` | 改 | 新增 6 个经实测的来源（4 个 tier1、2 个待审 tier2） |
| `.gitignore` | 改 | 忽略 `data/run_reports/`（机器产物，样例单独提交） |
| `tests/test_source_metrics.py` | 新增 | 31 项 |
| `tests/test_supply_sources.py` | 新增 | 9 项 |

没有改动：任何发布门禁阈值（`_score` 判定逻辑、`require_judgment`、实体发布门槛）、站点模板与 IA、`daily.yml`、Cloudflare 配置。

> 修订记录（2026-12-10 第二轮）：按代码审查意见补齐题材统计的 any-mention 维度（`primary_categories` / `mentioned_categories` / `mention_stats`），报告 schema 升为 `v2`；`test_source_metrics.py` 从 24 项增至 31 项，全量 400 → **407**。原有漏斗、门禁、字段语义未变。

---

## 2. 阶段 2：统计口径（先定义，再计数）

### 2.1 互斥等式

每个抓取到的条目，在这次运行里**只落进一个**终态桶：

```
fetched = filtered + quality_rejected + duplicate_in_batch
          + duplicate_in_archive + inserted
```

| 阶段 | 定义 | 归因到 |
|---|---|---|
| `fetched` | 该来源本轮返回的条目数（含被后续丢弃的） | source_id |
| `filtered` | 内容层淘汰：噪声 / 消费电子荐股 / 摘要型 / 非拉丁文 / 无具名公司且商业信号不足 | source_id + 原因 |
| `quality_rejected` | 发布商层淘汰：黑名单 / 不在准入名单 / Google News 跳转未解析且发布商名不可信 / 企业新闻室但无 AI 信号 | source_id + 原因 |
| `duplicate_in_batch` | 本轮内同 URL 或同规范化标题 | source_id + 被谁挤掉 |
| `duplicate_in_archive` | URL 已在档案里（历史运行写入） | source_id |
| `inserted` | 本轮新写入事件（`status=draft`） | source_id + publisher |

**为什么把 `filtered` 与 `quality_rejected` 分开**：它们的修法相反。内容层淘汰多说明查询词太宽（改查询）；发布商层淘汰多说明准入名单缺域名（补名单）。阶段 1 审计里这两件事被合并成一个 `475 filtered`，无法决策。

### 2.2 `published` / `held_back` 不在等式里

发布作用于**整个草稿队列**，不只是本轮插入的行——上周的草稿可能今天才发布。所以它们单独统计，并额外记 `published_from_inserted`（本轮发布里有多少来自本轮入库）。混进等式会让"本轮漏斗"永远配不平。

### 2.3 入口与出口分开记录

`source_id` 回答"哪个入口抓到的"，`publishers` 回答"内容实际来自哪家媒体"。一条 `gn_earnings` 的条目可能实际来自 `finance.yahoo.com`；一个 `siliconangle` 直连条目实际来自 `siliconangle.com`。这正是阶段 1 发现"自家域名不在准入名单"的依据，现在每次运行都会留下它。

Google News 跳转未解析时，`publisher_domain` 如实记为 `news.google.com`，发布商名进 `unresolved_publishers`，不猜域名。

### 2.4 题材：内容级分类，允许 unknown

`taxonomy.classify(title, summary)` 输出 `(primary, matches)`：`primary` 是首个命中类，`matches` 保留全部命中（一条"美国限制 Nvidia 芯片出口"既是 chips 也是 regulation）。无任何命中返回 `unknown`，**不强行归类**，并在报告里输出 `unknown_category_share`。

这两个视角都进报告，因为回答的是不同问题：

| 字段 | 口径 | 能回答 |
|---|---|---|
| `primary_categories` | 每条入库事件只计一个主分类（首个命中）；各计数之和 = `inserted`，`share` 是占入库数的比例 | 这个站主要写什么 |
| `mentioned_categories` | 每条入库事件的所有命中分类分别计数，同一分类在一条事件里只计一次；各计数之和 = `mentions`（可以大于 `inserted`），`share` 是占**提及总数**的比例 | 哪些事件同时涉及其他题材 |

配套 `mention_stats`：`inserted`、`mentions`、`matched_items`（至少命中一类的条数）、`multi_label_items`（命中两类及以上）、`mention_coverage`（`matched_items / inserted`）、`multi_label_share`、`mentions_per_event`。`unknown` 只出现在 primary 里——它意味着"没有命中任何规则"，不属于任何"被提及的题材"，所以不计入提及数，`mention_coverage` 因此直接反映分类器的有效覆盖。

**为什么要两个视角**：只留 primary 时，"earnings 只占 0.2%"这种结论会误导——一份财报故事的标题常常以 Nvidia/芯片为主语，于是被记成 chips，earnings 只在正文语境里出现。重放样本里 `earnings` primary 为 0、mention 为 7，`international` primary 1、mention 24，`regulation` primary 3、mention 18：这些题材并没有缺席，是**不做主分类**。若要据此判断"覆盖度"，必须看 any-mention。

口径偏差仍要讲清：`chips` 规则含 `nvidia`/`gpu`，会把大量 Nvidia 相关故事吸进 chips（旧档案重算后 chips 占 48.8%）。这是有意的——它反映真实集中度，而不是均匀分布。注意 `share` 的分母不同：primary 的 share 之和为 1，mention 的 share 之和也为 1，但后者是"提及里的占比"，**不能**读成"有多少比例的事件涉及该题材"——后者要用 `mention_coverage` 与逐主题的 `mentions/inserted` 自行推算。

### 2.5 报告落盘与耐久性

- 文件：`data/run_reports/<run_id>.json`（`run_id` 优先取 `GITHUB_RUN_ID`，可直接与 Actions 运行对应）
- CI runner 是临时的，所以 `scripts/build.py` 同时把**逐来源表格打进日志**；文件写失败只输出 `::warning`，不影响构建
- 报告不含任何环境变量值（有测试断言密钥不会泄漏）

字段见 `docs/examples/run-report-sample.json`（schema `signal-desk/run-report/v2`）。

---

## 3. 阶段 2：测试

- 全量：`Ran 407 tests` / `OK (skipped=1)`
- 基线 367 → 新增 40（31 统计与分类 + 9 来源配置与准入）；其中 7 项是第二轮补的 any-mention 维度
- 唯一 skip 仍是 Windows 符号链接权限那条（Ubuntu runner 上会真实执行）

新增测试要点覆盖（对应用户验收清单）：

| 要求 | 覆盖 |
|---|---|
| 逐来源漏斗、口径互斥 | `test_every_fetched_item_lands_in_exactly_one_bucket`（断言等式与 `balanced`） |
| 重复文章 | `test_title_duplicates_are_counted_as_duplicates_not_rejections`、`test_archive_duplicate_is_its_own_bucket` |
| 质量拒绝 | `test_editorial_gates_still_hold`、`test_kept_set_matches_filter_items` |
| 空 feed | `test_empty_feed_counts_as_zero_not_as_an_error` |
| 异常来源 | `test_failed_source_keeps_its_row_and_its_error`、`test_a_source_absent_from_an_errors_does_not_lose_earlier_counts` |
| 插入失败 | `test_insert_failure_is_not_reported_as_success`（异常必须抛出，不得虚报 inserted） |
| 草稿未发布 | `test_published_and_held_back_are_separate_from_the_funnel`、`test_publishing_an_older_draft_is_attributed_to_its_source` |
| 门禁不回退 | `test_kept_set_matches_filter_items`（归因不得改变保留集合）、`test_the_allowlist_still_rejects_everything_it_did` |
| 报告含入口与 publisher | `test_entry_point_and_publisher_are_both_recorded`、`test_unresolved_google_news_publisher_is_named_not_guessed` |
| 不泄漏密钥 | `test_report_contains_no_environment_values` |
| 题材两视角 | `TestPrimaryVersusMention` 7 项：主分类每条只计一桶、提及覆盖全部命中、同一事件不重复计同一类、unknown 只进主分类不进提及、提及占比分母是提及数、次类题材"从不做主分类但出现在提及里"、该维度不影响漏斗配平 |

---

## 4. 真实运行样例

两份都由真实抓取产生（本地，`publish=False`，写入数据库副本，不触碰生产库），生成时间 2026-12-10T02:12Z / 02:13Z，schema `v2`。feed 内容随时间变化，两次生成的条数会有几条差异，属正常。

**A. 四个来源子集（验证入口与计数）** — `docs/examples/run-report-sample.json`

```
source              fetch  got  filt  qual  dupb  dupa  new  pub
cnbc_tech           ok      30    10     0     0     0   20    0
siliconangle        ok      30    10     0     0     0   20    0
gn_inference        ok      40    31     9     0     0    0    0
gn_enterprise_ai    ok      34    18    14     0     0    2    0
TOTAL                       134    69    23     0     0   42    0
topics              primary chips 12, models 8, funding 6, enterprise_ai 6 | mentioned chips 12, enterprise_ai 10, funding 10, models 8 | matched 37/42 multi 22 mentions 71
```

这 42 条里 `regulation` primary 只有 1 条，但 mention 有 7 条；`earnings` primary 0、mention 4；`international` primary 0、mention 5。只看主分类会得出"这些题材没有"的错误结论。

**B. 全部 tier1 重放（新口径基线）** — `docs/examples/run-report-tier1-replay.json`

```
22/23 sources ok · 655 items fetched · 1 error（venturebeat_ai HTTPStatusError_429）
fetched 655 = filtered 242 + quality_rejected 249
              + duplicate_in_batch 8 + duplicate_in_archive 4 + inserted 152
warnings: []
mention_stats: inserted 152 · mentions 211 · matched 125 · multi-label 62
               · coverage 0.822 · multi_label_share 0.408 · per-event 1.388
```

主分类 vs 提及（同一批 152 条入库）：

| 题材 | primary | mentioned |
|---|---|---|
| chips | 39 | 39 |
| models | 25 | 27 |
| enterprise_ai | 13 | 21 |
| funding | 13 | 22 |
| data_center | 15 | 18 |
| regulation | 3 | 18 |
| ma | 7 | 13 |
| talent | 4 | 10 |
| robotics | 3 | 8 |
| earnings | **0** | **7** |
| international | **1** | **24** |
| ai_infra | 2 | 4 |
| unknown | 27 | — |

`earnings` 与 `international` 几乎从不做主分类，却分别出现在 7 条和 24 条事件里；`regulation` 的提及是主分类的 6 倍。阶段 1 只能从 `events.category` 看到"chips 4 条"，这一步现在可以量化地解释"为什么看起来缺"。这也是 `unknown` 只进 primary 的原因：`coverage 0.822` 说明 17.8% 的入库事件没有任何规则命中。

逐来源表里能直接看到阶段 1 只能推断的差异：`gn_foundry` 40 条中 36 条是发布商层淘汰（查询词宽、来源杂），`gn_earnings` 32/40、`gn_exec` 32/40 同理；而 `cnbc_tech`/`siliconangle`/`datacenterdynamics` 的丢弃几乎全在内容层，说明问题在选题而不在媒体。

**口径提醒**：B 用的是本地开发档案副本，里面没有生产档案的历史行，所以 `duplicate_in_archive` 只有 4（生产运行通常 ~103）。这份报告证明的是**计数与归因正确**，不能当作"日新增能力"。等 CI 跑出第一份报告，才是生产基线。

---

## 5. 阶段 3：来源实测与回收

### 5.1 第一批：零抓取成本回收（只补准入名单，不加来源）

先证明"这些内容本来就在进来、只是被域名门禁挡掉"。2026-12-10 用现有 Google News 查询实时抓取一次，逐条核实文章可访问性：

| 域名 | 本次被自家查询带出的条数 | 任取一条文章 | 处置 |
|---|---|---|---|
| siliconangle.com | 24 | 200，含发布时间，标题为 AI 融资/芯片财报 | 加入准入 |
| infoq.com | 10 | 200，含发布时间，标题为工程/模型发布 | 加入准入 |
| tech.eu | 1 | 200，含发布时间，标题为欧洲 AI 基础设施融资 | 加入准入 |
| hpcwire.com | 1 | **403**（对爬虫 UA 拒绝） | 暂不加入，文章无法核实 |
| datacenterdynamics.com | 0（前一次样本 1 条） | — | 改走自有 RSS（见 5.2） |
| sifted.eu / nextplatform.com | 0（前一次样本各 1 条） | — | 留待下一轮 |

`siliconangle.com` 与 `infoq.com` 是站内**已有的 tier1 直连源**：走直连能进，走 Google News 同一条会被丢。这不是放宽标准，是修一个自相矛盾。

### 5.2 第二批：一手官源与基础设施媒体（逐个实测 RSS）

全部候选端点都真实请求过（UA 为站点爬虫标识），记录状态码、条目数、最新一条时间：

| 候选 | 结果 | 处置 |
|---|---|---|
| openai.com/news/rss.xml | 200，1,453 条，最新 2026-12-09T18:00Z | **接入 tier1**，单轮上限 20 |
| blog.google/technology/ai/rss/ | 200，20 条，最新 12-09T22:30Z | **接入 tier1**，上限 15 |
| datacenterdynamics.com/en/rss/ | 200，20 条，最新 12-09T22:33Z | **接入 tier1**，上限 20 |
| blocksandfiles.com/feed/ | 200，50 条，最新 12-09T18:58Z | **接入 tier1**，上限 20 |
| blogs.microsoft.com/feed/ | 200，10 条，最新 12-08T12:00Z | 接入但 **tier2 待审** |
| aws.amazon.com/about-aws/whats-new/recent/feed/ | 200，100 条，最新 12-09T18:44Z | 接入但 **tier2 待审** |
| nvidianews.nvidia.com/rss（及 /rss/all、/rss/news、investor rss） | 200 但返回 HTML，0 条目；investor 端点 404 | **不接入**：无公开 RSS，不写未验证爬虫 |
| anthropic.com/rss.xml | 404；`/news` 为 HTML | **不接入**：同上 |
| nextplatform.com/feed/ | 200，86 条，最新 12-08 | 下一轮（首个 14 天观察期后） |
| sifted.eu/feed | 200，24 条，最新 12-09 | 下一轮（国际批） |
| tech.eu/feed/ | 200，20 条，最新 12-09 | 本轮只补准入，不接 feed |
| asia.nikkei.com/rss/feed/nar | 200，50 条，**但条目无发布时间** | **不接入**：违反"必须有发布时间"的接入规则 |
| hpcwire.com/feed/ | 403 | **不接入** |
| about.fb.com/feed/ | 200，10 条，最新 12-09 | 暂缓：消费级内容占比高，需先有相关性闸门 |

结论：**本轮实际新增 4 个日更来源 + 2 个待审来源**，控制在"5–8 个"以内；NVIDIA / Anthropic / SEC 这类没有可用 RSS 的一手源，先不硬接——宁可缺，不写没有验证过的解析器。

### 5.3 新来源的首次真实产出

同一份本地副本上跑 4 个新增 tier1 来源（`publish=False`）：

```
openai_news            ok   20 fetched → 10 filtered, 3 quality_rejected, 7 inserted
google_blog_ai         ok   15 fetched →  4 filtered, 0 quality_rejected, 11 inserted
datacenterdynamics     ok   20 fetched →  4 filtered, 0 quality_rejected, 16 inserted
blocksandfiles         ok   20 fetched → 14 filtered, 0 quality_rejected,  6 inserted
TOTAL                       75          32 filtered, 3 quality,            40 inserted
```

内容级题材分布（这 40 条）：data_center 27.5%、unknown 22.5%、models 20%、chips 12.5%、enterprise_ai 7.5%、ma/talent/ai_infra/regulation 各 2.5%。

对照阶段 1 用同一分类器重算的旧档案 412 条：chips 48.8%、unknown 14.1%、funding 7.5%、models 7.5%、enterprise_ai 6.8%、**data_center 1.5%**、earnings 0.2%。

也就是说，**这批来源确实打在了缺口上**（数据中心类从 1.5% 变为这批样本里的 27.5%），而不是又给 Nvidia 添砖。样本只有 40 条，不能当趋势，需要 14 天观察期。

`openai_news` 的 3 条 `quality_rejected` 全部是 `vendor_no_ai_signal`——企业新闻室规则按预期拦掉了与 AI/算力无关的条目。

---

## 6. 新旧基线如何对应

| 旧口径（阶段 1，8 次运行汇总） | 值 | 新口径的位置 |
|---|---|---|
| `items fetched` | 4,658 | 同名字段，逐来源可拆 |
| `filtered` | 3,971（内容 + 发布商合并） | 拆成 `filtered` + `quality_rejected` |
| `new events` | 142 | `inserted` |
| `published` | 142 | `published`（另有 `published_from_inserted`） |
| 无 | — | `duplicate_in_batch`、`duplicate_in_archive`（旧口径里藏在 `new events` 差额里） |
| 无 | — | `publishers`、`reject_reasons`、`primary_categories`、`mentioned_categories`、`mention_stats`、`error_type` |

**重要限制（不可事后补齐）**：旧 8 次运行的日志只留聚合行，无法把那 3,971 条回填成内容层/发布商层。要得到生产侧的拆分，只能等新口径在 CI 上跑出报告。本节的重放样本（4 节 B）给出的是**同一套代码、同一批来源**下的口径演示，比例为内容层 36.9%、发布商层 38.0%（655 条口径），不含生产档案的历史重叠。

口径对应关系已写死在代码注释与测试里（`source_metrics.py` 顶部 docstring + `balanced` 断言），后续若有人改动某一段，等式测试会立刻失败。

---

## 7. 阶段 4 三个问题：现在能答到哪

**哪些来源带来真正的净新增（而不是重复抓取）？**

部分可答。旧档案 10 天贡献前四是 `gn_chips` 103、`cnbc_tech` 88、`techcrunch_ai` 66、`siliconangle` 38（合计 71.6%）；重放里 `gn_foundry`/`gn_earnings`/`gn_exec` 的 40 条中 32–36 条在发布商层就被挡掉，属于"抓得到、进不来"。"净新增/重复抓取"的准确比例需要新报告跑满 14 天——这是阶段 4 的输入，不是本轮的结论。

**哪些题材仍然明显缺失？**

data_center 1.5%、earnings 0.2%、international 0.2%（旧档案，新分类器重算）。这正是本轮 4 个来源对准的方向，但仍然只有一天样本。

但要先把口径说清：earnings 与 international 的"低"是**做主分类的比例低**。重放里 earnings primary 0 / mention 7、international primary 1 / mention 24——它们藏在别人的标题里。所以"题材缺失"要分两种：真的没有内容，还是内容被更强的题材吸走了主分类。前者要靠新来源补，后者要靠栏目与视图把它们捞出来。这个区分在阶段 2 之前做不出来。

**哪些来源的内容质量足以进入发布流程？**

未判定。40 条新入库条目还在草稿态（本地 `publish=False`，未走 LLM 重写与编辑门禁），需要人工抽样 + 一次真实运行的发布率，才能给"保留/观察/淘汰"的结论。

---

## 8. 已知风险

1. **`google_blog_ai` 通过率偏高（11/15）**：企业博客的产品文案容易满足"具名实体 + 商业信号"。它可能带来薄内容；观察期内应抽查其入库条目的最终发布率。
2. **待审 tier2 两个来源**（Microsoft blog、AWS What's New）已验证可用但未日更，因为发布说明类条目只靠实体就能过相关性闸门。提升为 tier1 前需要一次人工相关性复核。
3. **分类器偏向 chips**：`nvidia`/`gpu` 归入 chips 使旧档案 chips 占 48.8%。这是真实集中度的反映。做题材均衡评估时必须同时看 `primary_categories` 与 `mentioned_categories`：前者说"写什么"，后者说"还牵涉什么"——只读前者会把 earnings/international/regulation 误判为缺席（见 4 节 B 的对照表）。
4. **提及数的分母容易被误读**：`mentioned_categories` 的 `share` 以"全部提及"为分母，一条多题材事件会给多个题材各加 1，总数大于入库数。要回答"多少比例的事件涉及 X"，请用 `mentions / inserted` 或 `mention_coverage`，不要读 `share`。
5. **报告文件在 CI 上是临时的**：耐久副本是日志里的逐来源表（已附 `topics` 行）。若要长期留存，需要把 `data/run_reports` 纳入 R2 或 Actions artifact——属于后续决策，本轮未做。
6. **本地重放与生产不可比**：`duplicate_in_archive` 受本地档案缺失影响（4 vs 生产 ~103），不要把重放当作日产能。

---

## 9. 复现命令

```powershell
$env:SITE_URL="https://sift.ccwu.cc"
# 全量测试
.\.venv\Scripts\python.exe -m unittest discover -s tests
# 生产等价构建 + 链接图审计
.\.venv\Scripts\python.exe scripts\build.py --build-only --no-images --db "_prod\signal-desk-production-db-48217453905\signals.db" --out out_prod
.\.venv\Scripts\python.exe scripts\verify_linkgraph.py --out out_prod --min-inbound 2 --fail-on-orphans
# 真实运行（写数据库副本，不触碰生产档案）
.\.venv\Scripts\python.exe scripts\build.py --no-publish
```

本轮验证结果：`Ran 407 tests / OK (skipped=1)`；生产等价构建 503 页；链接图 `RESULT: ok`（退出 0）。

样例报告重新生成（需联网，写数据库副本）：
```powershell
.\.venv\Scripts\python.exe "$env:TEMP\sd_audit\sample_report.py"   # docs/examples/run-report-sample.json
.\.venv\Scripts\python.exe "$env:TEMP\sd_audit\replay_tier1.py"    # docs/examples/run-report-tier1-replay.json
```
这两个脚本是本地一次性工具，位于 `$env:TEMP\sd_audit\`，**不属于仓库内容**，不参与构建与 CI。`replay_tier1.py` 里那处引用旧键 `data['categories']` 的结尾打印已随之改为 `primary_categories`；即使还有同类旧引用残留，也只会影响脚本末尾的 stdout，报告 JSON 在打印之前就已落盘。

页面数 503 与阶段 1 记录的 440 不同，原因是本次快照截止 12-09 02:11Z（412 条事件），比上次审计使用的快照更新，不是改版回归。

---

## 10. 评审决定与观察期口径（2026-12-10）

合并前的人工审查给出以下决定，本节把它们写成可执行的观察口径，避免 14 天里口径漂移：

1. **Microsoft Blog / AWS What's New 保持 `tier: 2`**，不升日更。抓取成功不等于值得发布：发布说明与营销文案可能仅凭实体命中就通过相关性闸门。升级前需要一次受控抽样（人工判断入库条目是否具备"新事实/发布/商业进展"）。
2. **`venturebeat_ai`、`gn_data_cloud`、`gn_earnings`、`gn_enterprise_ai` 观察 14 天，期间不改查询、不改门禁。** 每个源记录：`fetched`、`filtered`、`quality_rejected`、`duplicate_in_batch`、`duplicate_in_archive`、`inserted`、`published`、`error_type`——这些字段报告里都有，直接取用，不要另行统计。
3. **`venturebeat_ai` 的 429 记为可用性问题（`HTTPStatusError_429`），不得与"查询没有相关结果"混为一谈。** 前者要修抓取（退避/频率/UA），后者才需要改查询词；两者的处置方向相反。
4. **实体噪音与实体深页质量单列为下一项任务**，不与本 PR 捆绑：`Executive` 被建成 company、`chips`/`funding` 作为 topic 抢占权重、地名与动作词误建、226 个 <3 事件的实体。该任务需要独立的验收标准与回滚方案（涉及关联关系与页面表现），且应在阶段 2 统计与阶段 3 来源变化先跑出稳定数据之后再做。

**观察期不允许的操作**：为提高数据获取速度手动触发 `daily.yml`（会进入生产部署流程）、在观察期内同时改查询与门禁（改了就说不清改善来自哪里）、以重放报告代替生产运行（本地档案缺历史行，`duplicate_in_archive` 不可比）。

**起算点**：14 天从合并后生产运行产出第一份 v2 报告开始计时（`run_id` = 该次 `GITHUB_RUN_ID`），不以本地重放或本文档的样例为起点。本地重放只用于验证统计逻辑本身。
