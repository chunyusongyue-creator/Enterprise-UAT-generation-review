import { Alert, Typography } from "antd";
import { useI18n } from "../i18n";
import { SectionCard } from "../components/SectionCard";
import { QualityScoringUploads } from "../components/QualityScoringUploads";

const { Text } = Typography;

export function Comparison() {
  const { t } = useI18n();
  return (
    <div>
      <p className="uat-page-desc">{t("comparison.desc")}</p>
      <Alert type="success" showIcon message={t("comparison.purePython")}
             description={t("comparison.scoringModelNote")} style={{ marginBottom: 12 }} />
      <Alert type="warning" showIcon message={t("comparison.fairnessNote")}
             style={{ marginBottom: 16 }} />
      <SectionCard title={t("comparison.pleaseUpload")}>
        <QualityScoringUploads />
      </SectionCard>
      <Text type="secondary" style={{ fontSize: 12 }}>
        {t("comparison.uploadRange")}
      </Text>
    </div>
  );
}
