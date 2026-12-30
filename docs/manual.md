# 使用手册

## 安装

```bash
uv venv .venv --python 3.13
uv pip install -e ".[imaging]"       # CLI + FITS 读取（发布物所需的最小依赖）
```

`pip install -e .` 或 `.[imaging]` 不安装 PySide6；`deepsky` 的任何核心命令
（verify/import/organize/cull/plan/site …）都不会 import Qt。
GUI 源码保留在 `src/deepsky_studio/gui/`，需要自行装 `.[gui]` 且发布物不提供。

数据根默认 `.deepsky-studio`；也可用 `--data-root DIR` 或 `DEEPSKY_DATA_ROOT`。

## 一、检查环境

```bash
deepsky verify          # 建目录树 + 迁移 + 检查 resources
deepsky verify --json   # 机器可读
```

## 二、整理素材（会移动文件）

```bash
deepsky organize --dir D:\Seestar            # 只出计划（dry-run）
deepsky organize --dir D:\Seestar --yes      # 确认执行，写 logs/organize-*.jsonl
deepsky organize --undo data/logs/organize-20261222-181500.jsonl
```

落位规则（0.5.0）：`targets/<目标>/<机身>/<天文夜>/<滤镜>_<曝光>s_g<gain>_b<bin>/<原文件名>`。
目标/夜来自 FITS 头（`OBJECT`/`DATE-OBS`），机身按 FITS 主头逐帧识别（判据见下节）；
滤镜/gain/bin 缺失时分别归一到 `UNKNOWN`/`0`/`1`。机身与天文夜始终是独立层级，
目录名里不会再出现 `<夜>_<机身>`。同名不同尺寸不会覆盖，列在「冲突」里。
主链路只有两个根：源目录（每次整理时指定）+ vault。

### 机身识别与旧数据分流（0.7.2）

`<机身>` 不靠目录名/文件名，也不靠分辨率。判据顺序：
`CREATOR` → `FOCALLEN` → `TELESCOP`（去序列号的机型前缀）→ `INSTRUME`。

| 机身 | CREATOR | FOCALLEN | 分辨率 | 目录 / 画像 id | 网盘型号目录 |
| --- | --- | --- | --- | --- | --- |
| 老 S50 | `ZWO Seestar S50` | 250 | 1080×1920 | `seestar-s50` | — |
| S50 Pro | `ZWO Seestar S50 Pro` | 260 | 2160×3840 | `seestar-s50p` | `S50P` |
| S30 Pro | `ZWO Seestar S30 Pro` | 160 | 2160×3840 | `seestar-s30p` | `S30P` |
| 老 S30（预留） | — | 150 | 1080×1920 | `seestar-s30` | — |

- **分辨率/GAIN 不参与判机型**：S50 Pro 与 S30 Pro 同为 `2160×3840` / `g200`，
  只看尺寸必然混批；`INSTRUME` 只有老 S50 有，也不能当主判据。
- `--device <id>` 强制单一机身（混放素材不要用）；`--fallback-device`（默认
  `seestar-s50`）只在头里**完全没有**机型字段时兜底。Seestar 头但型号未收录
  （如 S70）会落 `unknown-device` 并告警，整理时 dry-run 会打印「无法识别机身」。
- 每台机身对应一份 `resources/profiles/<id>.yaml`；新机型补一份画像即可参与整理/入库，
  `deepsky verify` 会检查随包画像是否齐全。

已经混在一起的旧数据（例如两台机都曾落在 `targets/M31/seestar-s50/`）：

```bash
deepsky organize --dir <vault>/targets            # 1) dry-run：混放帧会被规划到 seestar-s50p / seestar-s30p
deepsky organize --dir <vault>/targets --yes      #    确认后物理分流（可 --undo 日志）
deepsky import --dir <vault>/targets              # 2) 不加 --device：按头纠正库内 session
```

