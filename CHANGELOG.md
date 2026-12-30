# 更新日志

本项目自 `0.5.0` 起统一使用语义化版本（[SemVer](https://semver.org/lang/zh-CN/)）命名发布，
不再使用“第 N 期”作为版本名。历史提交信息里的“第 N 期”保留不改写，对应关系见下表。

| 版本 | 原阶段称呼 | 提交（短哈希） |
| --- | --- | --- |
| 0.1.0 | 阶段一～六（基线） | `e0fb14b` … `c9b02a6` |
| 0.2.0 | 第七期：双根 / workspace | `7d29c18` |
| 0.3.0 | 第八期：GUI 主链路 | `0af9697` |
| 0.3.1 | 第九期：vault/workspace 选择器 | `eae38ab` |
| 0.4.0 | 第十期：设备 / 夜分层 | `e8152ca` |
| 0.4.1 | 第十一期：真实进度条 | `45d0089` |
| 0.5.0 | 第十二期：主链路收敛 | `9e5d577`（提交信息已 amend 为 `release: 0.5.0`） |
| 0.7.0 | 云盘入库链路（M1/M2/M4） | 本次提交 |
| 0.7.1 | 修复：整理时叠加成品混在单帧里 | 本次提交 |
| 0.7.2 | 修复：S50/S50 Pro 机身混并 | 本次提交 |
| 0.7.3 | 修复：云盘整理残留空目录 / 回收目录错位 | 本次提交 |
| 0.7.4 | 修复：网盘同步把 staging.db 等状态文件当素材搬进回收目录 | 本次提交 |

## 0.7.4 (2026-12-30)

### 修复（工具状态文件被当成素材搬进 `_dedupe_trash`）

用户反馈：「运行云盘同步时，会产生垃圾文件进入回收站。staging.db 文件」。
用 `local` provider + 本地目录模拟网盘，在 0.7.3 上逐个复现，确认三条成因都存在：

1. **数据根落进扫描范围**：`--data-root D:\BaiduNetdisk\proj\.deepsky-studio` 后执行
   `deepsky cloud local scan D:\BaiduNetdisk`，`<数据根>/cloud/baidu/staging.db`、
   `<数据根>/cloud/local/apply_done.jsonl`、`index.db` 都进了索引；与旧数据根里同名
   同内容的副本（网盘同步拉回 / 改过数据根）触发 size+md5 判重，`plan` 标
   `DUPLICATE`，`apply --mode move` 把正在使用的 `staging.db` 搬成
   `D:\BaiduNetdisk\_dedupe_trash\staging__2efc5758.db`。代码写入点：
   `local.py` 的 `walk()` 只剪 `_dedupe_trash`，`cmd_scan` 不排除数据根。
2. **pan-cleaner 旧状态文件**：`D:\BaiduNetdisk\pan-cleaner\data\staging.db`、
   `data\index.db`、`data_backup\index.db`、项目根 `.env` 被新工具当普通素材：`scan`
   入索引（`data/staging.db` 与 `data_backup/index.db` 同内容 → 一组重复），`apply`
   搬到 `_dedupe_trash\staging__2efc5758.db` 与 `index__2efc5758.db`。`.env` 只是
   因为小于默认 1MB 阈值才没进索引（`--min-size` 调小就会进）。
3. **扫描/匹配/搬运没有排除状态文件**：与数据根无关的目录树里放两份 `staging.db`，
   `local scan/plan/apply` 直接把它当重复文件搬走；`baidu_staging._files()` 只跳过
   `_dedupe_trash`，`staging-init` 会把网盘根上的 `/seestar/staging.db` 搬进
   `/seestar/已下载/` 并登记成素材，`staging-scan` 会把
   `/seestar/待下载/S50P/staging.db` 登记为「待下载」，同名同内容副本还会进
   `_dedupe_trash`；`staging-match` 的本地候选（`_local_candidates`）同样不排除状态库。

修复：

- 新增 `src/deepsky_studio/cloud/state_files.py`：只认明确的工具文件名/扩展名
  （`staging.db`、`index.db`、`library.db` 及 `-wal/-shm/-journal`、
  `apply_done.jsonl`、`apply_failed.csv`、`dedupe_plan.csv`、`merge_plan.csv`、
  `seestar_ingest_audit.jsonl`、`seestar_ingest_plan_*.csv`、`.env`、`.tokens.json`），
  并识别回收改名后的 `<stem>__<md5>[_n]<ext>`。用户素材（`light.db`、`*.fit`、
  自定义 `*.csv`）不受影响。
- `cloud local scan`：命中状态文件只计数跳过；**数据根与扫描根重叠时直接拒绝**，
  提示把 `--data-root` 移出网盘/扫描目录。`cloud local plan` 对旧索引再过滤一次；
  `cloud local apply` 对手工 plan 里的状态文件一律跳过；`--move-to` 指向数据根也拒绝。
- `cloud baidu scan` 跳过云端状态文件（`scan_state_skipped` 计数），`baidu plan` 对旧
  索引过滤，`plan --vs-local` 的本地索引同样排除状态文件。
- `baidu_staging._files()` / `_local_candidates()` 排除状态文件；`staging-init` /
  `staging-scan` / `staging-match` 打印跳过数量；`staging-match` 在本地目录与数据根
  重叠时告警（继续执行，但状态文件已排除）。
- 新增 `deepsky cloud local check`：只读检查数据根/扫描根是否重叠、回收目录是否混入
  过状态文件，并给出可执行的恢复示例
  （`move "<回收文件>" "<数据根>/cloud/<网盘>/staging.db"`）；`cloud local scan` 结束时
  也会自动报告。工具**不会**自动移动或删除回收目录里的内容。

### 测试

- 新增 `tests/unit/cloud/test_state_files.py`（16 个用例）：构造含 `staging.db` /
  `index.db-wal` / `.env` / `apply_done.jsonl` 的目录树，断言不入索引、不写进 plan、
  `apply` 不搬运、回收目录只有用户素材；数据根在扫描根内部或扫描根在数据根内部都
  拒绝 scan；手工 plan 里的状态文件被跳过；`local check` 报告污染且不动文件；
  staging 的 init/scan/match 不搬动、不登记、不判重网盘与本地状态文件。
- 全量 `pytest`：338 passed（本 Linux 沙箱未装 PySide6，`tests/unit/gui` 整目录跳过）。

## 0.7.3 (2026-12-30)

### 修复（云盘整理会在网盘目录里留下垃圾）

用户反馈：「你在整理网盘时，会产生垃圾文件，看看为什么」。
用本地文件系统模拟网盘，构造带型号的转存目录、内容重复副本、非 FITS 文件、
空目录和已存在的 `待下载/S50P`，跑 `seestar-ingest` → `staging-scan` 复现后确认：

- **空目录**：`merge-plan` 为 source 里的每个目录都写 `MKDIR`，包括不含任何文件的
  空目录；`merge-apply` 照单创建，于是 `/seestar/待下载/S50P/<空目录>` 被留下。
  `staging-scan` 把重复文件搬去回收目录后，`待下载/<型号>/<子目录>` 也会变空但无人清理。
  这是 pan-cleaner 原实现就有的行为，迁移后落点从 `/seestar/<型号>` 变成
  `/seestar/待下载/<型号>`，空目录更显眼。
- **回收目录错位**：`staging-scan` / `staging-match` 以 `待下载` 为 root 计算回收路径，
  实际写到 `/seestar/待下载/_dedupe_trash/...`，与 README、模块文档和用户约定
  `/seestar/_dedupe_trash` 不一致。pan-cleaner 在 target 为项目目录时就存在同样的
  root 混用，迁移到 `/seestar` 后矛盾暴露。
- **未发现**：`.part`/`.tmp`/`.download` 临时文件、`-wal`/`-shm`、`.env`、计划 CSV、
  `staging.db`、隐藏标记文件都没有写进网盘目录；它们都在 `<数据根>/cloud/baidu/`。
  非 FITS 文件和重复副本属于用户素材，按设计随目录搬运 / 由去重进回收目录，不删。
- `merge-plan` 只为 MOVE/RENAME 的祖先目录写 `MKDIR`，空目录不再在 target 建壳。
- 新增 `StagingService.prune_empty_dirs(root, min_depth=2)`：搬走文件/删除文件后，
  由深到浅删除变空的子目录；保留 `待下载/<型号>`、`已下载/<型号>` 一级占位，
  以及 `_dedupe_trash` 根。
- `staging-scan` / `staging-match` / `staging-confirm` / `seestar-ingest` 结束前调用
  空目录清理；回收目录统一写到 `<target>/_dedupe_trash`。
- 修正 `staging-refresh` 首次对账把新登记文件误报「云端未找到」的问题
  （新记录 id 未计入已见集合）；已有记录按 id 更新，避免同一文件留下新旧两行。
- 版本升到 `0.7.3`（SemVer，patch：命令与目录约定不变，只修整理后的残留物）。

### 测试

- 新增回归：空 source 目录不产生 target `MKDIR`；`staging-scan` 回收目录在 target 根
  且清空 `待下载/<型号>/<空子目录>`；`staging-match` / `staging-confirm` 清空空目录；
  端到端 `seestar-ingest` + `staging-scan` 后断言网盘里没有空目录、没有
  `待下载/_dedupe_trash`、没有 `.part/.tmp/.download/.csv/.env/数据库`。
- 全量 `pytest`：322 passed（本 Linux 沙箱未装 PySide6，`tests/unit/gui` 整目录跳过）。

## 0.7.0 (2026-12-26)

合并 pan-cleaner，把「转存 → 下载 → 整理 → 筛片 → 回填」收进单一 `deepsky` 命令。
本版实现文档的 M1、M2、M4；M3（可配置整理布局）按约定暂缓，站点网盘状态不做。

### 新增（M1：合并 pan-cleaner）

- 新增 `deepsky cloud <网盘> <命令> [参数...]`，Provider 从 pan-cleaner 原样迁入
  `src/deepsky_studio/cloud/providers/`：`baidu` / `local` / `115`（预留），
  `init`、`auth`、`refresh`、`scan`、`plan`、`apply`、`merge-plan`、`merge-apply`、
  `staging-*`、`backup-merge`、`seestar-ingest` 参数保持原样。
- 网盘数据（索引、状态库、计划 CSV、审计日志、`.env`）统一放到
  `<数据根>/cloud/<网盘>/`，不再使用 pan-cleaner 的项目内 `data/` 与根目录 `.env`。
- `requests` 移入可选依赖组 `cloud`：`pip install -e ".[cloud]"`。
  未安装时 `deepsky cloud` 明确提示安装命令并返回 2，其余命令完全不受影响
  （Provider 按需导入，`deepsky` 启动不 import requests）。
- `--vs-local` 的本地索引默认指向 `<数据根>/cloud/local/index.db`。
- 迁移 pan-cleaner 的离线测试到 `tests/unit/cloud/`（不访问真实网盘、不需要 requests）。

### 新增（M2：第 1～4 步打通）

- `seestar-ingest` 落点改为 `/seestar/待下载/{型号}`（原 `/seestar/{型号}`），
  合并完成后自动对账，把文件登记进 `staging.db`，状态为「待下载」；
  与第 4 步 `staging-match` 直接衔接。
- 暂存相关命令的 `--target` 统一缺省 `/seestar`：`staging-init/scan/match/confirm/status/refresh`。
  `staging-status` 增加 `--all`（查看状态库全部 target）。
- 新增 `staging-refresh`：以云端目录为准对账状态库，识别手动把文件从「待下载」
  搬到「已下载」（同 fs_id 或同 size+md5），并报告云端已不存在的记录（保留原状态）。
  只读云端、只写本地 `staging.db`，不移动/删除网盘文件。
- `seestar-ingest` 扫描 `/seestar` 一级目录时会跳过「待下载」「已下载」，
  不再把它们当作无法识别型号的转存目录；`--root` 保留为 `--target` 的兼容别名。
- 目标目录不存在且接口无法创建时，`seestar-ingest` 明确提示先在网盘客户端创建
  `/seestar/待下载/{型号}`（对应文档 6.1 的授权限制），不再静默跳过。

### 新增（M4：筛片清单）

- 新增 `deepsky screen export [--out DIR]`：按 `library.db` 的未删除 LIGHT 帧生成
  `screen_input.csv`（新增 `group`、`group_dir` 两列）与 `screen_groups.csv`
  （组目录、帧数、目标/机身/夜与滤镜/曝光/gain/binning），默认写
  `vault/targets/screen/`。清单与库内记录逐条一致，不重读 FITS 头。
- `pi-subframe --all` 输入优先级：`--groups-csv` → 默认
  `vault/targets/screen/screen_groups.csv` → vault 组目录
  `targets/<目标>/<机身>/<夜>/<组>/` → 旧 `deliver/grouped` manifest（兼容）。
  新增 `--groups-csv`。
- 批量脚本数据里附带 `frame_paths`；模板优先读 `approved.txt`，没有时直接用清单里的帧路径。

### 变更 / 兼容

- 版本升到 `0.7.0`（SemVer，minor：新增命令与可选依赖，旧命令参数保持兼容）。
- `staging-init` 仍是 pan-cleaner 语义：首次初始化会把 target 下两个状态目录之外的
  文件移入「已下载」。新链路不需要跑它；对 `/seestar` 执行前务必先看 `--dry-run`，
  否则会把尚未归类的转存目录一起移入「已下载」。
- pan-cleaner 的用户数据不会自动迁移：`.env`、`index.db`、`staging.db` 需要手动
  从旧项目的 `data/baidu/` 与根目录 `.env` 拷到 `<数据根>/cloud/baidu/`。
- 筛片回填仍只标记判废（`EXTERNAL_REJECTED`），不删除判废帧；`--delete-rejected`
  仍要显式开启。
- `organize` 的移动模式不写库（既有行为）：第 5 步之后要跑一次
  `deepsky import --dir <vault>/targets --device ...`，否则 `screen export` 是 0 帧；
  `screen export` 在 0 帧时会直接提示该命令。
- 文档 6.2（多组筛片结果合并）不在本版范围；`cull` / `site ingest` 仍一次读一个结果文件。
- M3（`organize.layout` 可配置布局）与「站点显示网盘状态」未实现。

### 测试

- 新增云盘迁移、`deepsky cloud` 数据根与缺依赖提示、`staging-refresh` 手动搬动对账、
  `seestar-ingest` 落点与状态登记、`screen export` 列契约/删除帧过滤、`pi-subframe --all`
  的 CSV/vault/旧 manifest 三种输入；全量 `pytest`：284 passed（未装 PySide6 时 GUI 目录跳过）。

## 0.7.2 (2026-12-29)

### 修复（S50 与 S50 Pro 被归成同一台机身）

用户反馈：「这是 s50 跟 s50p 的真实文件，你的代码把 50 跟 50p 混在一起了」。
用三台真机 FITS 主头复现后确认，问题不在分辨率，而在两条链路：

1. **识别口径错**：`HeaderScanner` 只看 `INSTRUME`/`TELESCOP` 的原始字符串。老 S50 有
   `INSTRUME='Seestar S50'`，碰巧归一成 `seestar-s50`；S50 Pro / S30 Pro **没有
   `INSTRUME` 字段**，于是回落到带序列号的 `TELESCOP`，分别得到
   `s50-pro_698546af` / `s30-pro_2b592aed`——既不稳定（同型号换一台就换目录），
   也不对应任何设备画像。`CREATOR`、`FOCALLEN` 从未被读取，`NAXIS1×NAXIS2`
   只分代际（S50 Pro 与 S30 Pro 都是 2160×3840），不能用来区分。
2. **入库强制单一机身**：`deepsky import --device` 默认 `seestar-s50`，
   `organize --in-place/--index-only` 也写死 `args.device or "seestar-s50"`。
   混放素材（用户 M31 的 `seestar-s50` 目录里同时有老 S50 与 S50 Pro）入库后
   所有 session 的 `device_profile_id` 都是 `seestar-s50`，`group` / `screen` /
   `pi-subframe` 的批次键（目标+夜+机身+滤镜）随之混批，SFS 的 FWHM/像元尺度
   基准直接错掉。

- 新增 `domain/device` 机身识别（纯函数）：判据顺序
  `CREATOR` → `FOCALLEN` → `TELESCOP`（去序列号的机型前缀）→ `INSTRUME`，
  三台真机分别得到 `seestar-s50` / `seestar-s50p` / `seestar-s30p`（老 S30 预留
  `seestar-s30`）。**分辨率与 GAIN 明确不参与判机型**：S50 Pro 与 S30 Pro 在
  2160×3840 / g200 上完全相同，且分辨率会被 binning 改变。
- `ScannedFrame` 新增 `device_source`（命中判据）与 `device_evidence`（头里的机型证据）；
  `adapters/imaging.HeaderScanner` 改用该识别函数。Seestar 头但型号未收录时
  不猜，落 `unknown-device` 并在 `organize` dry-run 打印告警；非 Seestar 机身
  保留旧的 `INSTRUME/TELESCOP/CAMERA/DEVICE` 归一行为。
- 新增设备画像 `resources/profiles/seestar-s50p.yaml`、`seestar-s30p.yaml`、
  `seestar-s30.yaml`（光学参数取自实测 FITS 头；能力字段沿用同系列口径，
  `siril_sensor_preset` 未收录时留空）。`deepsky verify` 一并检查这三个文件。
- `deepsky import` 缺省改为**逐帧读 FITS 头识别**并按机身分组入库；`--device`
  仍可强制单一机身。头里完全没有机型字段（老固件/裁剪件）时按
  `--fallback-device`（默认 `seestar-s50`）兜底，并在输出里说明。
- `deepsky organize --in-place/--index-only` 同样改为逐机身分组入库；
  新增 `--fallback-device`。
- 旧索引纠偏：自动识别模式重跑 `import` 时，库内已有帧若 session 机身与头识别
  结果不一致，会迁到正确机身的 session（`frame.session_id` 改写，筛片结论与
  有效积分保留），旧 session 清空后自动删除。输出「纠正旧索引 N 帧」。
- 版本升到 `0.7.2`（SemVer，patch：命令与目录约定不变，只修识别与入库行为）。

### 已经混在一起的旧数据怎么纠正

1. 物理分流（不删文件、可回滚）：`deepsky organize --dir <vault>/targets` 先看计划
   （混放帧会被规划到 `targets/<目标>/seestar-s50p|seestar-s30p/...`），确认后加 `--yes`。
2. 库纠正：`deepsky import --dir <vault>/targets`（**不要**再加 `--device seestar-s50`）。
   同哈希帧不会重复入库，只会按 FITS 头把 session 迁到正确机身；旧空 session 自动清理。
3. 之后 `deepsky screen export` 的 `device` 列、`group`/`pi-subframe` 批次键即按真实机身隔离。
4. 若某帧头里确实没有机型字段，会按 `--fallback-device` 兜底或跳过告警；需要时用
   `--device <id>` 强制，或按 `resources/profiles/seestar-s50.yaml` 补一份画像。

### 测试

- 新增回归（真实头字段）：三机 `CREATOR` 精确映射、`FOCALLEN`/`TELESCOP`/`INSTRUME`
  兜底、S50 Pro 与 S30 Pro 同分辨率/同 Gain 仍可区分、只给分辨率/Gain 判为未知、
  未知 Seestar 型号不猜、非 Seestar 头保留旧 id；扫描落位三个 `<机身>` 层级；
  CLI 自动入库分三个 session、旧库强制合并后重导入逐帧纠偏并清理空 session、
  未知型号跳过告警、organize 计划/执行分三个机身目录。
- 全量 `pytest`：317 passed（本 Linux 沙箱未装 PySide6，`tests/unit/gui` 整目录跳过）。

## 0.7.1 (2026-12-26)

### 修复（整理时叠加成品混在单帧里）

用户反馈：「你是不是整理的时候，没有把叠加后的文件分开。混在单帧里了」。
核实属实：`organize` 只读目标/夜/机身/滤镜/曝光/gain/bin，**完全不识别帧类型**
（`IMAGETYP` 从未被读取），叠加成品因此和单帧落进同一个
`targets/<目标>/<机身>/<夜>/<组>/`；入库也一律写 `role='LIGHT'`，把叠加件算成单帧
计入 session 帧数、有效积分与筛片清单。

- 新增帧类型识别 `adapters/imaging.detect_frame_type`（纯函数）：FITS 头
  `IMAGETYP`（`MASTER LIGHT` / `STACK`）→ 叠加帧数 `STACKCNT`/`NCOMBINE`/`NSTACK` > 1 →
  文件名 `Stacked_*` / `*_stacked` → 所在目录名 `stacked|stack|stacks`。
  `ScannedFrame` / `FrameData` 新增 `frame_type`（`LIGHT` / `STACK`，默认 `LIGHT`）。
- 落位分离：叠加成品落 `targets/<目标>/stacks/<机身>/<组>/<原文件名>`（复用既有
  stacks 概念，与 `pi` / `archive` 的 master 同根）；单帧仍是
  `targets/<目标>/<机身>/<天文夜>/<组>/`，约定不变。dry-run 单独打印「其中叠加成品 N 个」，
  JSONL 日志与 `--undo` 都带上 `frame_type`。
- 入库分离：叠加成品写 `frame.role='STACK'`；session 帧数/有效积分、筛片清单
  （`screen export`、`screen_input.csv`）、通道进度、`site export` 会话帧数、`archive`/`cull`
  都只认 `role='LIGHT'`。同哈希重复入库时按头纠正 role。
- `layout migrate` 同样把旧目录里的叠加件迁到 `targets/<目标>/stacks/<机身>/<组>/`，
  且不改写 session 的夜目录前缀。
- `group` 不再把叠加成品当单帧分组（只计入 `excluded.stack`）；`pi` 的组目录发现
  跳过 `targets/<目标>/stacks/...`，避免把叠加件当 WBPP 输入批次。
- 修正曝光回退：`STACKCNT` 是叠加帧数，不再当作 `EXPTIME`；缺 `EXPTIME` 的叠加件
  登记为 0s，与整理时的分组保持一致。
- 已整理数据：文件层面重跑一次 `deepsky organize --dir <vault>/targets`（先 dry-run，
  再 `--yes`）即可把叠加件挪走，单帧原地不动；库层面再入库一次即可纠正 role。
  详见 `docs/manual.md`「二、整理素材」。无需重跑 `layout migrate`。
- 版本升到 `0.7.1`（SemVer，patch：只修行为，命令与参数不变）。

### 测试

- 新增回归：帧类型识别（头/帧数/文件名/目录）、叠加件落位与 undo、`layout migrate`
  叠加件路由、入库 role 与 session 统计、筛片清单跳过叠加件、`group` 排除、
  `pi` 组目录发现跳过 `stacks`、站点会话帧数只算单帧。
- 全量 `pytest`：300 passed（`tests/unit/gui` 在本 Linux 沙箱因缺 `libEGL.so.1`
  无法收集，改动前后一致，不影响非 GUI 用例）。

## 0.6.1 (2026-12-26)

### 修复（入口收口）

- 用户反馈“不是没有 GUI 了吗，怎么启动还是 GUI”：0.6.0 只是把 GUI 标成可选，
  发布包仍带 GUI 入口。0.6.1 起**只发布一个命令行入口**：
  - `pyproject.toml` 的 `[project.scripts]` 移除 `deepsky-gui`，只保留 `deepsky`；
  - PyInstaller spec 不再 hidden-import `deepsky_studio.gui.app`，并显式
    `excludes=["PySide6","shiboken6"]`；onedir 产物只有一个 `deepsky.exe`；
  - Windows 构建脚本改为 `pip install -e ".[imaging]"`（不装 GUI），
    构建后若出现 `deepsky-gui.exe` 直接失败；
  - `deepsky` 不带参数只打印帮助并返回 0，不 import Qt，也不要求安装 PySide6；
  - `pip install -e .` / `.[imaging]` 不安装 PySide6，任何核心命令都不触发 Qt。
- 文档快速开始统一为“命令行 + 静态站点”：README、`docs/manual.md`、`docs/site.md`
  删除/改写 GUI 入口描述，GUI 仅标为**源码内遗留、不随发布物提供**。
- `src/deepsky_studio/gui/` 源码与测试保留；`tests/unit/gui/conftest.py` 在未装
  PySide6 时整目录跳过，核心测试仍可运行。

### 测试

- 新增 7 个测试：`[project.scripts]` 仅有 `deepsky`、核心依赖不含 PySide6、
  无 `gui` 子命令、无参数输出帮助且退出码 0、spec/构建脚本只产出 `deepsky`、
  在“屏蔽 PySide6”的子进程里 `deepsky` 与 `deepsky verify` 正常运行、版本号；
  全量 `pytest`：`251 passed`（未装 PySide6 时 GUI 目录整目录跳过）。

## 0.6.0 (2026-12-25)

### 新增（静态站点）

- `deepsky site export --out <dir>`（默认 `dist/site`）：从 SQLite + vault 聚合，
  生成 `data.json` 与 `data.js`（`window.DEEPSKY_DATA = ...`，`file://` 可直接打开），
  并复制 `site/` 纯静态前端。
  数据包含：总览（目标/session/帧数/通过/判废/未筛/有效积分）、目标 × 通道进度与缺口、
  session 列表（目标/机身/天文夜/滤镜/曝光/gain/bin/帧数/通过/判废/未筛/有效积分）、
  活跃计划槽、成品与验收状态、筛片待办。
- `deepsky site ingest --screening <csv>`：复用外部筛片回填（PI SubframeSelector /
  AstroStack CSV），幂等，成功后自动重导出站点数据；CSV 归档到
  `vault/targets/screen/screen_result.csv`。
- 新增 `site/` 纯静态前端（HTML/CSS/JS，无 CDN、无构建）：总览 / 素材库 / 计划 / 筛片，
  深色响应式，显示版本与数据更新时间，带空数据状态与 `?demo=1` 示例开关。
- 新增 `docs/site.md`：Trae 静态部署步骤、CSV 契约、日常流程、隐私边界。

### 变更

- 隐私：站点默认**不输出绝对路径**（只输出相对 vault 的路径或聚合），
  `--include-paths` 才附加 `*_abs` 字段，仅供私有场景。
- 筛片回填会写入 session 的筛片来源备注，站点据此区分「已筛 / 待筛」，
  第一次回填后不再把整批已筛帧算作“未筛”。
- 本地 PySide6 GUI 降级为**可选入口**（逐步弃用），不再是主推荐路径；
  站点与 GUI 互不依赖，都读同一份 SQLite/vault。
- 打包 datas 增加 `site/`，PyInstaller onedir 产物可直接 `site export`。

### 测试

- 新增 10 个测试：导出 schema 与文件齐全、无绝对路径（默认）、
  `--include-paths` 显式开启、目标/通道/计划/成品字段、空库导出、
  静态资源互相引用且无外链、demo 数据可解析、`site ingest` 幂等并自动重导出、
  缺失 CSV 报错；全量 `pytest`：`244 passed`。

## 0.5.2 (2026-12-25)

### 修复（内存 / 并发）

- **入库不再保留整批像素数组**（用户报 `MemoryError: unable to allocate 15.8MiB
  for (3840,2160) uint16`）：`FrameReader.read()` 默认 `keep_pixels=False`，哈希 / 尺寸 /
  头字段在 `with fits.open` 内算完即关句柄，`FrameData.data` 默认 `None`；`pixel_hash`
  改为 `memoryview` 直喂哈希，去掉每帧一次整幅 `tobytes()` 拷贝（哈希结果与 0.5.1 一致）。
- `ImportService` 改为**逐帧入库**（`import_files` / `import_tree` 共用）：读一帧写一帧，
  不再先把整批 `_Record` 攒在内存里；路径已在库中的帧按 `file_path` 直接复用库内元数据，
  连像素都不读；session 起止时间在收尾时按帧补齐。
- GUI「素材整理 → 确认执行」入库时**只索引本批落位文件**（`moved_files`），
  不再 `import_tree(vault/targets)` 全库重扫——库越大越慢/越占内存的问题消失。
- GUI「仅入库/索引」改走后台任务 + 进度对话框（可取消），不再在 GUI 主线程同步跑。
- 进度对话框运行中拒绝关窗（点 X / Esc 会先请求取消并等待任务收尾），任务结束
  `deleteLater()` 回收线程；发起按钮在任务期间禁用，堵住“关掉进度框再开一个任务”
  的双任务内存叠加路径。
- 打包与运行增加 64 位校验：`deepsky verify` 输出 Python 位数并对 32 位给出明确警告；
  `packaging/build_windows.bat` 与 `packaging/deepsky_studio.spec` 在 32 位下直接失败。
- README / 手册补充“必须 64 位 Python”的说明。

### 测试

- 新增 16 个回归测试：`FrameData.data is None`、`keep_pixels=True` 可取像素、
  新旧哈希一致（C 连续 / Fortran 序 / 步长视图）、已入库路径不读文件、`import_files`
  显式批次、session 时间窗、1000 帧 256×256 入库峰值增量 < 64MB（实测 +18MB，
  修复前 ≈ +126MB）、关窗只取消不关闭、Esc 不关闭、非运行中可正常关闭、按钮禁用、
  整理只索引本批、仅入库走后台任务、32 位警告与 `verify --json` 字段；
  全量 `pytest`：`234 passed`。

## 0.5.1 (2026-12-25)

### 修复

- 首启向导「站点」「设备与星表」两页在部分深色主题下白底白字：新增统一主题模块
  `gui/theme.py`，向导、页面与每个子控件都显式设置成对的 palette + QSS（标签、输入框、
  下拉框、列表/表格、按钮、分组框），不再依赖系统继承的 palette；浅色 / 深色对比度
  均 ≥ 4.5:1。
- 站点页输入控件显式保持可编辑（名称、经纬度、时区、Bortle），补齐 tab 顺序，
  并对站点名 / 时区做非空校验；星表页勾选项与说明文字可读、可用。
- 新增 `DEEPSKY_GUI_CONFIG` 环境变量：未给 `--data-root` 时用它指定 GUI 配置根，
  便于隔离首启向导与临时试跑。
- 主窗口同样应用统一主题，表格 / 列表 / 按钮在浅色与深色下保持可读。

### 测试

- 新增 7 个 GUI 测试：向导两页文本非空、站点输入可编辑且能写入、星表控件 enabled、
  非空校验、浅色/深色标签与输入框对比度、渲染像素抽样不整页纯白、`DEEPSKY_GUI_CONFIG`
  选择数据根；全量 `pytest`：`218 passed`。

## 0.5.0 (2026-12-25)

### 变更（不向后兼容）

- 主链路只保留两个根：**源目录 + vault**；workspace 从主链路移除，旧配置可忽略。
- 整理直接按组落盘：`vault/targets/<目标>/<机身>/<天文夜>/<滤镜>_<曝光>s_g<gain>_b<bin>/`，
  机身与夜保持独立层级，不再生成 `<夜>_<机身>` 目录名；缺失滤镜/gain/bin 归一为
  `UNKNOWN`/`0`/`1`。
- `stacks` 默认归档到 `vault/targets/<目标>/stacks/`，`finals` 在 `vault/finals/`；
  `pi` 默认输出到 vault（新增 `--output` 覆盖），直接读整理后的组目录，不再依赖
  `group` 的 manifest / 硬链接交付包。
- `group` 与 `pi-subframe` 从关键流程和 GUI 主页面移出，只保留在“高级”页与 CLI。

### 新增

- `deepsky path check`：库路径体检。已有数据库但 vault 不存在时直接失败且**不自动新建空 vault**；
  统计 DB 中缺失的 session/frame 路径数量与示例，并检查只读 / 云占位。
- `deepsky path rebase --old <旧根> --new <新根>`（dry-run 默认、`--yes`、JSONL 日志）与
  `deepsky path undo --journal ...`：只替换根前缀并更新 DB；子目录改名只报告，不猜测。
- `deepsky layout migrate` 支持把旧布局（`sessions/<夜>_<机身>/` 与 `0.4.0` 的
  `targets/<目标>/<机身>/<夜>/`）按 FITS 头迁入新的“目标/机身/夜/组”布局；
  非 FITS 文件原地保留并在报告中列出。
- GUI：素材整理页与配置页新增「检查库路径」「重新定位根目录…」（先预览再执行）；
  主页面收敛为 素材整理 / 筛片 / 进度 / 计划 / 配置。
- 旧布局（`sessions/<夜>_<机身>/`、`<目标>/<机身>/<夜>/`）与实际组目录均可读取。

### 修复

- 筛片结果 CSV 已位于归档目录时回填不再因同文件复制失败。

### 测试

- 全量 `pytest`：`211 passed`（新增 17 个：路径精确匹配、缺失值归一、旧布局可读、
  迁移 / rebase / vault 缺失不新建、GUI 无 workspace 走通整理 + 筛片 + 回填等）。

## 0.4.1 (2026-12-23)

### 新增

- 素材整理、旧目录迁移、删除判废帧、清理 workspace 均提供真实进度回调
  `ProgressEvent(phase, processed, total, current_path, message)`；CLI 打印单行进度，
  GUI 使用后台线程 + 进度对话框（当前文件、已处理/总数、取消），主线程只按信号刷新 UI。
- 协作式取消：当前文件处理完即停止；整理/迁移的 JSONL 日志保持完整并可撤销，
  删除操作取消后报告已删除数量；删除确认框明确「已删除不可恢复」。

### 测试

- 全量 `pytest`：`194 passed`。

## 0.4.0 (2026-12-21)

### 变更

- 设备成为独立分组层级，天文夜作为设备下的子层：
  `targets/<目标>/<机身>/<天文夜>/`，不再出现 `<夜>_<机身>` 拼接目录名。
- `group` 默认 `deliver/grouped/<目标>/<机身>/<滤镜>_<曝光>s_g<gain>_b<bin>/`，
  `--by-night` 时插入 `<天文夜>/` 子层。
- 新增 `deepsky layout migrate`（dry-run / `--yes` / JSONL / `--undo`），把旧
  `sessions/<夜>_<机身>/` 迁到新布局并更新 DB 路径；新旧布局同时可读。

### 测试

- 全量回归通过（layout 迁移、新旧布局可读、GUI offscreen）。

## 0.3.1 (2026-12-20)

### 新增

- GUI 素材整理页与配置页增加 vault / workspace 选择器（显示当前路径、浏览选择、保存到配置）；
  未配置时先提示选择。
- 执行前预检：源目录可读、vault/workspace 可写、源与 vault 不重叠、路径长度合法；
  只读 / 被占用 / 云占位错误带具体文件路径与建议。
- 源与 vault 重叠时阻止默认移动，提供「仅入库/索引」；移动失败保留已移动清单与可撤销日志。

## 0.3.0 (2026-12-18)

### 新增

- GUI 主链路：整理 → 导出筛片清单 → 外部 PI/AstroStack 筛片 → 回填结果 CSV → 进度/缺口 →
  计划/补拍；整理目录内可见筛片输入/结果 CSV。
- 计划 dry-run / 应用 / 导出 CSV、JSON、PNG；导入素材自动匹配计划槽。
- GUI 仅调用 `GuiFacade` / services，CLI 与 GUI 共用同一 service。

## 0.2.0 (2026-12-15)

### 新增

- 双根模型：vault（云同步长期保存）+ workspace（本地临时工作区），硬链接分组落盘与
  master 归档；`organize` / `group` / `pi` / `archive` / `clean` 全流程接通。
- WBPP 账本与续跑、马赛克清单与三断言、计划与导出、回写与补拍。

## 0.1.0

### 基线

- 首个可用基线：FITS 扫描与目标/夜/机身识别、整理落位、分组、WBPP 命令生成、
  马赛克清单、星表与计划生成、CLI 与离线资源打包。
