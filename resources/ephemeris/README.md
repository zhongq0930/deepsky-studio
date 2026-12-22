# 离线星历（resources/ephemeris）

程序按以下顺序找 `de421.bsp`：

1. 环境变量 `DEEPSKY_EPHEMERIS_DIR` 指定的目录
2. 本目录（`resources/ephemeris/`）
3. `skyfield-data` 包内置数据目录
4. 联网下载（离线环境会失败，不推荐）

## 离线准备

```bash
python - <<'PY'
import shutil, pathlib, skyfield_data
src = pathlib.Path(skyfield_data.__file__).parent / "data" / "de421.bsp"
dst = pathlib.Path("resources/ephemeris")
dst.mkdir(parents=True, exist_ok=True)
shutil.copy2(src, dst / "de421.bsp")
print(dst / "de421.bsp")
PY
```

`*.bsp` 已在 `.gitignore` 中忽略（体积大，不随仓库分发）；打包时
`packaging/deepsky_studio.spec` 会把整个 `resources/` 一起塞进 `dist/`。

## 校验

```bash
deepsky verify --json    # resources 全为 true，且能建库
deepsky plan --week 2026-12-14
```