第 2 步对同哈希帧不会重复入库，只会把帧迁到正确机身的 session（筛片结论与有效积分保留），
旧 session 清空后自动删除，输出「纠正旧索引 N 帧」。之后 `screen export` 的 `device` 列、
`group`/`pi-subframe` 的批次键都会按真实机身隔离。头里确实没有机型字段的帧按
`--fallback-device` 兜底；需要强制归属时用 `--device <id>`。


叠加成品（0.7.1）：帧类型按 FITS 头 `IMAGETYP`（含 `MASTER LIGHT` / `STACK`）、
叠加帧数 `STACKCNT`/`NCOMBINE`/`NSTACK`、文件名 `Stacked_*` 或 `*_stacked`、
所在目录名 `stacked`/`stack`/`stacks` 判定。判定为叠加成品的帧**不落单帧组目录**，而是
`targets/<目标>/stacks/<机身>/<滤镜>_<曝光>s_g<gain>_b<bin>/<原文件名>`
（与 `pi` / `archive` 的 master 落点同一约定）。dry-run 会单独打印「其中叠加成品 N 个」。

- 之前已经整理过、叠加件和单帧混在 `<夜>/<组>/` 里的数据：直接再跑一次
  `deepsky organize --dir <vault>/targets` 看计划，确认后加 `--yes`；它只按 FITS 头
  把叠加件挪到 `targets/<目标>/stacks/`，单帧原地不动（路径不变的文件会显示「已在目标位置」并跳过）。
- 库里的记录：重新入库一次（`deepsky import --dir <vault>/targets` 或
  `deepsky organize --dir <vault>/targets --in-place --yes`）。移动过的文件会按新路径重新读头，
  同哈希记录会被纠正成 `role='STACK'`，不再计入 session 帧数、有效积分与筛片清单。
- 不需要重跑 `deepsky layout migrate`；旧布局里的叠加件在迁移时已按同一规则分开。


旧布局 `targets/<目标>/sessions/<夜>_<机身>/` 与 0.4.0 布局
`targets/<目标>/<机身>/<夜>/` 都仍可读；迁移会把其中的帧按 FITS 头搬进新的组目录
（叠加成品按 0.7.1 规则搬进 `targets/<目标>/stacks/<机身>/<组>/`）：

```bash
deepsky layout migrate                 # dry-run：列出 文件 → 夜/组 的目标与数量
deepsky layout migrate --yes           # 执行，写 logs/layout-*.jsonl 并更新 DB 路径
deepsky layout migrate --undo data/logs/layout-20261225-101500.jsonl
```

非 FITS 文件保持原地并在报告里列出（不猜测归属）。

## 二·五、库路径体检与重新定位（新增）

```bash
deepsky path check                     # 体检：vault 是否存在、缺失多少路径、只读/云占位
deepsky path rebase --old D:\old --new E:\new              # dry-run：命中数量 + 示例
deepsky path rebase --old D:\old --new E:\new --yes        # 写库 + JSONL 日志
deepsky path undo --journal data/logs/path-rebase-*.jsonl  # 回滚
```

- 已有数据库但 vault 不存在时，`path check` 直接失败（退出码 1），**不会自动新建空 vault**；
- 体检会统计 DB 里不存在的 session / frame 路径数量与示例，并抽样检查只读属性与云占位；
- `path rebase` 只替换根前缀并更新 `frame.file_path/vault_path/workspace_path` 与
  `session.source_dir`，子目录改名只列成「候选」报告，不改名、不猜测。

源码内 GUI 的「素材整理」「配置」页都有「检查库路径」和「重新定位根目录…」：
后者先预览命中数量，确认后写库，并把主链路 vault 切到新根。

源码内 GUI 的「素材整理」「配置」页都有「迁移旧目录…」按钮（先预览再确认）和「撤销迁移」；
「配置」页另有「清理 workspace…」，删除前会提示「已删除不可恢复」，并显示进度、可取消。

## 二·六、网盘转存与下载（0.7.0）

网盘工具从 pan-cleaner 合并进来，统一走 `deepsky cloud <网盘> <命令>`；
需要可选依赖组 `cloud`：

