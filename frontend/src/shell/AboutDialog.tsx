import { version } from "../../package.json";
import { Dialog, OWNER, PRODUCT, notice } from "../design";

export const APP_VERSION: string = version;

export function AboutDialog({ onClose }: { onClose: () => void }) {
  return (
    <Dialog title="About DPE" onClose={onClose}>
      <p>
        <strong>{PRODUCT}</strong>
      </p>
      <p>Version {APP_VERSION}</p>
      <p>Owned by {OWNER}.</p>
      <p>{notice()}</p>
    </Dialog>
  );
}
