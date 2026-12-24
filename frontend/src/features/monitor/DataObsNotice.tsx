import { StatusBanner } from "../../design";

const TITLES = { quality: "Data quality", lineage: "Lineage", pipelines: "Pipelines" } as const;

/** Shown in place of a DataObs-only view when the observability backend does not offer it. */
export function DataObsNotice({ view }: { view: keyof typeof TITLES }) {
  return (
    <>
      <h2>{TITLES[view]}</h2>
      <StatusBanner tone="info">
        {TITLES[view]} arrives with DataObs. The current observability backend does not provide this view yet.
      </StatusBanner>
    </>
  );
}