```bash
uv pip install -e ".[cloud]"                 # 只装网盘命令需要的 requests
deepsky cloud                                 # 列可用网盘（未装依赖时给出安装提示）
deepsky cloud baidu -h                        # 某个网盘的全部子命令
```

网盘数据（索引、状态库、计划 CSV、`.env`）都在 `<数据根>/cloud/<网盘>/`，
不再使用 pan-cleaner 旧项目的 `data/` 与根目录 `.env`。
`--data-root` / `--vault-root` 等全局参数要写在 `cloud` 之前，例如
`deepsky --data-root D:\ds cloud baidu staging-status`。

### 链路命令

```bash
# 1) 人工转存到 /seestar/<目录名带且只带一个型号 S50P 或 S30P>
deepsky cloud baidu seestar-ingest             # 2) 按型号合并到 /seestar/待下载/<型号>
deepsky cloud baidu staging-status             # 查看待下载/已下载数量
# 3) 人工用网盘客户端下载「待下载」到本地
deepsky cloud baidu staging-match --download-dir D:\Downloads   # 4) 匹配后移到「已下载」
deepsky cloud baidu staging-refresh            # 手动搬动云端文件后对账（只读云端、只写状态库）
deepsky organize --dir D:\Downloads             # 5) 整理入库（先 dry-run，再 --yes）
deepsky import --dir <vault>/targets            # 写库（逐帧识别机身；混放素材不要加 --device）
deepsky screen export                          # 6) 导出筛片清单
# 7) PI SubframeSelector / AstroStack 筛片
deepsky site ingest --screening 筛片结果.csv    # 8) 只标记判废，不删判废帧
```

- `/seestar` 下的一级目录按名字识别型号：没有型号或同时出现 S50P、S30P 的目录会跳过；
  `待下载`、`已下载`、`_dedupe_trash` 不参与识别。
- `organize` 的移动模式只搬文件、不写库；筛片清单按 `library.db` 生成，
  所以整理后要再跑一次 `deepsky import --dir <vault>/targets`（缺省逐帧识别机身）；
  也可以对已在 vault 内的目录用 `organize --dir <vault>/targets --in-place --yes`。
- `seestar-ingest` 的 `--target` 缺省 `/seestar`（`--root` 仍兼容）；
  落点不存在且接口无法创建时，会提示先在网盘客户端建好
  `/seestar/待下载/{S50P,S30P}` 与 `/seestar/已下载/{S50P,S30P}`。
- 合并完成后自动把文件登记进 `staging.db`（状态「待下载」），`staging-status`
  的数量与云端一致；之后手动搬动文件，跑一次 `staging-refresh` 就能同步状态。
- 0.7.3 起，`seestar-ingest` 不创建只含空目录的目标结构，`staging-scan` /
  `staging-match` / `staging-confirm` 会清掉因搬走文件而变空的子目录
  （保留 `待下载/<型号>`、`已下载/<型号>` 一级目录）；去重回收统一写到
  `/seestar/_dedupe_trash`，不再写到 `待下载/_dedupe_trash`。
  网盘里只留素材与 `_dedupe_trash`，工具状态仍只在 `<数据根>/cloud/<网盘>/`。
- 0.7.4 起，工具自身状态文件（`index.db`、`staging.db`、计划 CSV、`.env` 等）不参与
  扫描、判重与搬运（规则见 `src/deepsky_studio/cloud/state_files.py`，只认明确的
  工具文件名，不误伤用户素材）；`--data-root` 与扫描根/网盘同步目录重叠时
  `cloud local scan` 直接拒绝，请把数据根放到扫描范围之外。
  回收目录里若已混入 `staging.db`，用 `deepsky cloud local check` 查看（只读，
  输出恢复命令，不会自动移动或删除任何文件）。
- `staging-match` 只按 size+md5 匹配后把云端文件移到「已下载」；
  `staging-confirm` 会删除云端「已下载」副本，链路里不需要，确认本地备份后再用。
