import type { ThemeConfig } from "antd";

export const theme: ThemeConfig = {
  token: {
    colorPrimary: "#1c4e8f",
    colorInfo: "#1c4e8f",
    colorSuccess: "#1f8a52",
    colorWarning: "#c47d13",
    colorError: "#bb3b32",
    colorBgLayout: "#f2f5f9",
    borderRadius: 6,
    fontSize: 13,
    fontFamily: "'Segoe UI', 'Microsoft YaHei', 'PingFang SC', 'Noto Sans SC', sans-serif",
  },
  components: {
    Layout: {
      siderBg: "#0d2340",
      headerBg: "#ffffff",
      headerHeight: 56,
      bodyBg: "#f2f5f9",
    },
    Menu: {
      darkItemBg: "#0d2340",
      darkSubMenuItemBg: "#0a1c33",
      darkItemSelectedBg: "#1c4e8f",
      darkItemHoverBg: "#173a66",
      darkItemColor: "#c9d6e8",
      darkItemSelectedColor: "#ffffff",
    },
    Table: {
      headerBg: "#eef3f9",
      headerColor: "#19324f",
      rowHoverBg: "#f5f9ff",
      cellPaddingBlockSM: 6,
    },
    Card: {
      headerFontSize: 14,
      paddingLG: 16,
    },
  },
};
