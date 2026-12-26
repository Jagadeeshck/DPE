import { ApiError } from "./client";
import type { DpeClient } from "./client";
import type {
  AuthRealm,
  LocalUser,
  LocalUserWithSecret,
  LoginResult,
  MappingRule,
  RoleMapping,
  TokenBody,
} from "./types";

type AuthMethods = Pick<
  DpeClient,
  | "authDiscover"
  | "authLogin"
  | "authRefresh"
  | "authLogout"
  | "mfaEnroll"
  | "mfaVerify"
  | "mfaStatus"
  | "mfaDisable"
  | "listRealms"
  | "createRealm"
  | "updateRealm"
  | "deleteRealm"
  | "testRealm"
  | "orderRealms"
  | "listRoleMappings"
  | "createRoleMapping"
  | "updateRoleMapping"
  | "deleteRoleMapping"
  | "previewRoleMappings"
  | "listLocalUsers"
  | "createLocalUser"
  | "updateLocalUser"
  | "deleteLocalUser"
  | "unlockLocalUser"
>;

const NOW = "2026-01-01T00:00:00Z";
/** Mock users: `alice` signs in with a password, `mfa-user` also needs a code, `new-user` must change the password. */
export const MOCK_LOGIN_USERS = ["alice", "mfa-user", "new-user"];
/** The mock accepts any password of at least 8 characters for the mock users. No real credential is involved. */
const MIN_PASSWORD = 8;
/** Code the mock accepts as the TOTP code. */
export const MOCK_TOTP_CODE = "123456";
const MOCK_OTPAUTH_SECRET = "MOCKSECRETMOCKSECRET";

function tokenBody(n: number): TokenBody {
  return { step: "complete", access_token: `mock-access-${n}`, token_type: "bearer", expires_in: 900, refresh_token: `mock-refresh-${n}` };
}

