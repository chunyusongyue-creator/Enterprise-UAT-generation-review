import { useState } from "react";
import { Button, Space, Typography } from "antd";
import { CopyOutlined } from "@ant-design/icons";
import { useI18n } from "../i18n";

const { Text } = Typography;

export function JsonBlock({
  value,
  maxHeight = 360,
  title,
}: {
  value: unknown;
  maxHeight?: number;
  title?: string;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text ?? "");
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard may be unavailable */
    }
  };
  return (
    <div>
      <Space style={{ marginBottom: 4 }} size={8}>
        {title ? <Text type="secondary" style={{ fontSize: 12 }}>{title}</Text> : null}
        <Button size="small" type="link" icon={<CopyOutlined />} onClick={copy}>
          {copied ? t("common.success") : t("common.copy")}
        </Button>
      </Space>
      <pre
        style={{
          margin: 0,
          padding: 12,
          background: "#0f1c2e",
          color: "#d8e4f2",
          borderRadius: 6,
          fontSize: 12,
          lineHeight: 1.55,
          maxHeight,
          overflow: "auto",
          whiteSpace: "pre-wrap",
          wordBreak: "break-word",
        }}
      >
        {text || "—"}
      </pre>
    </div>
  );
}