- `staging-init` 是 pan-cleaner 的初始化语义（首次会把状态目录之外的文件移入「已下载」），
  新链路不需要跑；若要对 `/seestar` 执行，务必先加 `--dry-run` 看清单。

## 三、分组（可选高级入口）

`group` 已从主链路移出（源码内 GUI 主页面同步收敛）：整理后的 `targets/<目标>/<机身>/<夜>/<组>/`
就是 WBPP 的输入，`manifest.json`/硬链接交付包不再是 WBPP 前置。

```bash
deepsky group --dir data/targets --device seestar-s50
deepsky group --dir data/targets --dry-run
deepsky group --dir data/targets --verdict 筛片结果.csv   # 外部筛片清单
```

产物：`deliver/grouped/<目标>/<机身>/<滤镜>_<曝光>s_g<gain>_b<bin>/`
（`manifest.json`、`approved/`、`flagged/`、`screen.log`）。
加 `--by-night` 时夜成为设备下的独立子层：
`deliver/grouped/<目标>/<机身>/<天文夜>/<组名>/`。
默认硬链接，跨盘或文件系统不支持时自动复制；同组尺寸不一致整组拒绝。

## 四、WBPP 批次

参数全部在 `resources/pi/wbpp_defaults.yaml`：

```yaml
devices:
  seestar-s50:
    executable: PixInsight
    arguments: ["-r={output_dir}/wbpp.js", "--filter={filter}"]
    output_dir: "{data_root}/targets/{target}/stacks/{device}/{group}"
    expected_outputs: ["{output_dir}/master/masterLight_BIN-{binning}_WCS_{filter}.xisf"]
```

```bash
deepsky pi                    # dry-run：列出命令与输出目录
deepsky pi --run              # 真正执行
deepsky pi --run --retry-failed
deepsky pi --run --output E:\pi-out    # 批次输出改到别处（默认 vault）
```

`pi` 直接读整理后的组目录 `targets/<目标>/<机身>/<夜>/<组>/`，不依赖 `group` 产物；
需要旧行为时仍可 `--grouped-root` 指定 manifest 根。输出根默认 vault，账本：
`vault/deliver/pi/<机身>/ledger.json`。预期输出缺失即判 FAILED；
型号隔离断言失败会直接报错，不会跑出串型号的批次。

## 五、马赛克

```bash
deepsky mosaic panels    --dir ./mosaic
deepsky mosaic inventory --dir ./mosaic
deepsky mosaic manifest  --dir ./mosaic
deepsky mosaic check     --dir ./mosaic
deepsky mosaic solve     --dir ./mosaic    # 只写 solve_plan.txt，不执行求解
```

三断言：同目标、面板号 1..N 连续不重复、所有帧尺寸一致。

## 六、计划与导出

```bash
deepsky plan --week 2026-12-14                 # dry-run
deepsky plan --week 2026-12-14 --apply         # 落库（版本 +1）
deepsky plan --week 2026-12-14 --apply --export data/deliver/plans
```

`--export` 产出 `plan_<机身>.csv / .json / .png`（PNG 为甘特图，状态着色）。

## 七、回写与补拍

```bash
deepsky import --dir data/targets   # 导入会自动匹配 slot（机身按 FITS 头识别）
deepsky writeback --device seestar-s50 --date 2026-12-19
deepsky reshoot                 # 补拍清单
deepsky reshoot --apply         # 标记需补拍
deepsky reshoot --csv 补拍.csv
```

slot 判定：0 分钟 → MISSED；≥ 计划 95% → DONE；其余 → PARTIAL。

## 八、成品验收

```bash
deepsky artifact register --target 1 --kind FINAL --file out/final.tif
deepsky artifact accept --id 1
deepsky artifact reject --id 1 --reason 星点拖尾 --deficit-min 45
deepsky artifact list --target 1
```

## 九、桌面界面（源码遗留，不随发布物提供）

