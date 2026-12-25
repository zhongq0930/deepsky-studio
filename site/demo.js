/* 示例数据（?demo=1）：只用于预览页面样式，不是真实业务数据。
 * 真实数据由 `deepsky site export` 生成到 data.js。
 */
window.DEEPSKY_DATA = {
  "schema": "deepsky-site/1",
  "version": "0.6.0-demo",
  "generated_at": "2026-12-25T22:10:00+08:00",
  "privacy": {
    "include_paths": false,
    "note": "示例数据；默认只输出相对路径与聚合"
  },
  "overview": {
    "targets": 3,
    "sessions": 5,
    "frames": 420,
    "accepted": 318,
    "rejected": 62,
    "unscreened": 40,
    "effective_hours": 8.6,
    "ideal_hours": 14.0,
    "gap_hours": 5.4,
    "devices": 1,
    "nights": 3,
    "last_capture": "2026-12-21",
    "screening_pending": 40
  },
  "targets": [
    {
      "id": 1,
      "designation": "M42",
      "common_name": "猎户座大星云",
      "catalog_id": "messier",
      "object_type": "GCl+EN",
      "shoot_state": "已拍",
      "plan_state": "已列入",
      "review_state": "已验收",
      "ideal_hours": 4.0,
      "accumulated_hours": 3.2,
      "gap_hours": 0.8,
      "channels": [
        {"channel": "HA", "ideal_hours": 2.0, "accumulated_hours": 1.8,
         "gap_hours": 0.2, "gap_minutes": 12.0, "last_shot_date": "2026-12-21",
         "ideal_source": "RULE_TABLE", "note": null},
        {"channel": "OIII", "ideal_hours": 2.0, "accumulated_hours": 1.4,
         "gap_hours": 0.6, "gap_minutes": 36.0, "last_shot_date": "2026-12-20",
         "ideal_source": "RULE_TABLE", "note": null}
      ]
    },
    {
      "id": 2,
      "designation": "IC 434",
      "common_name": "马头星云",
      "catalog_id": "custom",
      "object_type": "EN",
      "shoot_state": "已拍",
      "plan_state": "需补拍",
      "review_state": "无",
      "ideal_hours": 6.0,
      "accumulated_hours": 3.1,
      "gap_hours": 2.9,
      "channels": [
        {"channel": "HA", "ideal_hours": 6.0, "accumulated_hours": 3.1,
         "gap_hours": 2.9, "gap_minutes": 174.0, "last_shot_date": "2026-12-19",
         "ideal_source": "AI", "note": null}
      ]
    },
    {
      "id": 3,
      "designation": "NGC 7000",
      "common_name": "北美洲星云",
      "catalog_id": "custom",
      "object_type": "EN",
      "shoot_state": "未拍",
      "plan_state": "已列入",
      "review_state": "无",
      "ideal_hours": 4.0,
      "accumulated_hours": 2.3,
      "gap_hours": 1.7,
      "channels": [
        {"channel": "HA", "ideal_hours": 4.0, "accumulated_hours": 2.3,
         "gap_hours": 1.7, "gap_minutes": 102.0, "last_shot_date": "2026-12-20",
         "ideal_source": "RULE_TABLE", "note": null}
      ]
    }
  ],
  "sessions": [
    {"id": 11, "target": "M42", "common_name": "猎户座大星云", "device": "seestar-s50",
     "night": "2026-12-21", "filter": "HA", "exposure_s": 600.0, "gain": 100.0,
     "binning": 1, "frames": 120, "accepted": 96, "rejected": 24, "unscreened": 0,
     "effective_hours": 16.0, "screened": true, "plan_slot_id": 101,
     "source": "targets/M42/seestar-s50/2026-12-21/HA_600s_g100_b1"},
    {"id": 12, "target": "M42", "common_name": "猎户座大星云", "device": "seestar-s50",
     "night": "2026-12-20", "filter": "OIII", "exposure_s": 600.0, "gain": 100.0,
     "binning": 1, "frames": 90, "accepted": 78, "rejected": 12, "unscreened": 0,
     "effective_hours": 13.0, "screened": true, "plan_slot_id": 102,
     "source": "targets/M42/seestar-s50/2026-12-20/OIII_600s_g100_b1"},
    {"id": 13, "target": "IC 434", "common_name": "马头星云", "device": "seestar-s50",
     "night": "2026-12-19", "filter": "HA", "exposure_s": 600.0, "gain": 100.0,
     "binning": 1, "frames": 110, "accepted": 84, "rejected": 26, "unscreened": 0,
     "effective_hours": 14.0, "screened": true, "plan_slot_id": null,
     "source": "targets/IC 434/seestar-s50/2026-12-19/HA_600s_g100_b1"},
    {"id": 14, "target": "NGC 7000", "common_name": "北美洲星云", "device": "seestar-s50",
     "night": "2026-12-20", "filter": "HA", "exposure_s": 600.0, "gain": 100.0,
     "binning": 1, "frames": 100, "accepted": 100, "rejected": 0, "unscreened": 40,
     "effective_hours": 16.7, "screened": false, "plan_slot_id": 103,
     "source": "targets/NGC 7000/seestar-s50/2026-12-20/HA_600s_g100_b1"},
    {"id": 15, "target": "NGC 7000", "common_name": "北美洲星云", "device": "seestar-s50",
     "night": "2026-12-18", "filter": "HA", "exposure_s": 600.0, "gain": 100.0,
     "binning": 1, "frames": 60, "accepted": 60, "rejected": 0, "unscreened": 0,
     "effective_hours": 10.0, "screened": true, "plan_slot_id": null,
     "source": "targets/NGC 7000/seestar-s50/2026-12-18/HA_600s_g100_b1"}
  ],
  "plans": [
    {"device": "seestar-s50", "night": "2026-12-23", "target": "M42",
     "common_name": "猎户座大星云", "filter": "HA", "status": "PLANNED",
     "planned_minutes": 60.0, "start_utc": "2026-12-23T13:20:00+00:00",
     "end_utc": "2026-12-23T14:20:00+00:00", "max_alt_deg": 62.4,
     "moon_sep_deg": 48.1, "target_id": 1},
    {"device": "seestar-s50", "night": "2026-12-23", "target": "NGC 7000",
     "common_name": "北美洲星云", "filter": "HA", "status": "PARTIAL",
     "planned_minutes": 45.0, "start_utc": "2026-12-23T14:40:00+00:00",
     "end_utc": "2026-12-23T15:25:00+00:00", "max_alt_deg": 71.8,
     "moon_sep_deg": 63.5, "target_id": 3}
  ],
  "artifacts": [
    {"target": "M42", "kind": "FINAL", "file": "finals/M42_final.jpg",
     "file_format": "JPG", "current": true, "created_at": "2026-12-22T10:00:00+08:00",
     "notes": "HOO 合成", "decision": "ACCEPTED",
     "reject_reason": null, "reviewed_at": "2026-12-22T21:00:00+08:00", "target_id": 1},
    {"target": "IC 434", "kind": "FINAL", "file": "finals/IC434_draft.png",
     "file_format": "PNG", "current": true, "created_at": "2026-12-20T09:30:00+08:00",
     "notes": "草稿，等补拍", "decision": "REJECTED",
     "reject_reason": "星点拖尾", "reviewed_at": "2026-12-20T22:10:00+08:00", "target_id": 2}
  ],
  "screening": {
    "pending_frames": 40,
    "pending_sessions": [
      {"id": 14, "target": "NGC 7000", "night": "2026-12-20",
       "device": "seestar-s50", "filter": "HA", "frames": 100, "unscreened": 40}
    ],
    "reviewed_sessions": 4,
    "csv_contract": {
      "file_column": ["file", "filename", "path", "文件", "文件名"],
      "status_column": ["Approved", "approved", "status", "判定", "是否保留"],
      "reason_column": ["reject_reason", "reason", "原因", "备注"],
      "accepted_tokens": ["1", "TRUE", "YES", "OK", "PASS", "通过", "保留", "合格"],
      "rejected_tokens": ["0", "FALSE", "NO", "FAIL", "BAD", "判废", "不合格"]
    }
  }
};
