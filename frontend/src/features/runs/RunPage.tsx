import { Link, useParams } from "react-router-dom";
import { Card } from "../../design";
import { RunPanel } from "./RunPanel";
import { useRun } from "./useRun";
export default function RunPage() {
  const { id } = useParams();
  const view = useRun(id);
  return (
    <>
      <h1>Run status</h1>
      <Card title={id ?? "Run"}>
        <RunPanel view={view} />
      </Card>
      <p>
        <Link to="/">Back to command center</Link>
      </p>
    </>
  );
}