> 0.6.1 起发布物只有 `deepsky` 一个命令行入口：`[project.scripts]` 不再有
> `deepsky-gui`，Windows 包也只产出 `deepsky.exe`，因此不会出现“点错 GUI”的情况。
> 管理界面请使用静态站点（见「九·五」）。
> 本章保留的描述仅适用于**从源码运行**：需要自行安装 `.[gui]`，并且不是站点或
> 任何 CLI 功能的前置条件。

```bash
# 仅源码内可用（发布包不提供）
python -m deepsky_studio.gui --data-root ./data
```

六个标签页：素材整理、筛片、进度、计划、配置、高级；
首次运行弹向导（站点、设备、星表）。无显示环境可用 `QT_QPA_PLATFORM=offscreen` 做冒烟。

### 主链路：整理 → 外部筛片 → 回填 → 进度

1. **素材整理**
   - 主链路只有 **源目录 + vault** 两个根：先选择 **vault** 并点「保存 vault 到配置」；
     配置会写入数据库，下一次启动自动沿用；「配置」页也能改同样的路径。
     未配置时页面会提示，且「确认执行」会被拦住，避免误用默认数据根。
     旧配置里的 workspace 会被忽略（不再要求）。
   - 选源目录与机身，点「预览」：显示目标、机身、夜、组、将移动帧数与冲突；
   - 执行前会预检：源目录可读、vault 可写、源与 vault 不重叠、路径长度合法，
     并抽样检查只读/被占用/云占位文件。问题会带具体路径与建议，例如：
     ```
     [文件只读，移动会失败] D:\shots\a.fit
       建议：去掉只读属性；或改用「仅入库/索引」保留原地文件。
     [vault 位于源目录内，整理会把目标目录当成素材反复扫描] D:\shots\cloud
       建议：把 vault 指到源目录之外，或改用「仅入库/索引」。
     ```
   - 源目录与 vault 相同、或 vault 在源目录内时，默认移动会被阻止；
     请改用「仅入库/索引」或换目录。
   - 「确认执行」把素材移动到
     `vault/targets/<目标>/<机身>/<天文夜>/<滤镜>_<曝光>s_g<gain>_b<bin>/`；
     勾选「整理后自动入库/索引」会同时写库并匹配计划槽；
   - 「仅入库/索引」不移动文件，只索引已有素材；
   - 「撤销上次整理」按 `logs/organize-*.jsonl` 把文件搬回原目录；
     部分文件移动失败时，已移动清单与日志仍保留，可直接撤销。
   - 「检查库路径」显示 vault 是否存在、缺失路径数量与示例；vault 被搬走时
     不会自动新建空 vault，改用「配置」页的「重新定位根目录…」。

2. **筛片**
   - 「导出筛片清单」写 `vault/targets/screen/screen_input.csv`，列为
     路径/目标/夜/机身/滤镜/曝光（已删除帧自动跳过）；
   - CLI 的 `deepsky screen export` 按 `library.db` 的未删除帧导出，列为
     `file,target,night,device,filter,exposure_s,gain,binning,size_bytes,group,group_dir`，
     同时写 `screen_groups.csv`（`group,group_dir,frames,target,device,night,filter,exposure_s,gain,binning`），
     供 `pi-subframe --all` 使用；`--out DIR` 可改输出目录；
   - 在 PixInsight SubframeSelector 或 AstroStack 里筛片，得到结果 CSV
     （至少含 `file` 与 `Approved`，1=保留、0=判废；可选 `Weight/FWHM/Eccentricity/reject_reason`）；
   - 选择结果 CSV（工具下拉只用于提示），点「回填结果 CSV」：
     只把判废帧标 `EXTERNAL_REJECTED`，通过帧保持 `ACCEPTED`，进度/缺口立即更新；
     结果归档为 `screen/screen_result.csv`；
   - 勾选「回填时删除判废帧」会先预演数量，再弹确认框（文案明确「已删除不可恢复」）；
     确认后删文件并标 `DELETED`，执行中可取消，取消后报告已删除数量。
   - 批量筛片 `pi-subframe --all` 的输入优先级：`--groups-csv` →
     `vault/targets/screen/screen_groups.csv` → vault 组目录
     `targets/<目标>/<机身>/<夜>/<组>/` → 旧 `deliver/grouped` manifest（兼容）；
     默认只生成脚本，`--run` 才调用 PixInsight。

