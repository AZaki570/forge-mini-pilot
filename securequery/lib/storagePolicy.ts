/**
 * Whether this build may keep anything the user loaded or typed in the browser (the dataset rows, the conversation,
 * the SQL history). A hosted build sets NEXT_PUBLIC_SECUREQUERY_BROWSER_STORAGE=off at build time: the data then lives
 * only in the open tab's memory and on the server while the API runs, so closing the tab leaves nothing on the computer.
 * Display preferences (theme, last page) are not data and are always kept.
 */
export const BROWSER_STORAGE_ALLOWED = process.env.NEXT_PUBLIC_SECUREQUERY_BROWSER_STORAGE !== "off";

const memory = new Map<string, string>();

/** A tab-scoped text store: sessionStorage where allowed, otherwise memory that is gone when the page reloads. */
export const tabStore = {
  get(key: string): string | null {
    if (!BROWSER_STORAGE_ALLOWED) return memory.get(key) ?? null;
    return window.sessionStorage.getItem(key);
  },
  set(key: string, value: string): void {
    if (!BROWSER_STORAGE_ALLOWED) memory.set(key, value);
    else window.sessionStorage.setItem(key, value);
  },
  remove(key: string): void {
    if (!BROWSER_STORAGE_ALLOWED) memory.delete(key);
    else window.sessionStorage.removeItem(key);
  },
};

/** The same for text that should outlive the tab (localStorage where allowed, otherwise memory). */
export const deviceStore = {
  get(key: string): string | null {
    if (!BROWSER_STORAGE_ALLOWED) return memory.get(key) ?? null;
    return window.localStorage.getItem(key);
  },
  set(key: string, value: string): void {
    if (!BROWSER_STORAGE_ALLOWED) memory.set(key, value);
    else window.localStorage.setItem(key, value);
  },
  remove(key: string): void {
    if (!BROWSER_STORAGE_ALLOWED) memory.delete(key);
    else window.localStorage.removeItem(key);
  },
};

/** With storage off, removes what an earlier build or session may have left on this origin. */
export function purgeBrowserData(): void {
  if (BROWSER_STORAGE_ALLOWED || typeof window === "undefined") return;
  try {
    for (const store of [window.sessionStorage, window.localStorage]) {
      const doomed: string[] = [];
      for (let i = 0; i < store.length; i++) {
        const key = store.key(i);
        // data only: the dataset session, the sandbox's SQL and Python text, history and drafts (not theme, tour or last page)
        if (key && (key === "securequery.session.v1" || key.startsWith("securequery.sandbox."))) doomed.push(key);
      }
      doomed.forEach((key) => store.removeItem(key));
    }
    if (typeof indexedDB !== "undefined") indexedDB.deleteDatabase("securequery");
  } catch {
    // storage unavailable: nothing to remove
  }
}
