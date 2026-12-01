import type { ReactNode } from "react";
import { Card, Typography } from "antd";

const { Text } = Typography;

export function SectionCard({
  title,
  subtitle,
  extra,
  children,
  bodyStyle,
  size = "default",
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  extra?: ReactNode;
  children: ReactNode;
  bodyStyle?: React.CSSProperties;
  size?: "default" | "small";
}) {
  return (
    <Card
      size={size}
      title={title ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
          <span style={{ fontWeight: 600 }}>{title}</span>
          {subtitle ? <Text type="secondary" style={{ fontWeight: 400, fontSize: 12 }}>{subtitle}</Text> : null}
        </div>
      ) : undefined}
      extra={extra}
      styles={{ body: bodyStyle ?? { padding: 16 }, header: { paddingBlock: 10 } }}
      style={{ marginBottom: 16, borderRadius: 8 }}
    >
      {children}
    </Card>
  );
}
