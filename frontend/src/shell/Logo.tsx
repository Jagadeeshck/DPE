import lightLogo from "../../../branding/logo-kjc-infotech-light.svg?url";
import darkLogo from "../../../branding/logo-kjc-infotech-dark.svg?url";
import { useTheme } from "../design";

/** KJC InfoTech logo. Light variant on the light theme, dark variant on the dark theme. */
export function Logo({ height = 32 }: { height?: number }) {
  const { theme } = useTheme();
  return (
    <img
      className="dpe-logo"
      src={theme === "dark" ? darkLogo : lightLogo}
      alt="KJC InfoTech"
      height={height}
      data-variant={theme}
    />
  );
}
