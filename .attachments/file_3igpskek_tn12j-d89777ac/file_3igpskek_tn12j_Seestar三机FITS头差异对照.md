# Seestar 三机 FITS 头差异对照（实测）

> 核实日期：2026-12-29
> 数据来源：从用户实际素材库逐帧读取 FITS 主头，非文档推测。
> 用途：供素材整理 / 分流 / 台账代码按机身正确识别与分组。

## 1. 三份样本

三份样本刻意选取**同滤镜 IRCUT、同 EQMODE=1、同 WIDECAM=0、同 BAYERPAT=GRBG**，保证差异只来自相机本身。

| 机身 | 工作区副本（`相机样本/`） | 原文件 | 大小 |
|---|---|---|---|
| 老 S50 | `S50_g80_1080x1920_M31_30s_IRCUT.fit` | `E:/深空摄影/素材/targets/M31/seestar-s50/2026-10-05/IRCUT_30s_g80_b1/Light_M 31_30.0s_IRCUT_20261006-030417.fit` | 4.0 MB |
| S50 Pro | `S50Pro_g200_2160x3840_M31_20s_IRCUT.fit` | `E:/深空摄影/素材/targets/M31/seestar-s50/2026-11-01/IRCUT_20s_g200_b1/Light_M 31_20.0s_IRCUT_20261101-193817.fit` | 15.8 MB |
| S30 Pro | `S30Pro_g200_2160x3840_NGC1499_10s_IRCUT.fit` | `E:/深空摄影/素材/targets/NGC1499/seestar-s50/2026-11-13/IRCUT_10s_g200_b1/Light_NGC 1499_10.0s_IRCUT_20261114-010044.fit` | 15.8 MB |

## 2. 判别字段对照（核心）

| 字段 | 老 S50 | S50 Pro | S30 Pro | 判别价值 |
|---|---|---|---|---|
| **`CREATOR`** | `'ZWO Seestar S50'` | `'ZWO Seestar S50 Pro'` | `'ZWO Seestar S30 Pro'` | ★ **首选主判据**，语义最明确 |
| **`FOCALLEN`** | `250.` | `260.` | `160.` | ★ **数值兜底**，三机互不相同 |
| **`TELESCOP`** | `'S50_6f05cb36'` | `'S50 Pro_698546af'` | `'S30 Pro_2b592aed'` | ★ 含机身序列号，可细分到单台 |
| `NAXIS1×NAXIS2` | `1080×1920` | `2160×3840` | `2160×3840` | ⚠️ 只分代际：**S50 Pro 与 S30 Pro 完全相同** |
| `GAIN` | `80` | `200` | `200` | ⚠️ **S50 Pro 与 S30 Pro 相同**，仅能区分老机/新机 |
| `INSTRUME` | `'Seestar S50'` | **无** | **无** | ⚠️ 非必填字段，不可作主判据 |
| `PROGRAM` | `'9.31'` | **空** | **空** | ⚠️ 非必填字段，不可作主判据 |
| `BIAS` | `468` | `2065` | `1103` | ⚠️ 随固件/温度/增益变化，不稳定，勿用 |
| `FOCUSPOS` | `1512` | `868` | `1137` | ❌ 随对焦变化，勿用 |
| `CCD-TEMP` | `14.5625` | `8.8125` | `12.625` | ❌ 环境温度，勿用 |
| `SITELONG` / `SITELAT` | `117.589` / `40.4008` | `117.588` / `40.4009` | `117.584` / `40.3969` | ❌ GPS 抖动，勿用 |

## 3. 三机完全相同的字段（不可用于区分）

| 字段 | 值 |
|---|---|
| `SIMPLE` / `BITPIX` / `BZERO` / `BSCALE` | `T` / `16` / `32768` / `1` |
| `PRODUCER` | `'ZWO     '` |
| `APERTURE` | `5.` |
| `EQMODE` / `WIDECAM` | `1` / `0`（广角时 `WIDECAM=1`） |
| `XBINNING` / `YBINNING` / `CCDXBIN` / `CCDYBIN` | 全为 `1` |
| `XPIXSZ` / `YPIXSZ` | `2.90000009536743` |
| `BAYERPAT` | `'GRBG    '` |
| `IMAGETYP` | `'Light   '` |
| `XORGSUBF` / `YORGSUBF` | `0` / `0` |