3. **计划 / 进度**
   - 计划页：预览（dry-run）、应用到计划、导出 CSV/JSON/PNG；
   - 进度页显示累计有效积分与缺口汇总，可按最小缺口一键标记「需补拍」。

4. **配置**
   - vault 路径、「检查库路径」、「重新定位根目录…」、迁移旧目录、撤销迁移、清理 workspace。

5. **高级（可选）**
   - WBPP 批量筛片、WBPP 账本预览；马赛克仍用 CLI `deepsky mosaic check`。
   - 主链路不需要 group，也不要求先生成硬链接交付包。

### 进度与取消（0.4.1）

四个会动文件的操作都有真实进度，service 层统一用
`ProgressEvent(phase, processed, total, current_path, message)` 回调，CLI（以及源码内遗留 GUI）共用同一套服务：

| 操作 | phase | 总量来源 |
| --- | --- | --- |
| 素材整理 | `organize`（入库阶段 `index`） | 先预扫描出的落位动作数 |
| 旧目录迁移 | `layout` | 预扫描出的待迁移文件数（按组落位） |
| 回填/删除判废帧 | `cull` | 筛片清单里的帧数 |
| 清理 workspace | `clean` | 先 rglob 预扫描出的文件数 |

- **CLI**：`--yes` 执行阶段实时打印单行进度，例如
  `[organize] 12/300 D:\shots\M42_0007.fit 已移动`；`--json` 模式不打印进度。
- **源码内 GUI**：整理、迁移、删除判废帧、清理 workspace 都在后台线程执行，
  主线程只按信号刷新 UI，不使用 `processEvents()` 假响应；执行期间窗口可拖动。
  进度对话框显示阶段、进度条、当前文件、已处理/总数；总量无法预知时进度条为不定态。
- **取消是协作式的**：点「取消」后当前文件处理完即停止，不会写坏日志。
  - 整理、迁移停止后 JSONL 日志完整，仍可用「撤销上次整理 / 撤销迁移」回滚；
  - 删除判废帧停止后会报告「已删除 N 个」，未处理的帧保持原状；
  - 清理 workspace 停止后报告已删除文件数，剩余文件保留。
- **删除不可恢复**：删除判废帧与清理 workspace 的确认框都明确「已删除不可恢复」，
  删除只保留判废记录（DB 里 `qc_status` 历史仍在）。
- SQLite 连接不跨线程：源码内 GUI 的后台任务在 worker 线程内新建容器（新连接），
  与 CLI 走同一 service 逻辑，行为一致。

## 九·五、静态站点（0.6.0，推荐）

```bash
deepsky site export --out dist/site       # 导出数据 + 复制 site/ 静态前端
deepsky site ingest --screening 结果.csv   # 回填筛片并自动重导出
```

`dist/site/index.html` 可直接双击打开；部署到 Trae 静态站点时把 `dist/site/`
整个目录当站点根，无构建、无 CDN、无后端。默认不输出绝对路径
（`--include-paths` 仅限私有场景）。完整说明见 [site.md](site.md)：
日常流程、CSV 契约、隐私边界与页面清单。

## 十、打包（Windows）

```bat
packaging\build_windows.bat
```

产物 `dist\deepsky-studio\deepsky.exe`，整目录拷走即可离线运行；
离线星历见 `resources/ephemeris/README.md`。

必须用 **64 位 Python**：构建脚本会先检查 `sys.maxsize`，32 位直接失败并提示重装；
`deepsky verify` 也会打印 Python 位数（32 位时给出 MemoryError 风险警告）。
4K 帧单帧像素约 15.8MiB，32 位进程 2GB 地址空间不足以批量入库。
