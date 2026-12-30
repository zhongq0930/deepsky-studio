# DeepSky Studio

深空摄影素材管理与巡星计划一体化工具（Python 3.11+，SQLite，本地离线优先）。

- 唯一入口：`deepsky`（素材落位 / 库路径体检 / WBPP 批次 / 马赛克 / 计划 / 导入 / 补拍 / 成品验收 / 静态站点导出 / 网盘入库）
- 管理界面：Trae 部署的纯静态站点（`deepsky site export` 生成，见下文）
- GUI：`src/deepsky_studio/gui/` 仅作**源码内遗留**，不随发布物提供、不安装为命令

## 快速开始

```bash
uv venv .venv --python 3.13
uv pip install -e ".[dev,imaging]"        # 开发（含测试与 FITS 读取）
uv pip install -e ".[cloud]"              # 可选：网盘命令（requests）

deepsky verify --data-root ./data          # 建库 + 检查随包资源
deepsky path check                         # 库路径体检（vault 缺失直接失败，不自动新建）
deepsky path rebase --old D:\old --new E:\new          # 根目录搬迁（dry-run）
deepsky path rebase --old D:\old --new E:\new --yes    # 确认写库 + JSONL 日志
deepsky path undo --journal data/logs/path-rebase-*.jsonl
deepsky cloud baidu seestar-ingest         # 转存目录 → /seestar/待下载/<型号> 并登记状态
deepsky cloud baidu staging-match --download-dir ~/Downloads   # 本地下载匹配后移到已下载
deepsky cloud baidu staging-refresh        # 手动搬动网盘文件后对账状态库
deepsky organize --dir D:\Seestar --yes    # 只在 vault 内落位（先 dry-run 看计划）
deepsky screen export                      # 导出筛片清单（screen_input / screen_groups）
deepsky pi-subframe --all --run            # 以 screen_groups.csv 或 vault 组目录批量筛片
deepsky cull --report subframe.csv --delete-rejected --yes   # 判废并删除
deepsky layout migrate --yes               # 旧布局 → 目标/机身/夜/组/
deepsky pi --run [--output DIR]            # WBPP 批次（可选，默认输出到 vault）
deepsky mosaic check --dir ./mosaic        # 马赛克三断言
deepsky site export --out dist/site        # 生成静态站点（管理界面）
```

`deepsky` 不带参数只打印帮助；核心命令不 import Qt，也不要求安装 PySide6。
未安装 `cloud` 组时，`deepsky cloud` 会提示安装命令并返回 2，其余命令不受影响。

## 网盘入库链路（0.7.0）

合并 pan-cleaner 后，网盘工具收进 `deepsky cloud <网盘> <命令>`（需可选依赖组 `cloud`）。
网盘的下载与最终同步仍由人用客户端完成，工具负责归类、对账与衔接：

```bash
# 1) 人工把分享素材转存到 /seestar/<目录名带且只带一个型号>
deepsky cloud baidu seestar-ingest        # 2) 按型号合并到 /seestar/待下载/<型号>，登记 staging.db
# 3) 用网盘客户端下载「待下载」目录到本地
deepsky cloud baidu staging-match --download-dir D:\Downloads
# 4) 本地文件与云端 size+md5 匹配后，云端文件移到 /seestar/已下载
deepsky organize --dir D:\Downloads --yes                    # 5) 整理到 vault
deepsky import --dir <vault>/targets                          # 写库（逐帧识别机身）
deepsky screen export                                        # 6) 导出筛片清单
deepsky pi-subframe --all --run           # 7) 或交给 PI SubframeSelector / AstroStack
deepsky site ingest --screening 结果.csv  # 8) 只标记判废，不删除判废帧
# 9) 人工用网盘客户端同步
```

- 网盘目录约定：`/seestar/待下载/{S50P,S30P}`、`/seestar/已下载/{S50P,S30P}`、
  `/seestar/_dedupe_trash`；「待下载」「已下载」的型号子目录需先在网盘客户端建好。
- 0.7.3 起，`seestar-ingest` / `staging-scan` / `staging-match` / `staging-confirm`
  不再在网盘留下空目录或零字节占位；去重回收统一放 `/seestar/_dedupe_trash`
  （不再放到 `待下载/_dedupe_trash`）。工具状态仍只在 `<数据根>/cloud/<网盘>/`。
- 0.7.4 起，扫描/判重/搬运统一排除工具状态文件（`index.db`、`staging.db`、计划 CSV、
  `.env` 等，规则见 `src/deepsky_studio/cloud/state_files.py`）；`--data-root` 落在
  网盘同步目录或扫描根内部时 `cloud local scan` 直接拒绝。回收目录里若已混入
  `staging.db`，用 `deepsky cloud local check` 查看（只报告 + 恢复命令，不自动搬动）。
- 手动在网盘里搬动文件后执行 `deepsky cloud baidu staging-refresh` 对账；
  `staging-status` 只读，`staging-confirm` 会删除云端「已下载」副本（链路不需要）。