> 结论：**S50 Pro 与 S30 Pro 在分辨率、Gain、Bayer、像元、INSTRUME、PROGRAM 上全部一致**，只有 `CREATOR` / `FOCALLEN` / `TELESCOP` 能区分它们。

## 4. 判别逻辑（建议实现口径）

```python
def detect_camera(header):
    creator = header.get("CREATOR", "").strip()
    focal   = header.get("FOCALLEN", "")
    scope   = header.get("TELESCOP", "").strip()

    # 1) 首选 CREATOR 精确匹配
    table = {
        "ZWO Seestar S50":      ("S50",     2.39),
        "ZWO Seestar S50 Pro":  ("S50Pro",  2.30),
        "ZWO Seestar S30 Pro":  ("S30Pro",  3.73),
        "ZWO Seestar S30":      ("S30",     3.99),
    }
    if creator in table:
        return table[creator]

    # 2) CREATOR 缺失/异常时用 FOCALLEN 兜底
    focal_table = {
        "250.": ("S50",     2.39),
        "260.": ("S50Pro",  2.30),
        "160.": ("S30Pro",  3.73),
        "150.": ("S30",     3.99),
    }
    if str(focal).strip() in focal_table:
        return focal_table[str(focal).strip()]

    # 3) 仍无法判定 -> 跳过并告警，绝不静默猜值
    raise UnknownCameraError(creator=creator, focal=focal, telescope=scope)
```

**关键原则：不确定 = 跳过告警，不是默认放行。** 台账与 SFS 场景下，猜错机身的代价比漏处理大得多。

## 5. 老 S30 说明（文档值，无实测样本）

`Seestar设备识别指南.md` 记录的老 S30 参数为：`FOCALLEN=150`、`1080×1920`、SFS scale `3.99″/px`。用户当前素材库中**没有老 S30**（`SeestarS30Pro_2aed` 相关目录里实际都是 S30 Pro，且部分为空目录），故该行仅作未来兼容保留，不参与现有素材判定。

## 6. 实际踩坑提醒

1. **目录名不可信**：S30 Pro 的帧存放在名为 `seestar-s50` 的目录里，例如 `素材/targets/NGC1499/seestar-s50/2026-11-13/IRCUT_10s_g200_b1/`。代码必须**逐帧读 FITS 头**，不能靠目录名或文件名判机型。
2. **空目录**：`原始/output/` 下有多个 `SeestarS30Pro_2aed` 空目录（如 `M 33/2026-11-13/`、`M 45/2026-11-14/`），但实际 S30 Pro 数据在 `素材/targets/` 里。扫描时跳过 0 帧目录，并以头信息为准。
3. **SFS 严禁混批**：三台 scale 为 2.39 / 2.30 / 3.73″/px（老 S30 3.99），不同机身混进同一批 SFS 会直接错掉 FWHM 基准，整批结果作废。
4. **批次键需含机身**：正确批次键 = `目标 + 天文夜 + 机身 + 滤镜`（曝光不进键）。同为 `2160×3840` 的 S50 Pro 与 S30 Pro 尤其容易因只看分辨率而混批。
5. **用户素材中实测到的 S30 Pro 分组**：IC1848(285 帧)、M45(300 帧)、NGC1499(974 帧)、NGC2244(427 帧)。

## 7. M31 目录的实际分流示例

`素材/targets/M31/seestar-s50/` 下两台相机混放：

| 机身 | 目录 | 帧数 |
|---|---|---|
| 老 S50 (g80) | `2026-09-03/IRCUT_20s_g80_b1`（三个指向，需另拆）、`2026-10-05/IRCUT_30s_g80_b1` | 279 + 79 |
| S50 Pro (g200) | `2026-10-18/IRCUT_60s_g200_b1`(5)、`2026-10-21/IRCUT_20s_g200_b1`(45)、`2026-11-01/IRCUT_20s_g200_b1`(268)、`2026-11-02/IRCUT_10s_g200_b1`(519)、`2026-11-03/IRCUT_30s_g200_b1`(51) | 888 |

同名 `seestar-s50` 目录下两台机混放，正是必须按头分流的原因。
