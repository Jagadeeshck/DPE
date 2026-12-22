type Listener = (e: { matches: boolean }) => void;

let prefersDark = false;
const listeners = new Set<Listener>();

/** jsdom has no matchMedia. This stub answers (prefers-color-scheme: dark) from setPrefersDark. */
export function installMatchMedia(): void {
  window.matchMedia = ((query: string) => ({
    get matches() {
      return query.includes("prefers-color-scheme: dark") ? prefersDark : false;
    },
    media: query,
    addEventListener: (_: string, l: Listener) => listeners.add(l),
    removeEventListener: (_: string, l: Listener) => listeners.delete(l),
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
    onchange: null,
  })) as unknown as typeof window.matchMedia;
}

export function setPrefersDark(value: boolean): void {
  prefersDark = value;
  listeners.forEach((l) => l({ matches: value }));
}