- 网盘数据在 `<数据根>/cloud/<网盘>/`（`index.db`、`staging.db`、计划 CSV、`.env`）。
- `deepsky cloud baidu init/auth/scan/plan/apply/merge-*` 与 pan-cleaner 参数一致；
  `deepsky cloud local ...` 复用本地磁盘去重。

## 静态站点（0.6.0 起，唯一管理界面；0.6.1 收口入口）

管理界面是 Trae 部署的纯静态站点；Python 只负责本地整理/导出与数据计算
（没有后端、登录或服务器依赖）：

```bash
deepsky site export --out dist/site      # 生成 data.json/data.js + 复制 site/ 静态前端
deepsky site ingest --screening 结果.csv  # 回填外部筛片后自动重导出
```

- `dist/site/index.html` 可直接双击打开（`data.js` 提供 `window.DEEPSKY_DATA`）；
- 页面：总览 / 素材库 / 计划 / 筛片，深色响应式，显示版本与数据更新时间；
- 默认**不输出绝对路径**（只有相对 vault 的路径或聚合）；`--include-paths`
  仅限私有场景，详见 [docs/site.md](docs/site.md)；
- 部署到 Trae 静态站点时把 `dist/site/` 整个目录作为站点根即可，无构建步骤。

## 桌面界面（源码遗留，不随发布物提供）

> 0.6.1 起发布物只有 `deepsky` 一个入口：`deepsky-gui` 脚本已从
> `[project.scripts]` 移除，Windows 包也只产出 `deepsky.exe`。
> `src/deepsky_studio/gui/` 仅保留源码与测试，方便后续迁移；它不参与打包，
> 也不是站点或任何 CLI 功能的前置条件。下面保留的历史说明仅适用于源码运行。

```bash
# 仅源码内可用（需自行安装 gui extra），发布包不提供
python -m deepsky_studio.gui --data-root ./data
```

1. **素材整理**：只选 vault 并「保存 vault 到配置」（源目录每次整理时选择）→ 选源目录 → 预览
   （目标/机身/夜/组/将移动数量 + 可写性/重叠/只读/云占位预检，错误带具体路径与建议）
   → 确认执行（只在 vault 内落位）→ 自动入库/索引；源与 vault 重叠时阻止移动，可改用「仅入库/索引」。
   部分失败会保留已移动清单与可撤销日志。
2. **筛片**：导出 `vault/targets/screen/screen_input.csv`（路径/目标/夜/机身/滤镜/曝光）
   → 用 PI SubframeSelector 或 AstroStack 筛片 → 回填结果 CSV（只标判废，通过帧照常计进度）
   → 可选删除判废帧（默认预演，确认框明确「已删除不可恢复」，执行中可取消并报告已删除数量）。
   结果会归档到同目录 `screen_result.csv`。
3. **计划**：dry-run 预览 / 应用到计划 / 导出 CSV、JSON、PNG。
4. **进度**：回填后自动更新通道进度与缺口，可一键标记「需补拍」。
5. **配置**：vault 设置、「检查库路径」、「重新定位根目录…」、迁移旧目录、清理 workspace。

`group` / `pi-subframe` 从主链路移出（源码内 GUI 的高级页只保留可选 WBPP 批量与账本预览），
`pi` 直接读整理后的组目录，`group` 的 manifest / 交付包不再是 WBPP 前置。

整理 / 迁移 / 删除判废帧 / 清理 workspace 都有真实进度：service 层回调
`ProgressEvent(phase, processed, total, current_path, message)`，CLI 实时打印单行进度，
源码内 GUI 在后台线程执行并在主线程刷新进度条与当前文件，可随时取消（协作式停止，
整理/迁移的 JSONL 日志仍可撤销，删除会报告已删除数量）。

## 数据根：源目录 + vault（0.5.0 起）

```
<vault_root>/                 唯一长期素材根（主链路只依赖它）
  targets/<目标>/<机身>/<天文夜>/<滤镜>_<曝光>s_g<gain>_b<bin>/   整理后的单帧组目录
  targets/<目标>/<机身>/<天文夜>/        0.4.0 布局（组目录父层，仍可读）
  targets/<目标>/sessions/<夜>_<机身>/   旧布局，只读兼容；layout migrate 迁移
  targets/<目标>/stacks/<机身>/<组>/    叠加成品（整理落位）与 PI master（archive 归档）
  targets/screen/                       筛片输入/结果 CSV
                                        （screen_input.csv / screen_groups.csv / screen_result.csv）
  finals/                               成品
  deliver/pi/                           WBPP 账本与批次输出（可选高级入口，--output 可改）
  logs/

<data_root>/library.db        索引库与元数据（plans/profiles/rules/logs）
<data_root>/cloud/<网盘>/      网盘索引/状态库/计划 CSV（0.7.0，如 baidu/、local/）
```

组目录名缺失值归一：滤镜 `UNKNOWN`、gain `0`、binning `1`（不再出现 `NA` 或 `<夜>_<机身>`）。

