# 素材入库链路：开发文档

状态：草案。对照代码为 deepsky-studio 0.6.1（`24fcd95`）与 pan-cleaner（`5fe326a`）。

## 1. 目标

把「网盘转存 → 下载 → 整理入库 → 筛片 → 备份」做成一条链路，合并后由单一命令行 `deepsky` 驱动。
网盘的下载和最后的同步由人手动完成，其余步骤由工具完成。

不在范围内：网盘的上传和下载接口、GUI、第 9 步的网盘同步。

## 2. 链路

| 步骤 | 做什么 | 执行方 | 现有实现 | 状态 |
|---|---|---|---|---|
| 1 转存 | 把分享里的素材转存到网盘 `/seestar/` 下，目录名带型号（S50P 或 S30P） | 人工 | `baidu seestar-ingest` 只处理目录名中恰好出现一个型号的目录 | 已支持 |
| 2 归类去重 | 扫描 `/seestar` 下的新目录，按型号合并，内容相同的副本删除 | 工具 | `baidu seestar-ingest` | 需改造，见 3.2 |
| 3 下载 | 用网盘客户端把「待下载」目录下载到本地 | 人工 | 无 | 不做 |
| 4 确认下载 | 本地文件与云端按大小和 md5 匹配，匹配成功的云端文件移到「已下载」 | 工具，量少可手动 | `baidu staging-match --target <目标> --download-dir <本地目录>` | 已支持 |
| 5 整理入库 | 读 FITS 头，按默认布局把文件移入 vault 并写库 | 工具 | `deepsky organize --dir <本地目录>` | 已支持 |
| 6 导出筛片清单 | 生成待筛片的文件清单 | 工具 | `ScreeningService.export_input`，只有 GUI 调用 | 缺 CLI 命令 |
| 7 筛片 | 用 PixInsight SubframeSelector 或 AstroStack 筛片 | 人工 | `deepsky pi-subframe --all` 可生成批量脚本 | 需改造，见 4.4 |
| 8 回填 | 读筛片结果，标记通过或判废，不删除判废帧 | 工具 | `deepsky site ingest --screening <结果>` 或 `deepsky cull --report <结果>`，均不加 `--delete-rejected` | 已支持 |
| 9 同步 | 用网盘客户端手动同步到网盘 | 人工 | 无 | 与代码无关 |

## 3. 与原设想的出入

3.1 **第 1 步没有固定的「待处理文件夹」。**
`seestar-ingest` 会检查 `/seestar` 下所有一级目录，按目录名识别型号。
目录名里没有型号，或同时出现 S50P 和 S30P，这个目录会被跳过。
因此转存时只需保证目录名带有且只带一个型号。

3.2 **第 2 步现在的落点不是「待下载」。**
`seestar-ingest` 把文件合并到 `/seestar/S50P`、`/seestar/S30P` 这样的型号目录，
而第 4 步的 `staging-match` 只认「待下载」目录，两者目前接不上。
需要让归类结果进入「待下载」并登记到状态库，这是合并后的主要开发项。

3.3 **第 3 步「把待下载移到已下载」对应的是 `staging-match`。**
名字相近的 `staging-confirm` 做的是另一件事：本地复核后删除云端「已下载」里的文件。
链路里不调用 `staging-confirm`，云端文件保持不动。

3.4 **手动搬动后状态库不会自动更新。**
手动在网盘里把文件从「待下载」拖到「已下载」后，`staging.db` 里仍是「待下载」。
需要在搬动后执行一次状态刷新。现有 `staging-status` 会调用 `sync_status`，
它能否识别手动搬动需要先验证，不能则补一个对账命令。

3.5 **第 4 步的筛片清单目前没有命令行入口。**
导出逻辑已经写好（`ScreeningService.export_input`），但只有 GUI 调用。
`pi-subframe --all` 读的也是旧流程的分组目录 `workspace/deliver/grouped`，不读 vault。

## 4. 开发任务

### 4.1 M1：合并 pan-cleaner

- 把 `src/providers/` 迁入 `deepsky_studio/cloud/providers/`，代码先原样迁移。
- 新增子命令 `deepsky cloud <网盘> <命令>`，参数与 pan-cleaner 现有命令一致。
- 「待下载」「已下载」「_dedupe_trash」继续作为代码里的常量，不改成配置项。
- 网盘数据（索引、状态库、计划 CSV）放到数据根下的 `cloud/<网盘>/`。
- `requests` 放进可选依赖组 `cloud`，不装该组时 `deepsky cloud` 给出明确提示。
- 迁移 pan-cleaner 现有的离线测试。

验收：原 pan-cleaner 的每个子命令都能通过 `deepsky cloud` 执行，离线测试全部通过；
不安装 `cloud` 组时其余命令不受影响。

### 4.2 M2：打通第 1 到第 4 步

- `seestar-ingest` 的落点改为 `/seestar/待下载/{型号}`。
- 归类后的文件写入 `staging.db`，状态为「待下载」。
- 暂存相关命令的 `--target` 统一为 `/seestar`。
- 提供状态刷新命令，覆盖手动搬动的情况（见 3.4）。

