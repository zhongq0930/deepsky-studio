# 架构说明

## 分层

```
src/deepsky_studio/
  domain/        纯计算、零 IO（实体、调度、曝光、命名、分组、机身识别、PI 参数、马赛克断言、计划导出）
  ports/         Protocol：AnalysisAdvisor / CatalogProvider 等可插拔边界
  adapters/      所有外部 IO：FITS 读取与头扫描、筛片清单、文件操作、PI 参数 YAML、星表 CSV
  cloud/         网盘 Provider（baidu / local / 115），`deepsky cloud` 按需导入
  data/          SQLite 连接、版本化迁移、Repository（SQL 只出现在这里）
  services/      用例编排：import / planning / plan_lifecycle / plan_export / writeback /
                 reshoot / artifact / organize / group / pi / mosaic / screening
  app/           装配根（composition）、路径约定（paths）、首启播种（bootstrap）、星历加载
  cli/           argparse 入口，只做参数解析与展示
  gui/           PySide6 五页 + 首启向导；GuiFacade 可脱离 Qt 单测
```

依赖方向：`cli/gui → services → ports/domain`，`adapters/data` 只被 `services/app` 注入。
domain 不 import adapters；service 不写 SQL。

`cloud/` 是独立的 Provider 层：`providers/__init__.py` 只做注册与按需导入，
`cli.main.cmd_cloud` 负责解析 `<数据根>/cloud/<网盘>/` 并调用 `configure()`；
`requests` 只在真正访问网盘时导入，属于可选依赖组 `cloud`。

## 数据契约

| 位置 | 内容 | 约定 |
| --- | --- | --- |
| `data/` 无（项目内） | SQLite `library.db` | 迁移 `data/migrations/NNNN_*.sql`，`schema_version` 只增不改 |
| `resources/catalogs/*.csv` | 内置星表 | 字段兼容 `designation, ra_deg, dec_deg, ...` |
| `resources/profiles/*.yaml` | 设备画像 | 新增字段必须可选；`id` 与 FITS 头识别出的机身 id 一致（`seestar-s50` / `seestar-s50p` / `seestar-s30p` / `seestar-s30`） |
| `resources/rules/filter_alias.yaml` | 通道别名 | 未命中一律 `UNKNOWN` |
| `resources/rule_tables/exposure_rules.yaml` | 曝光规则表 | 理想积分兜底来源 |
| `resources/pi/wbpp_defaults.yaml` | WBPP 参数 | 全部参数在此，代码不写死；占位符见文件头 |
| `<data_root>/cloud/<网盘>/index.db` | 网盘扫描索引 | 0.7.0：从 pan-cleaner 迁入；路径由 CLI 注入 |
| `<data_root>/cloud/<网盘>/staging.db` | 待下载/已下载状态机 | 状态取值固定五种，见 `baidu_staging.ALL_STATUSES`；`staging-refresh` 对账 |
| `<data_root>/cloud/<网盘>/.env` | 网盘凭据（如 `BD_*`） | 不再读旧项目根 `.env` |
| `vault/targets/screen/screen_input.csv` | 筛片逐帧清单 | 0.7.0 起含 `group` / `group_dir`；列顺序见 `screening_service._LIBRARY_COLUMNS` |
| `vault/targets/screen/screen_groups.csv` | 筛片组清单 | `pi-subframe --all` 的首选输入 |

## 网盘数据流（0.7.0）

```
/seestar/<转存目录，名带且只带一个型号>
        │  deepsky cloud baidu seestar-ingest
        ▼
/seestar/待下载/{S50P,S30P}  ──(staging-refresh 对账)──►  staging.db（状态=待下载）
        │  人工用客户端下载到本地
        ▼
本地下载目录 ──(staging-match，size+md5)──► /seestar/已下载/{S50P,S30P}
        │  deepsky organize --dir <本地下载目录>
        ▼
vault/targets/<目标>/<机身>/<夜>/<组>/ ≈≈≈ library.db
        │  deepsky screen export
        ▼
screen_input.csv + screen_groups.csv ──► PI/AstroStack ──► 筛片结果 CSV
        │  deepsky site ingest --screening（只标记判废，不删除）
        ▼
进度 / 缺口 / 站点更新
```

