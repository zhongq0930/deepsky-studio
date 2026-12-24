# 架构说明

## 分层

```
src/deepsky_studio/
  domain/        纯计算、零 IO（实体、调度、曝光、命名、分组、PI 参数、马赛克断言、计划导出）
  ports/         Protocol：AnalysisAdvisor / CatalogProvider 等可插拔边界
  adapters/      所有外部 IO：FITS 读取与头扫描、筛片清单、文件操作、PI 参数 YAML、星表 CSV
  data/          SQLite 连接、版本化迁移、Repository（SQL 只出现在这里）
  services/      用例编排：import / planning / plan_lifecycle / plan_export / writeback /
                 reshoot / artifact / organize / group / pi / mosaic
  app/           装配根（composition）、路径约定（paths）、首启播种（bootstrap）、星历加载
  cli/           argparse 入口，只做参数解析与展示
  gui/           PySide6 五页 + 首启向导；GuiFacade 可脱离 Qt 单测
```

依赖方向：`cli/gui → services → ports/domain`，`adapters/data` 只被 `services/app` 注入。
domain 不 import adapters；service 不写 SQL。

## 数据契约

| 位置 | 内容 | 约定 |
| --- | --- | --- |
| `data/` 无（项目内） | SQLite `library.db` | 迁移 `data/migrations/NNNN_*.sql`，`schema_version` 只增不改 |
| `resources/catalogs/*.csv` | 内置星表 | 字段兼容 `designation, ra_deg, dec_deg, ...` |
| `resources/profiles/*.yaml` | 设备画像 | 新增字段必须可选 |
| `resources/rules/filter_alias.yaml` | 通道别名 | 未命中一律 `UNKNOWN` |
| `resources/rule_tables/exposure_rules.yaml` | 曝光规则表 | 理想积分兜底来源 |
| `resources/pi/wbpp_defaults.yaml` | WBPP 参数 | 全部参数在此，代码不写死；占位符见文件头 |

## 产物结构

- 落位：`targets/<目标>/<机身>/<天文夜>/<原文件名>`（旧 `sessions/<夜>_<机身>/` 只读兼容）
- 分组：`deliver/grouped/<目标>/<机身>/<滤镜>_<曝光>s_g<gain>_b<bin>/`
  （`manifest.json`、`approved/`、`flagged/`、`screen.log`；硬链接优先，复制兜底）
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
