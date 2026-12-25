# 静态站点（0.6.0 起；0.6.1 起发布物只有 deepsky 命令）

Python 端只做**本地整理、导出与数据计算**；管理界面是一个纯静态前端（`site/`），
可以部署到 Trae 的静态站点托管，也可以直接双击 `index.html` 本地查看。
本版**没有后端、没有登录、没有服务器依赖**：站点只读取一份数据快照。

## 日常流程

```
素材整理 / 迁移（CLI；源码内遗留 GUI 不再随发布物提供）
        ↓
外部筛片（PI SubframeSelector / AstroStack）
        ↓
把结果 CSV 发到对话 / 本地保存
        ↓
deepsky site ingest --screening 结果.csv [--out dist/site]
        ↓
站点数据更新（data.json / data.js），前端刷新即可
```

只想刷新数据、不重新筛片时用：

```bash
deepsky site export --out dist/site
```

- 默认输出目录 `dist/site`；
- 导出会复制 `site/` 下的 HTML/CSS/JS，并生成 `data.json` 与 `data.js`；
- `data.js` 内容是 `window.DEEPSKY_DATA = {...}`，所以 `file://` 双击
  `index.html` 也能直接打开（不依赖本地 HTTP 服务器）。

## Trae 静态部署

1. 本地生成站点目录：

   ```bash
   deepsky site export --out dist/site
   ```

2. 把 `dist/site/` 整个目录作为静态站点根目录部署到 Trae（静态站点 / 预览服务）。
3. 站点入口是 `index.html`，无需构建、无需 Node、无 CDN 外链。
4. 数据更新后重新执行 `deepsky site export`（或 `site ingest`）并重新部署即可；
   站点自身不写入任何内容。

> 隐私建议：站点包含你的拍摄统计与目标名，建议使用**私有链接**（不公开索引）。
> 默认数据里没有绝对路径，只有相对 vault 的路径或聚合数字。

## 数据契约（`data.json` / `data.js`）

顶层字段：

| 字段 | 说明 |
| --- | --- |
| `schema` | 固定 `deepsky-site/1`，前端据此判断兼容性 |
| `version` | 生成数据的 DeepSky Studio 版本 |
| `generated_at` | 数据生成时间（本地时区 ISO8601） |
| `privacy` | `{include_paths, note}`：是否包含绝对路径 |
| `overview` | 目标数、session 数、帧数、通过/判废/未筛、有效积分、缺口、观测夜 |
| `targets` | 目标 × 通道进度：`ideal_hours` / `accumulated_hours` / `gap_hours` / `last_shot_date` |
| `sessions` | 目标 / 机身 / 天文夜 / 滤镜 / 曝光 / gain / bin / 帧数 / 通过 / 判废 / 未筛 / 有效积分 |
| `plans` | 活跃计划槽（夜、目标、滤镜、状态、计划时长、UTC 时段、最高高度） |
| `artifacts` | 成品与验收结论（`decision`: `ACCEPTED` / `REJECTED` / `null`） |
| `screening` | 筛片待办（待筛 session、未筛帧数、CSV 契约） |

“通过 / 判废 / 未筛”的口径：

- **判废**：`qc_status='EXTERNAL_REJECTED'`（或 `REJECTED`）的帧；
- **未筛**：该 session 还没有外部筛片结论，帧按保留计但计入“未筛”；
- **通过**：已筛 session 里 `qc_status='ACCEPTED'` 且未被删除的帧。

## 筛片 CSV 契约（`site ingest --screening`）

复用现有的外部筛片解析器，兼容 PI SubframeSelector 与 AstroStack 导出：

- 至少需要两列：**文件标识**（`file` / `filename` / `path` / `文件` / `文件名`）
  与**判定**（`Approved` / `approved` / `status` / `判定` / `是否保留` / `保留`）；
- 可选：原因列（`reject_reason` / `reason` / `原因` / `备注`）、`Weight` 列；
- 判定取值：
  - 通过：`1` / `TRUE` / `YES` / `Y` / `OK` / `PASS` / `通过` / `保留` / `合格` / 非零数字；
  - 判废：`0` / `FALSE` / `NO` / `FAIL` / `BAD` / `判废` / `不合格`；
  - 其它文本（如 AstroStack 的“拖尾”“云”）一律按判废处理。
- 文件标识可以是完整路径，也可以只是文件名；按路径/文件名匹配库内帧。

示例（最小可用）：

```csv
file,Approved,reason
f0001.fit,1,
f0002.fit,0,拖尾
f0003.fit,1,
```

中文表头示例：

```csv
文件,判定,原因
f0001.fit,通过,
f0002.fit,判废,云
```

`site ingest` 的行为：

- 幂等：同一份 CSV 重复执行，判定与站点数字不变；
- 判定后把 CSV 归档到 `vault/targets/screen/screen_result.csv` 便于回溯；
- 默认只写 `qc_status`，不动磁盘文件；`--delete-rejected` 只是 dry-run，
  必须再加 `--yes` 才会真的删除判废帧；
- 成功后自动重导出站点数据（`--out` 与 `site export` 相同）。

## 隐私边界

- 站点是**只读快照**：没有后端、没有登录，前端不会回写数据库；
- 默认不输出绝对路径：`source` 是相对 vault 的路径或 `null`，其余字段是聚合值；
- 需要私有场景（本机调试）时才加 `--include-paths`，它会写入
  `source_abs` / `file_abs` 等绝对路径字段，**不要把这种产物公开部署**；
- 站点文件不含任何外部请求（无 CDN、无统计脚本、无字体外链），
  部署在私有链接下即可满足“只看数据、不外泄路径”的要求。

## 前端页面

- **总览**：关键指标卡片、目标 × 通道进度条、成品验收状态；
- **素材库**：session 表格，支持按目标 / 机身 / 夜 / 滤镜筛选；
- **计划**：活跃计划槽与状态；
- **筛片**：待筛 session 列表 + CSV 契约提示；
- 顶部显示版本与数据更新时间；空数据会显示引导文案；
- `index.html?demo=1` 用 `demo.js` 的示例数据预览页面样式（示例数据不写进业务数据）。

## 与桌面界面的关系（0.6.1）

发布物只有 `deepsky` 一个命令，`deepsky-gui` 已从 `[project.scripts]` 移除，
Windows 包也只产出 `deepsky.exe`；`src/deepsky_studio/gui/` 只是源码遗留：

- 管理界面就是本静态站点，站点不依赖 GUI，GUI 也不是站点的前置条件；
- 安装 `deepsky`（`pip install -e .[imaging]`）不会装 PySide6，核心命令也不 import Qt；
- 从源码运行 GUI 需自行安装 `.[gui]`，且不随发布包分发。
