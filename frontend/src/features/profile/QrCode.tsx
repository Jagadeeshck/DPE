import qrcode from "qrcode-generator";
const QUIET_ZONE = 4;
/**
 * Draws `value` as a QR code in the browser. The value is never sent anywhere: it is rendered here as SVG shapes, so
 * no image service, data URL or network request is involved.
 */
export function QrCode({ value, label }: { value: string; label: string }) {
  const qr = qrcode(0, "M");
  qr.addData(value);
  qr.make();
  const count = qr.getModuleCount();
  const size = count + QUIET_ZONE * 2;
  const cells: string[] = [];
  for (let row = 0; row < count; row += 1) {
    for (let col = 0; col < count; col += 1) {
      if (qr.isDark(row, col)) cells.push(`M${col + QUIET_ZONE} ${row + QUIET_ZONE}h1v1h-1z`);
    }
  }
  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${size} ${size}`}
      width={192}
      height={192}
      shapeRendering="crispEdges"
      className="dpe-qr"
    >
      {/* Black on white in both themes: authenticator apps scan dark modules on a light background. */}
      <rect width={size} height={size} fill="white" />
      <path d={cells.join("")} fill="black" />
    </svg>
  );
}
