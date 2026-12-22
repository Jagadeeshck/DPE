import { useSession } from "../../auth/SessionProvider";
import { Card } from "../../design";
export default function UsersPage() {
  const { me } = useSession();
  return (
    <Card title="Users and roles">
      <p>Users and roles are managed by your identity provider. DPE reads your role from the sign-in token and has no user list endpoint.</p>
      <dl>
        <dt>Signed in as</dt>
        <dd>{me?.user_id}</dd>
        <dt>Role</dt>
        <dd>{me?.role}</dd>
        <dt>Permissions</dt>
        <dd>{me?.permissions.join(", ")}</dd>
      </dl>
    </Card>
  );
}
