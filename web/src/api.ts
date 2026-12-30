export type Item = {
  id: number;
  name: string;
  paths: string[];
  kind: "image" | "document";
  width: number | null;
  height: number | null;
  pages: number | null;
  page: number | null;
  thumb: boolean;
  note: string | null;
  taken_at: string;
  date_source: "exif" | "filename" | "mtime";
  text: string;
  snippet?: [text: string, match: boolean][];
  in_period?: boolean;
};
export type Results = {
  period: { start: string; end: string } | null;
  kind: "image" | "document" | null;
  items: Item[];
};
export type Status = {
  folders: string[];
  counts: { pending: number; done: number; failed: number };
  progress: { running: boolean; done: number; total: number; error: string | null };
};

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

export const api = {
  search: (q: string, start: string, end: string, kind: string, signal: AbortSignal) => {
    const params = new URLSearchParams({ q });
    if (kind) params.set("kind", kind);
    if (start) params.set("start", start);
    if (end) params.set("end", end);
    return call<Results>(`/api/search?${params}`, { signal });
  },
  similar: (id: number, signal: AbortSignal) => call<Results>(`/api/assets/${id}/similar`, { signal }),
  status: () => call<Status>("/api/status"),
  reveal: (id: number) => call<void>(`/api/assets/${id}/reveal`, { method: "POST" }),
  forget: (id: number) => call<void>(`/api/assets/${id}`, { method: "DELETE" }),
  addFolder: (path: string) => call<void>("/api/folders", json("POST", { path })),
  removeFolder: (path: string) => call<void>("/api/folders", json("DELETE", { path })),
  index: () => call<void>("/api/index", { method: "POST" }),
};