验收：转存一个新目录后执行 ingest，文件出现在 `/seestar/待下载` 对应型号下，
`staging-status` 显示数量与网盘一致；手动搬动若干文件后刷新，状态一致。

### 4.3 M3：可配置的整理规则（暂缓）

本阶段不排期，`deepsky organize` 继续使用默认布局。以下内容保留，供单独部署时参考。

- 新增配置项 `organize.layout`，值是目录模板，默认 `目标/设备/天文夜/组`。
- 默认值等价于现有布局 `targets/<目标>/<机身>/<天文夜>/<滤镜>_<曝光>s_g<增益>_b<合并>/`。
- 模板里可用的变量见 5.2。
- `deepsky organize` 执行前先打印前几条落位结果，便于确认模板效果。

验收：不配置时落位结果与当前版本完全一致；改成其他顺序后 `organize` 的预览和执行结果一致，
且可按落位日志回滚。

### 4.4 M4：筛片清单

- 新增 `deepsky screen export`，输出 `screen_input.csv` 和 `screen_groups.csv`，格式见 5.3。
- `pi-subframe --all` 改为以 `screen_groups.csv` 或 vault 的组目录为输入。

验收：整理入库后执行 `screen export`，清单覆盖库中全部未删除的帧，且与库内记录逐条一致。

### 4.5 可选：站点显示网盘状态

`deepsky site export` 导出时带上「待下载」「已下载」的数量和总大小。
只有希望站点上看到网盘进度时才做。

## 5. 约定

### 5.1 目录

```
/seestar/                              网盘根
  <转存目录，名带型号>/                 第 1 步的转存落点，由人工转存
  待下载/{S50P,S30P}/                   第 2 步的落点
  已下载/{S50P,S30P}/                   第 4 步的落点
  _dedupe_trash/                        去重回收站
<本地下载目录>/                         第 3 步的落点，不在 vault 内
<vault>/targets/<目标>/<机身>/<天文夜>/<组>/   第 5 步的落点，默认布局
<vault>/targets/screen/                 第 6 步的输出
```

### 5.2 整理规则模板（参考设计，暂不实现）

当前使用的默认布局是 `targets/<目标>/<机身>/<天文夜>/<滤镜>_<曝光>s_g<增益>_b<合并>/`。
下面是将来支持自定义时的设计，对应 4.3。

| 变量 | 含义 | 来源 |
|---|---|---|
| 目标 | 天体名，经星表归一 | FITS 头 `OBJECT`，缺失时取文件名或上级目录名 |
| 设备 | 机身 | FITS 头 `INSTRUME` 等字段，或 `--device` |
| 天文夜 | 拍摄夜 | FITS 头 `DATE-OBS`，按本地时区换算 |
| 组 | 滤镜、曝光、增益、合并方式的组合 | FITS 头 |

约束：`组` 必须保留，且是最内层目录。`目标`、`设备`、`天文夜` 可以调整顺序或省略。
缺失的值回落为 `UNKNOWN`、`unknown-device`、`UNKNOWN_NIGHT`，与现有规则一致。

### 5.3 筛片清单

`screen_input.csv` 每帧一行，在现有列的基础上增加 `group` 和 `group_dir`：

| 列 | 说明 |
|---|---|
| file | 文件路径 |
| target, night, device, filter | 目标、天文夜、机身、滤镜 |
| exposure_s, gain, binning | 曝光秒数、增益、合并方式 |
| size_bytes | 文件大小 |
| group, group_dir | 组名和组目录，新增 |

`screen_groups.csv` 每组一行，列出组目录、帧数和组的四个参数，供批量筛片脚本使用。

筛片结果每帧一行，至少包含 `file` 和 `Approved` 两列，`Approved` 用 1 表示保留、0 表示判废。
可选列：`Weight`、`FWHM`、`Eccentricity`、`reject_reason`。
这个格式与 `site ingest` 现有的读取规则一致。

## 6. 待确认

6.1 **目录需要手动创建。** 当前百度网盘授权下无法通过接口创建目录，
「待下载」和「已下载」下的型号子目录要在网盘客户端里建好，工具只做检查并提示缺失。

6.2 **多组筛片结果的合并。** PixInsight 每组输出一个结果文件，
现有回填是否能一次读取多个文件需要验证，不能则增加一个合并步骤。

## 7. 已确认的决定

7.1 **设备名对照表不做。** S50 已实测，以后不会再有，网盘侧型号与 FITS 头机身字段的差异不需要处理。

7.2 **「待下载」的位置定为 `/seestar/待下载/{型号}`。** 暂存相关命令的 `--target` 统一为 `/seestar`。

7.3 **网盘同步与代码无关。** 同步由人工用网盘客户端手动完成，工具不涉及。
回填只标记判废结果，不删除判废帧。

7.4 **整理布局暂时保持默认。** 可配置的整理规则不排期，设计保留在 4.3 和 5.2，供单独部署时参考。
