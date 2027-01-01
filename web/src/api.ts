export type Kind = "image" | "document" | "video" | "audio" | "page";
export type Item = {
  id: number;
  name: string;
  paths: string[];
  kind: Kind;
  width: number | null;
  height: number | null;
  pages: number | null;
  page: number | null;
  seconds: number | null;
  time?: number | null; // the moment that was found
  thumb: boolean;
  note: string | null;
  taken_at: string;
  date_source: "exif" | "filename" | "mtime" | "visit";
  text: string;
  snippet?: [text: string, match: boolean][];
  in_period?: boolean;
};
export type Results = {
  period: { start: string; end: string } | null;
  kind: Kind | null;
  items: Item[];
};
export type Moments = { scenes: number[]; lines: { time: number; text: string; spoken: boolean }[] };
export type Copy = Item & { size: number };
export type Month = { year: number; month: number; start: string; end: string; count: number };
export type Filters = { start: string; end: string; kind: string; category: string };
export const CATEGORIES: Record<string, string> = {
  people: "آدم‌ها",
  nature: "طبیعت",
  food: "غذا",
  chat: "چت",
  receipt: "رسید",
};
export type Status = {
  folders: string[];
  counts: { pending: number; done: number; failed: number; pages: number };
  progress: { running: boolean; done: number; total: number; error: string | null };
  downloading: boolean;
  can_quit: boolean;
};

export type Browser = { path: string; name: string; on: boolean; pages: number; error: string | null };
export type Histories = { browsers: Browser[]; forgotten: string[] };

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `HTTP ${response.status}`);
  }
  return response.status === 204 || response.status === 202 ? (undefined as T) : response.json();
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "content-type": "application/json" },
  body: JSON.stringify(body),
});

const query = (values: Record<string, string>) =>
  new URLSearchParams(Object.entries(values).filter(([, value]) => value));

export const api = {
  search: (q: string, filters: Filters, offset: number, signal?: AbortSignal) =>
    call<Results>(`/api/search?${query({ q, ...filters, offset: String(offset) })}`, { signal }),
  timeline: (filters: Partial<Filters>) => call<Month[]>(`/api/timeline?${query(filters)}`),
  duplicates: () => call<Copy[][]>("/api/duplicates"),
  categories: (id: number) => call<string[]>(`/api/assets/${id}/categories`),
  correct: (id: number, category: string, member: boolean) =>
    call<void>(`/api/assets/${id}/categories/${category}?member=${member}`, { method: "PUT" }),
  similar: (id: number, signal: AbortSignal) => call<Results>(`/api/assets/${id}/similar`, { signal }),
  moments: (id: number) => call<Moments>(`/api/assets/${id}/moments`),
  status: () => call<Status>("/api/status"),
  reveal: (id: number) => call<void>(`/api/assets/${id}/reveal`, { method: "POST" }),
  forget: (id: number) => call<void>(`/api/assets/${id}`, { method: "DELETE" }),
  addFolder: (path: string) => call<void>("/api/folders", json("POST", { path })),
  removeFolder: (path: string) => call<void>("/api/folders", json("DELETE", { path })),
  histories: () => call<Histories>("/api/histories"),
  addHistory: (path: string) => call<void>("/api/histories", json("POST", { path })),
  removeHistory: (path: string) => call<void>("/api/histories", json("DELETE", { path })),
  forgetSite: (site: string) => call<void>("/api/sites/forgotten", json("POST", { site })),
  allowSite: (site: string) => call<void>("/api/sites/forgotten", json("DELETE", { site })),
  index: () => call<void>("/api/index", { method: "POST" }),
  quit: () => call<void>("/api/quit", { method: "POST" }),
};