`staging.db` 状态机（沿用 pan-cleaner，不改语义）：
`待下载 → 已下载 → 已确认删除`；本地文件缺失记 `已删`；去重回收记 `已去重`。
`staging-refresh` 只按云端实际位置改路径/状态，云端找不到的记录只报告、不改判。
0.7.3 起，去重回收目录固定在 `<target>/_dedupe_trash`（`/seestar/_dedupe_trash`），
不再落在 `<target>/待下载/_dedupe_trash`；搬走文件后清空空子目录，
但保留 `待下载/<型号>`、`已下载/<型号>` 一级占位。

0.7.4 起，工具状态文件的识别集中在 `cloud/state_files.py`：只认明确的工具文件名/
扩展名（含回收改名后的 `staging__<md5>.db` 形态），`local` 与 `baidu` 的扫描、判重、
暂存搬动（`staging-*` / `backup-merge`）都先过滤；数据根与扫描根重叠时
`cloud local scan` 拒绝执行，`cloud local check` 只读体检回收目录是否混入状态文件。

## 产物结构

- 落位（单帧）：`targets/<目标>/<机身>/<天文夜>/<组>/<原文件名>`
  （旧 `sessions/<夜>_<机身>/` 只读兼容）
- 机身 id（0.7.2）：`seestar-s50` / `seestar-s50p` / `seestar-s30p`（老 S30 预留
  `seestar-s30`）；网盘型号目录 `S50P` ↔ `seestar-s50p`、`S30P` ↔ `seestar-s30p`
- 叠加成品（0.7.1）：`targets/<目标>/stacks/<机身>/<组>/<原文件名>`，与 PI master 同根；
  入库 `frame.role='STACK'`，不计入 session 帧数 / 有效积分 / 筛片清单 / 通道进度
- 分组：`deliver/grouped/<目标>/<机身>/<滤镜>_<曝光>s_g<gain>_b<bin>/`
  （`manifest.json`、`approved/`、`flagged/`、`screen.log`；硬链接优先，复制兜底）
- 筛片：`targets/screen/{screen_input.csv,screen_groups.csv,screen_result.csv}`
- PI：`deliver/pi/<机身>/ledger.json` 与批次输出目录；账本按机身隔离
- 马赛克：`deliver/mosaic/<目标>/{manifest.json,solve_plan.txt}`
- 计划导出：`deliver/plans/plan_<机身>.{csv,json,png}`

## 关键纪律

1. 素材物理移动必须先出计划、`--yes` 才执行，并写 JSONL 日志支持 `--undo`。
2. 同组尺寸不一致整组拒绝；不缩放、不猜测。
3. WBPP 型号隔离：命令只能写进本机身输出根，参数里出现别的机身 id 直接断言失败。
4. 预期输出缺失即判 FAILED，即使进程退出码为 0。
5. 马赛克三断言（同目标、面板 1..N 连续、尺寸一致）不过就不写 manifest；solve 只出计划，不伪造求解结果。
6. 时刻内部一律 UTC，展示层转本地时区；天文夜以当地中午为界。
7. 网盘状态库只由 `staging-*` 写；`staging-refresh` 只读云端、只写本地库，
   不移动/删除网盘文件；删云端副本必须显式 `staging-confirm`。
8. 帧类型（单帧 / 叠加成品）只在 `adapters/imaging.detect_frame_type` 判定，
   `domain`/`services` 只读 `ScannedFrame.frame_type`；叠加成品不得进入单帧组目录、
   筛片清单与 WBPP 批次发现。
9. 机身只在 `domain/device.detect_device` 判定：`CREATOR` → `FOCALLEN` →
   `TELESCOP`（去序列号机型前缀）→ `INSTRUME`；**分辨率/GAIN 不参与**
   （S50 Pro 与 S30 Pro 同为 2160×3840 / g200）。识别不出就落 `unknown-device` /
   跳过告警，绝不按分辨率或文件名猜；`<机身>` 层级、session 的 `device_profile_id`
   都必须来自这里。
