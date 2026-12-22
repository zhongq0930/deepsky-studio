# DeepSky Studio

深空摄影素材管理与巡星计划一体化工具（Python 3.11+，SQLite，本地离线优先）。

- CLI：`deepsky`（素材落位 / 分组 / WBPP 批次 / 马赛克 / 计划 / 导入 / 补拍 / 成品验收）
- GUI：`deepsky-gui`（PySide6 五页：计划、进度通道、素材库、补拍清单、配置）

## 快速开始

```bash
uv venv .venv --python 3.13
uv pip install -e ".[dev,imaging]"        # 开发
# 或：uv pip install -e ".[imaging,gui]"  # 含桌面 GUI

deepsky verify --data-root ./data          # 建库 + 检查随包资源
deepsky organize --dir D:\Seestar --yes    # 按 目标/夜/机身 落位（先 dry-run 看计划）
deepsky group --dir ./data/targets         # 分组落盘到 deliver/grouped
deepsky pi                                # WBPP 批次 dry-run；确认后 --run
deepsky mosaic check --dir ./mosaic        # 马赛克三断言
```

## 数据根目录

```
<data_root>/
  library.db
  targets/<目标>/sessions/<夜>_<机身>/
  deliver/grouped/<目标>/<机身>/<滤镜>_<曝光>s_g<gain>_bin<bin>/
  deliver/pi/<机身>/
  deliver/mosaic/<目标>/
  deliver/plans/  deliver/reports/
  logs/  profiles/  rules/  stacks/  finals/  _inbox/  quarantine/
```

默认数据根为当前目录下 `.deepsky-studio`，可用 `--data-root` 或 `DEEPSKY_DATA_ROOT` 覆盖；
素材只按引用入库，不复制原始文件。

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
