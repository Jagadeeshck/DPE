import { expect } from "@playwright/test";
import type { APIRequestContext } from "@playwright/test";

export const API = `http://127.0.0.1:${process.env.E2E_API_PORT ?? 8010}`;

export interface Seed {
  tenants: Record<string, string>;
}

export async function control<T = Record<string, unknown>>(request: APIRequestContext, path: string, body: object = {}) {
  const res = await request.post(`${API}/__e2e${path}`, { data: body });
  expect(res.ok(), `${path}: ${res.status()} ${await res.text()}`).toBeTruthy();
  return (await res.json()) as T;
}

export async function resetBackend(request: APIRequestContext): Promise<Record<string, string>> {
  const res = await control<{ tenants: Record<string, string> }>(request, "/reset");
  return res.tenants;
}

/** Calls the public API with a test token (`<tenant>-<role>`). */
export async function api(request: APIRequestContext, token: string, method: string, path: string, body?: object) {
  return request.fetch(`${API}${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}` },
    data: body,
  });
}

export async function apiOk<T = Record<string, any>>(
  request: APIRequestContext,
  token: string,
  method: string,
  path: string,
  body?: object,
) {
  const res = await api(request, token, method, path, body);
  expect(res.ok(), `${method} ${path}: ${res.status()} ${await res.text()}`).toBeTruthy();
  return (res.status() === 204 ? {} : await res.json()) as T;
}
