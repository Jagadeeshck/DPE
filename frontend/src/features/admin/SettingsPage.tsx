import { useSession } from "../../auth/SessionProvider";
import { Card } from "../../design";
export default function SettingsPage() {
  const { me } = useSession();
  return (
    <>
      <Card title="Observability mode">
        <p>{`Mode: ${me?.observability_mode ?? "not reported by the API"}`}</p>
        <p>Shared uses the common DataObs deployment with your tenant filter. Dedicated uses a deployment for your tenant only.</p>
      </Card>
      <Card title="Notification channels">
        <p>Notification channels are not configurable through API v1. Alert routing is set up with your DataObs on-call schedule.</p>
      </Card>
    </>
  );
}
