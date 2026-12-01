import { Tag } from "antd";
import { useI18n } from "../i18n";

const MAP: Record<string, { color: string; key: string }> = {
  completed: { color: "green", key: "status.completed" },
  failed: { color: "red", key: "status.failed" },
  incomplete: { color: "orange", key: "status.incomplete" },
  waiting: { color: "gold", key: "status.waiting" },
  running: { color: "blue", key: "status.running" },
  queued: { color: "cyan", key: "status.queued" },
  stopping: { color: "orange", key: "status.stopping" },
  paused: { color: "gold", key: "status.paused" },
  resuming: { color: "blue", key: "status.resuming" },
  stopped: { color: "default", key: "status.stopped" },
  draft: { color: "gold", key: "status.draft" },
  saved: { color: "green", key: "status.saved" },
  discarded: { color: "default", key: "status.discarded" },
  reverted: { color: "purple", key: "status.reverted" },
  "待审核": { color: "gold", key: "status.pending" },
  "已确认": { color: "green", key: "status.confirmed" },
  "需修改": { color: "red", key: "status.needsFix" },
};

export function StatusTag({ status, text }: { status?: string; text?: string }) {
  const { t } = useI18n();
  const value = String(status ?? "");
  const entry = MAP[value];
  return (
    <Tag color={entry?.color ?? "default"} style={{ marginInlineEnd: 0 }}>
      {text ?? (entry ? t(entry.key) : value || "—")}
    </Tag>
  );
}