/** In-memory stand-in for the /v1/auth router, used by the mock client. `requireAdmin` throws like the API would. */
export function createMockAuth(requireAdmin: () => void): AuthMethods {
  let seq = 100; // new ids never collide with the seeded user-1, map-1 and realm-* ids
  const id = (p: string) => `${p}-${++seq}`;
  const realms: AuthRealm[] = [
    { id: "realm-internal", name: "dpe-native", type: "native", order: 0, enabled: true, config: {}, internal: true, created_at: NOW, updated_at: NOW },
    { id: "realm-local", name: "local", type: "native", order: 1, enabled: true, config: { break_glass_users: [] }, internal: false, created_at: NOW, updated_at: NOW },
    { id: "realm-sso", name: "corp-sso", type: "oidc", order: 2, enabled: true, config: { issuer: "https://idp.example.test", audience: "dpe", client_id: "dpe-web", client_secret: { backend: "aws_secrets_manager", name: "dpe/oidc-client", scope: "acme-demo" } }, internal: false, created_at: NOW, updated_at: NOW },
  ];
  const mappings: RoleMapping[] = [
    { id: "map-1", name: "platform-admins", enabled: true, roles: ["admin"], rules: { field: { name: "claims.groups", any_of: ["dpe-admins"] } }, created_at: NOW, updated_at: NOW },
  ];
  const users: LocalUser[] = [
    { id: "user-1", username: "alice", email: "alice@acme-demo.example", status: "active", role: "admin", mfa_enrolled: false, must_change_password: false, locked: false, last_login_at: null, created_at: NOW },
    { id: "user-2", username: "bob", email: "bob@acme-demo.example", status: "active", role: "viewer", mfa_enrolled: true, must_change_password: false, locked: true, last_login_at: NOW, created_at: NOW },
  ];
  const sorted = () => [...realms].sort((a, b) => a.order - b.order).map((r) => ({ ...r, config: { ...r.config } }));
  const find = <T extends { id: string }>(list: T[], key: string): T => {
    const row = list.find((r) => r.id === key);
    if (!row) throw new ApiError(404, "not_found");
    return row;
  };
  let enrolling = false;
  let mfaOn = false;
  const oneTime = () => `otp-${++seq}-mock-only`;
  const unauthorized = () => new ApiError(401, "unauthorized", "Invalid or missing credential");
  return {
    authDiscover: async ({ email, tenant }) => {
      const known = (email ?? "").endsWith("@acme-demo.example") || tenant === "acme-demo";
      // An unknown address or tenant gets the same answer as a known one without an external realm.
      return known
        ? { native_login: "enabled", realms: [{ name: "local", type: "native" }, { name: "corp-sso", type: "oidc" }] }
        : { native_login: "enabled", realms: [{ name: "local", type: "native" }] };
    },
    authLogin: async (input): Promise<LoginResult> => {
      if (!MOCK_LOGIN_USERS.includes(input.username) || input.password.length < MIN_PASSWORD) throw unauthorized();
      if (input.username === "new-user" && !input.new_password) return { step: "password_change_required" };
      if (input.username === "mfa-user") return { step: "mfa_required", mfa_token: "mock-mfa-token" };
      if (input.username === "alice" && !users[0].mfa_enrolled && input.tenant === "enrol-mfa") {
        return { step: "mfa_enrol", mfa_token: "mock-mfa-token" };
      }
      return tokenBody(++seq);
    },
    authRefresh: async (refreshToken) => {
      if (!refreshToken.startsWith("mock-refresh-")) throw unauthorized();
      return tokenBody(++seq);
    },
    authLogout: async () => undefined,
    mfaEnroll: async () => {
      enrolling = true;
      return { secret: MOCK_OTPAUTH_SECRET, otpauth_uri: `otpauth://totp/DPE:alice?secret=${MOCK_OTPAUTH_SECRET}&issuer=DPE`, step: "mfa_verify" as const };
    },
    mfaVerify: async (input) => {
      if (input.code !== MOCK_TOTP_CODE && !input.recovery_code) throw unauthorized();
      const recovery = enrolling ? ["mock-rc-1111", "mock-rc-2222"] : undefined;
      enrolling = false;
      if (recovery) mfaOn = true;
      if (!input.mfa_token) return { step: "enrolled", recovery_codes: recovery ?? [] };
      return recovery ? { ...tokenBody(++seq), recovery_codes: recovery } : tokenBody(++seq);
    },
    mfaStatus: async () => ({ enrolled: mfaOn, pending: enrolling, required_by_policy: false }),
    mfaDisable: async (input) => {
      if (!mfaOn || (input.code !== MOCK_TOTP_CODE && !input.recovery_code)) throw unauthorized();
      mfaOn = false;
    },
    listRealms: async () => {
      requireAdmin();
      return sorted();
    },
    createRealm: async (input) => {
      requireAdmin();
      if (realms.some((r) => r.name === input.name)) throw new ApiError(409, "conflict");
      const realm: AuthRealm = { id: id("realm"), name: input.name, type: input.type, order: realms.length, enabled: input.enabled ?? true, config: input.config, internal: false, created_at: NOW, updated_at: NOW };
      realms.push(realm);
      return { ...realm };
    },
    updateRealm: async (rid, input) => {
      requireAdmin();
      const realm = find(realms, rid);
      if (realm.internal) throw new ApiError(409, "conflict");
      Object.assign(realm, input);
      return { ...realm };
    },
    deleteRealm: async (rid) => {
      requireAdmin();
      if (find(realms, rid).internal) throw new ApiError(409, "conflict");
      realms.splice(realms.findIndex((r) => r.id === rid), 1);
    },
    testRealm: async (rid) => {
      requireAdmin();
      const realm = find(realms, rid);
      return realm.type === "oidc"
        ? { ok: true, checks: [{ name: "discovery", ok: true }, { name: "jwks", ok: true, keys: [{ kid: "k1" }] }] }
        : { ok: true, checks: [{ name: "configuration", ok: true }] };
    },
    orderRealms: async (ids) => {
      requireAdmin();
      ids.forEach((rid, i) => {
        find(realms, rid).order = i;
      });
      return sorted();
    },
    listRoleMappings: async () => {
      requireAdmin();
      return mappings.map((m) => ({ ...m }));
    },
    createRoleMapping: async (input) => {
      requireAdmin();
      const m: RoleMapping = { id: id("map"), name: input.name, enabled: input.enabled ?? true, roles: input.roles, rules: input.rules, created_at: NOW, updated_at: NOW };
      mappings.push(m);
      return { ...m };
    },
    updateRoleMapping: async (mid, input) => {
      requireAdmin();
      const m = find(mappings, mid);
      Object.assign(m, input);
      return { ...m };
    },
    deleteRoleMapping: async (mid) => {
      requireAdmin();
      find(mappings, mid);
      mappings.splice(mappings.findIndex((m) => m.id === mid), 1);
    },
    previewRoleMappings: async (input) => {
      requireAdmin();
      const facts: Record<string, unknown> = { realm: input.realm, username: input.username, email: input.email };
      const matched = mappings.filter((m) => m.enabled && evaluate(m.rules as MappingRule, facts, input.claims)).map((m) => m.name);
      const first = mappings.find((m) => matched.includes(m.name));
      return { role: first ? first.roles[0] : null, matched };
    },
    listLocalUsers: async () => {
      requireAdmin();
      return users.map((u) => ({ ...u }));
    },
    createLocalUser: async (input): Promise<LocalUserWithSecret> => {
      requireAdmin();
      if (users.some((u) => u.username === input.username)) throw new ApiError(409, "conflict");
      const u: LocalUser = { id: id("user"), username: input.username, email: input.email, status: "active", role: input.role ?? "viewer", mfa_enrolled: false, must_change_password: true, locked: false, last_login_at: null, created_at: NOW };
      users.push(u);
      return { ...u, one_time_password: oneTime() };
    },
    updateLocalUser: async (uid, input): Promise<LocalUserWithSecret> => {
      requireAdmin();
      const u = find(users, uid);
      if (input.status) u.status = input.status;
      if (input.role) u.role = input.role;
      if (input.reset_password) {
        u.must_change_password = true;
        return { ...u, one_time_password: oneTime() };
      }
      return { ...u };
    },
    deleteLocalUser: async (uid) => {
      requireAdmin();
      find(users, uid).status = "disabled";
    },
    unlockLocalUser: async (uid) => {
      requireAdmin();
      const u = find(users, uid);
      u.locked = false;
      return { ...u };
    },
  };
}

/** Minimal evaluator for the preview in the mock: `field` with equals, in, any_of, and all, any, except. */
function evaluate(rule: MappingRule, facts: Record<string, unknown>, claims: Record<string, unknown>): boolean {
  if ("all" in rule) {
    const positive = rule.all.filter((r) => !("except" in r));
    return positive.length > 0 && rule.all.every((r) => evaluate(r, facts, claims));
  }
  if ("any" in rule) return rule.any.some((r) => evaluate(r, facts, claims));
  if ("except" in rule) return !evaluate(rule.except, facts, claims);
  if ("field" in rule) {
    const spec = rule.field;
    const value = spec.name.startsWith("claims.") ? claims[spec.name.slice(7)] : facts[spec.name];
    const list = Array.isArray(value) ? value : [value];
    if (spec.equals !== undefined) return value === spec.equals;
    if (spec.in) return typeof value === "string" && spec.in.includes(value);
    if (spec.any_of) return list.some((v) => typeof v === "string" && spec.any_of?.includes(v));
    return false;
  }
  return false;
}
