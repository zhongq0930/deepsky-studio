# 开发方案（分期与验收）

版本线：`0.1.0`。每期都必须 `pytest` 全绿后提交。

## 第一期：地基

- 数据根与目录树、SQLite 迁移器、站点/设备/星表播种
- 领域实体与三正交状态（shoot / plan / review）
- 验收：`deepsky verify` 建库建树、schema_version 正确

## 第二期：计划与素材

- 周/月计划生成（dry-run / `--apply` 版本化落库）
- 递归导入素材（目标×夜×机身×滤镜×曝光 session、像素哈希去重、外部筛片清单）
- 通道进度视图与 CSV 导出
- 验收：`plan` / `import` / `channels` 可用，单测覆盖维度与去重

## 第三期：整理与后期流水线

- `organize`：目标/夜/机身落位，dry-run、`--yes`、JSONL 日志 + `--undo`，重名异尺寸进冲突
- `group`：目标×机身×滤镜×曝光×gain×binning 分组，`deliver/grouped` 下 manifest/approved/flagged/screen.log，硬链接优先复制兜底，尺寸冲突整组拒绝
- `pi`：批次账本按机身隔离，WBPP 参数全走 YAML，dry-run/`--run`、型号隔离断言、预期输出判定、断点续跑/`--retry-failed`
- `mosaic`：panels/inventory/solve/manifest/check，三断言；solve 只生成计划，不生成假脚本
- 验收：120 项单测通过

## 第四期：闭环回写

- 计划版本化与 CSV/JSON/PNG 导出（PNG 标准库手写，不引入 Pillow）
- slot 状态 DONE/PARTIAL/MISSED 回写（按目标×滤镜对齐通过帧分钟数）
- 导入自动匹配 slot（同机身×夜×目标×滤镜的活跃 PLANNED 槽）
- `ReshootService` 与 `reshoot` 命令（缺口清单、`--apply` 标记需补拍）
- artifact `register/accept/reject/list`，验收回写 review_state，判退可触发需补拍
- 验收：137 项单测通过

## 第五期：桌面 GUI

- PySide6 五页：计划、进度通道、素材库、补拍清单、配置
- 首启向导：站点 → 设备与星表
- `GuiFacade` 收敛只读视图，可脱离 Qt 单测
- 验收：offscreen 冒烟能建窗、五页齐全；未装 PySide6 时测试跳过

## 第六期：交付与运维

- PyInstaller onedir spec + Windows 构建脚本
- 离线星历说明（`resources/ephemeris/README.md`，`*.bsp` 不入库）
- 文档：README、architecture、development_plan、manual
- 依赖收敛与 `uv.lock`
- 验收：`uv lock` 成功、`pytest` 全绿、构建脚本可在 Windows 一键出包

## 待办（后续版本）

- 真实 PI 调用联调（当前为命令生成 + 账本判定，执行需本机装 PixInsight）
- 求解器（ASTAP）实跑接入，当前只生成 solve_plan.txt
- GUI 写操作（目前五页以只读展示 + 刷新为主）
