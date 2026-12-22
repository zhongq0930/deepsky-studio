"""成品服务（第四期）：登记、验收/判退与列表。

状态回写：
- accept → 目标 review_state='已验收'
- reject + trigger_reshoot → 目标 plan_state='需补拍'（缺口分钟记入 acceptance）
"""
from __future__ import annotations


class ArtifactService:
    def __init__(self, artifact_repo, target_repo):
        self._artifacts = artifact_repo
        self._targets = target_repo

    def register(self, target_id: int, kind: str, file_path: str | None = None,
                 parent_artifact_id: int | None = None, notes: str | None = None) -> int:
        if self._targets.get(target_id) is None:
            raise ValueError(f"目标 {target_id} 不存在")
        return self._artifacts.register(
            target_id=target_id, kind=kind, file_path=file_path,
            parent_artifact_id=parent_artifact_id, notes=notes,
        )

    def list(self, target_id: int | None = None) -> list[dict]:
        return self._artifacts.list(target_id)

    def accept(self, artifact_id: int, notes: str | None = None) -> dict:
        artifact = self._require(artifact_id)
        acceptance_id = self._artifacts.record_acceptance(
            artifact_id=artifact_id, target_id=artifact["target_id"],
            decision="ACCEPTED", notes=notes,
        )
        self._targets.set_review_state(artifact["target_id"], "已验收")
        return {"artifact_id": artifact_id, "acceptance_id": acceptance_id,
                "decision": "ACCEPTED", "target_id": artifact["target_id"]}

    def reject(self, artifact_id: int, reason: str, trigger_reshoot: bool = True,
               deficit_min: float = 0.0, notes: str | None = None) -> dict:
        artifact = self._require(artifact_id)
        acceptance_id = self._artifacts.record_acceptance(
            artifact_id=artifact_id, target_id=artifact["target_id"],
            decision="REJECTED", reject_reason=reason,
            trigger_reshoot=trigger_reshoot, deficit_min=deficit_min, notes=notes,
        )
        if trigger_reshoot:
            self._targets.set_plan_state(artifact["target_id"], "需补拍")
        return {"artifact_id": artifact_id, "acceptance_id": acceptance_id,
                "decision": "REJECTED", "target_id": artifact["target_id"],
                "trigger_reshoot": trigger_reshoot}

    def _require(self, artifact_id: int) -> dict:
        artifact = self._artifacts.get(artifact_id)
        if artifact is None:
            raise ValueError(f"成品 {artifact_id} 不存在")
        return artifact
