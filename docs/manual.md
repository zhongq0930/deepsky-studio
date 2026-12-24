# 使用手册

## 安装

```bash
uv venv .venv --python 3.13
uv pip install -e ".[imaging]"       # CLI + FITS 读取
uv pip install -e ".[imaging,gui]"   # 另加桌面界面
```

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

落位规则（第十期）：`targets/<目标>/<机身>/<天文夜>/<原文件名>`。
目标/夜/机身来自 FITS 头（`OBJECT`/`DATE-OBS`/`INSTRUME`），`--device` 可强制覆盖。
同名不同尺寸不会覆盖，列在「冲突」里。

旧布局 `targets/<目标>/sessions/<夜>_<机身>/` 仍可读；迁移命令：

```bash
deepsky layout migrate                 # dry-run：列出目录与文件数
deepsky layout migrate --yes           # 执行，写 logs/layout-*.jsonl 并更新 DB 路径
deepsky layout migrate --undo data/logs/layout-20261225-101500.jsonl
```

GUI 的「素材整理」「配置」页都有「迁移旧目录…」按钮（先预览再确认）和「撤销迁移」；
「配置」页另有「清理 workspace…」，删除前会提示「已删除不可恢复」，并显示进度、可取消。

## 三、分组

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
    output_dir: "{data_root}/deliver/pi/{device}/{target}/{group}"
    expected_outputs: ["{output_dir}/master/masterLight_BIN-{binning}_WCS_{filter}.xisf"]
```

```bash
deepsky pi                    # dry-run：列出命令与输出目录
deepsky pi --run              # 真正执行
deepsky pi --run --retry-failed
```

账本：`deliver/pi/<机身>/ledger.json`。预期输出缺失即判 FAILED；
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
deepsky import --dir data/targets --device seestar-s50   # 导入会自动匹配 slot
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

## 九、桌面界面

```bash
deepsky-gui --data-root ./data
# 或 python -m deepsky_studio.gui
```

八个标签页：素材整理、筛片、计划、进度通道、素材库、补拍清单、高级、配置；
首次运行弹向导（站点、设备、星表）。无显示环境可用 `QT_QPA_PLATFORM=offscreen` 做冒烟。

### 主链路：整理 → 外部筛片 → 回填 → 进度

1. **素材整理**
   - 先选择 **vault**（云同步目录）与 **workspace**（本地临时目录），点「保存路径到配置」；
     配置会写入数据库，下一次启动自动沿用；「配置」页也能改同样的两个路径。
     未配置时页面会提示，且「确认执行」会被拦住，避免误用默认数据根。
   - 选源目录与机身，点「预览」：显示目标、夜、机身、将移动帧数与冲突；
   - 执行前会预检：源目录可读、vault/workspace 可写、源与 vault 不重叠、路径长度合法，
     并抽样检查只读/被占用/云占位文件。问题会带具体路径与建议，例如：
     ```
     [文件只读，移动会失败] D:\shots\a.fit
       建议：去掉只读属性；或改用「仅入库/索引」保留原地文件。
     [vault 位于源目录内，整理会把目标目录当成素材反复扫描] D:\shots\cloud
       建议：把 vault 指到源目录之外，或改用「仅入库/索引」。
     ```
   - 源目录与 vault 相同、或 vault 在源目录内时，默认移动会被阻止；
     请改用「仅入库/索引」或换目录。
   - 「确认执行」把素材移动到 `vault/targets/<目标>/<机身>/<天文夜>/`；
     勾选「整理后自动入库/索引」会同时写库并匹配计划槽；
   - 「仅入库/索引」不移动文件，只索引已有素材；
   - 「撤销上次整理」按 `logs/organize-*.jsonl` 把文件搬回原目录；
     部分文件移动失败时，已移动清单与日志仍保留，可直接撤销。

2. **筛片**
   - 「导出筛片清单」写 `vault/targets/screen/screen_input.csv`，列为
     路径/目标/夜/机身/滤镜/曝光（已删除帧自动跳过）；
   - 在 PixInsight SubframeSelector 或 AstroStack 里筛片，得到结果 CSV；
   - 选择结果 CSV（工具下拉只用于提示），点「回填结果 CSV」：
     只把判废帧标 `EXTERNAL_REJECTED`，通过帧保持 `ACCEPTED`，进度/缺口立即更新；
     结果归档为 `screen/screen_result.csv`；
   - 勾选「回填时删除判废帧」会先预演数量，再弹确认框（文案明确「已删除不可恢复」）；
     确认后删文件并标 `DELETED`，执行中可取消，取消后报告已删除数量。
   - 已分组的用户可用「一键批量筛片」调用 `pi-subframe --all`（可选，非主链路）。

3. **计划 / 进度 / 补拍**
   - 计划页：预览（dry-run）、应用到计划、导出 CSV/JSON/PNG；
   - 进度通道页显示累计有效积分与缺口汇总；
   - 补拍清单页按最小缺口过滤，可一键标记「需补拍」。

4. **高级（可选）**
   - 分组与 WBPP 账本预览；马赛克仍用 CLI `deepsky mosaic check`。
   - 主链路不需要 group/pi，也不要求先生成硬链接交付包。

### 进度与取消（第十一期）

四个会动文件的操作都有真实进度，service 层统一用
`ProgressEvent(phase, processed, total, current_path, message)` 回调，CLI 与 GUI 共用同一套服务：

| 操作 | phase | 总量来源 |
| --- | --- | --- |
| 素材整理 | `organize`（入库阶段 `index`） | 先预扫描出的落位动作数 |
| 旧目录迁移 | `layout` | 预扫描出的待迁移目录数 |
| 回填/删除判废帧 | `cull` | 筛片清单里的帧数 |
| 清理 workspace | `clean` | 先 rglob 预扫描出的文件数 |

- **CLI**：`--yes` 执行阶段实时打印单行进度，例如
  `[organize] 12/300 D:\shots\M42_0007.fit 已移动`；`--json` 模式不打印进度。
- **GUI**：整理、迁移、删除判废帧、清理 workspace 都在后台线程执行，
  主线程只按信号刷新 UI，不使用 `processEvents()` 假响应；执行期间窗口可拖动。
  进度对话框显示阶段、进度条、当前文件、已处理/总数；总量无法预知时进度条为不定态。
- **取消是协作式的**：点「取消」后当前文件处理完即停止，不会写坏日志。
  - 整理、迁移停止后 JSONL 日志完整，仍可用「撤销上次整理 / 撤销迁移」回滚；
  - 删除判废帧停止后会报告「已删除 N 个」，未处理的帧保持原状；
  - 清理 workspace 停止后报告已删除文件数，剩余文件保留。
- **删除不可恢复**：删除判废帧与清理 workspace 的确认框都明确「已删除不可恢复」，
  删除只保留判废记录（DB 里 `qc_status` 历史仍在）。
- SQLite 连接不跨线程：GUI 的后台任务在 worker 线程内新建容器（新连接），
  与 CLI 走同一 service 逻辑，行为一致。

## 十、打包（Windows）

```bat
packaging\build_windows.bat
```

产物 `dist\deepsky-studio\deepsky.exe`，整目录拷走即可离线运行；
离线星历见 `resources/ephemeris/README.md`。
