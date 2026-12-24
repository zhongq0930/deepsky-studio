# DeepSky Studio

深空摄影素材管理与巡星计划一体化工具（Python 3.11+，SQLite，本地离线优先）。

- CLI：`deepsky`（素材落位 / 分组 / WBPP 批次 / 马赛克 / 计划 / 导入 / 补拍 / 成品验收）
- GUI：`deepsky-gui`（PySide6 八页：素材整理、筛片、计划、进度通道、素材库、补拍清单、高级、配置）

## 快速开始

```bash
uv venv .venv --python 3.13
uv pip install -e ".[dev,imaging]"        # 开发
# 或：uv pip install -e ".[imaging,gui]"  # 含桌面 GUI

deepsky verify --data-root ./data          # 建库 + 检查随包资源
deepsky organize --dir D:\Seestar --yes    # 只在 vault 内落位（先 dry-run 看计划）
deepsky group --by-night                   # 分组落盘到 workspace/deliver/grouped
deepsky pi-subframe --all --run            # 批量筛片：所有组一次生成并调用 PI
deepsky cull --report subframe.csv --delete-rejected --yes   # 判废并删除
deepsky archive --yes                      # workspace 副本与 master 归档回 vault
deepsky layout migrate                     # 旧 sessions/<夜>_<机身>/ → <目标>/<机身>/<夜>/
deepsky pi --run                           # WBPP 批次
deepsky mosaic check --dir ./mosaic        # 马赛克三断言
```

## GUI 主链路（推荐）

```bash
deepsky-gui --data-root ./data
```

1. **素材整理**：先选 vault / workspace 并「保存路径到配置」（配置页同样可改）→ 选源目录 → 预览
   （目标/夜/机身/将移动数量 + 可写性/重叠/只读/云占位预检，错误带具体路径与建议）
   → 确认执行（只在 vault 内落位）→ 自动入库/索引；源与 vault 重叠时阻止移动，可改用「仅入库/索引」。
   部分失败会保留已移动清单与可撤销日志。
2. **筛片**：导出 `vault/targets/screen/screen_input.csv`（路径/目标/夜/机身/滤镜/曝光）
   → 用 PI SubframeSelector 或 AstroStack 筛片 → 回填结果 CSV（只标判废，通过帧照常计进度）
   → 可选删除判废帧（默认预演，确认框明确「已删除不可恢复」，执行中可取消并报告已删除数量）。
   结果会归档到同目录 `screen_result.csv`。
3. **计划**：dry-run 预览 / 应用到计划 / 导出 CSV、JSON、PNG。
4. **进度通道 / 补拍清单**：回填后自动更新缺口；补拍清单可一键标记「需补拍」。

`group` / `pi` / `mosaic` 是可选高级入口（GUI「高级」页只做预览），主链路不需要先分组。

整理 / 迁移 / 删除判废帧 / 清理 workspace 都有真实进度：service 层回调
`ProgressEvent(phase, processed, total, current_path, message)`，CLI 实时打印单行进度，
GUI 在后台线程执行并在主线程刷新进度条与当前文件，可随时取消（协作式停止，
整理/迁移的 JSONL 日志仍可撤销，删除会报告已删除数量）。

## 数据根：vault（云同步）+ workspace（本地临时）

```
<vault_root>/                 云同步目录：素材长期保存
  targets/<目标>/<机身>/<天文夜>/         第十期布局（夜是机身下的子层）
  targets/<目标>/sessions/<夜>_<机身>/    旧布局，只读兼容；用 layout migrate 迁移
  stacks/  finals/            archive 归档的 master / 成品

<workspace_root>/             本地临时工作区（与 vault 同盘才能硬链接）
  deliver/grouped/<目标>/<机身>/<滤镜>_<曝光>s_g<gain>_b<bin>/
  deliver/grouped/<目标>/<机身>/<天文夜>/<组名>/   加 --by-night 时
  deliver/pi/<机身>/           WBPP 账本、SubframeSelector 批量脚本
  deliver/mosaic/  deliver/reports/
  stacks/<机身>/<目标>/<组>/    PI master 先落本地，由 archive 归档
  logs/

<data_root>/library.db        索引库与元数据（plans/profiles/rules/logs）
```

旧布局迁移：`deepsky layout migrate`（默认 dry-run，`--yes` 执行，
`--undo logs/layout-*.jsonl` 回滚），GUI 的素材整理/配置页也有「迁移旧目录…」入口。

`--vault-root` / `--workspace-root` 或 `DEEPSKY_VAULT_ROOT` / `DEEPSKY_WORKSPACE_ROOT`
指定双根；都不给时都回落到 `--data-root`，与旧版行为一致。

纪律：`organize` 不会把素材移出 vault；`group` 只写 workspace；`cull --delete-rejected`
默认 dry-run，`--yes` 才删；删除只作用于 vault/workspace 内的路径，并在 DB 标
`storage_state='DELETED'`，判废帧不计进度。PI 筛片参数全部在
`resources/pi/subframe_defaults.yaml`，PJSR API 与 PI 命令行开关标注“待实机验证”。

## 文档

- [架构说明](docs/architecture.md)
- [开发方案（分期与验收）](docs/development_plan.md)
- [使用手册](docs/manual.md)
- [离线星历说明](resources/ephemeris/README.md)

## 开发

```bash
.venv/bin/python -m pytest -q         # 单元测试
uv lock                               # 更新 uv.lock
```

Windows 打包：执行 `packaging\build_windows.bat`（PyInstaller onedir，
产物 `dist\deepsky-studio\deepsky.exe`，随包带 `resources/`）。

## 许可

MIT。
