import { DEFAULT_REFRESH_SECONDS } from "../design/useLiveRefresh";
import { useSession } from "./SessionProvider";
/** Tenant `refresh_interval` in seconds, or the console default when the tenant has none. */
export function useRefreshInterval(): number {
  return useSession().me?.refresh_interval ?? DEFAULT_REFRESH_SECONDS;
}