机身识别（0.7.2）：`<机身>` 层级按 FITS 主头逐帧判定，不靠目录名/文件名，也不靠分辨率。
判据顺序 `CREATOR` → `FOCALLEN` → `TELESCOP`（机型前缀，去序列号）→ `INSTRUME`：

| 机身 | CREATOR | FOCALLEN | 目录 / 画像 id | 网盘型号目录 |
| --- | --- | --- | --- | --- |
| 老 S50 | `ZWO Seestar S50` | 250 | `seestar-s50` | —（本地素材） |
| S50 Pro | `ZWO Seestar S50 Pro` | 260 | `seestar-s50p` | `S50P` |
| S30 Pro | `ZWO Seestar S30 Pro` | 160 | `seestar-s30p` | `S30P` |
| 老 S30（预留） | — | 150 | `seestar-s30` | — |

- 分辨率/GAIN **不参与**：S50 Pro 与 S30 Pro 都是 `2160×3840` / `g200`，只看尺寸必然混批；
  `INSTRUME` 只有老 S50 有，不能当主判据。
- `organize` / `import` 缺省逐帧识别；`--device <id>` 可强制单一机身（混放素材不要用）。
  头里完全没有机型字段时按 `--fallback-device`（默认 `seestar-s50`）兜底；
  Seestar 头但型号未收录（如 S70）一律落 `unknown-device` / 跳过并告警，不猜。
- 旧数据已在同一个 `seestar-s50` 目录/同一批 session 里混放：先
  `deepsky organize --dir <vault>/targets`（dry-run 后 `--yes`）物理分流，再
  `deepsky import --dir <vault>/targets`（不加 `--device`）按头纠正库内 session；
  详见 [使用手册](docs/manual.md)。

叠加成品与单帧分开（0.7.1）：帧类型由 FITS 头 `IMAGETYP`/`STACKCNT`、文件名
`Stacked_*` / `*_stacked`、所在目录名 `stacked|stack|stacks` 判定。判定为叠加成品的帧
落 `targets/<目标>/stacks/<机身>/<组>/`，不进单帧的 `<天文夜>/<组>/`；入库时
`frame.role='STACK'`，因此不计入 session 帧数、有效积分、筛片清单与通道进度。

旧布局迁移：`deepsky layout migrate`（默认 dry-run，`--yes` 执行，
`--undo logs/layout-*.jsonl` 回滚），把 `sessions/<夜>_<机身>/` 与 0.4.0
`<目标>/<机身>/<夜>/` 里的帧按 FITS 头迁到 `<夜>/<组>/`（叠加成品迁到
`<目标>/stacks/<机身>/<组>/`）；非 FITS 文件保持原地并报告。
源码内 GUI 的素材整理/配置页也有「迁移旧目录…」入口（发布物不提供）。

`workspace` 从主链路移除（旧配置可忽略）：源码内 GUI 只保存 vault，`workspace_root` 与 vault 同根。
`--vault-root` / `DEEPSKY_VAULT_ROOT` 或 `--workspace-root` / `DEEPSKY_WORKSPACE_ROOT`
仍可用于可选高级入口；都不给时回落到 `--data-root`。

库路径纪律：已有库但 vault 不存在时 `deepsky path check` 直接失败且**不新建空 vault**；
`path rebase` 只替换根前缀并更新 DB（子目录改名只报告，不猜测）。
`organize` 不会把素材移出 vault；`cull --delete-rejected` 默认 dry-run，`--yes` 才删；
删除只作用于 vault/workspace 内的路径，并在 DB 标 `storage_state='DELETED'`，判废帧不计进度。
PI 筛片参数全部在 `resources/pi/subframe_defaults.yaml`，PJSR API 与 PI 命令行开关标注“待实机验证”。

## 文档

- [更新日志（语义化版本）](CHANGELOG.md)
- [架构说明](docs/architecture.md)
- [开发方案（分期与验收）](docs/development_plan.md)
- [使用手册](docs/manual.md)
- [静态站点：部署 / CSV 契约 / 隐私边界](docs/site.md)
- [离线星历说明](resources/ephemeris/README.md)

当前版本 **0.7.4**。

## 开发

```bash
.venv/bin/python -m pytest -q         # 单元测试
uv lock                               # 更新 uv.lock
```

Windows 打包：执行 `packaging\build_windows.bat`（PyInstaller onedir，
产物 `dist\deepsky-studio\deepsky.exe`，随包带 `resources/`）。

> 必须使用 **64 位 Python** 打包与运行：4K 帧（3840×2160 uint16 ≈ 15.8MiB）批量入库
> 需要 >2GB 地址空间，32 位进程会直接 `MemoryError`。`deepsky verify` 会打印
> Python 位数并在 32 位时给出警告；`packaging/build_windows.bat` 与 `.spec`
> 在打包前就会拦下 32 位解释器。

## 许可

MIT。
