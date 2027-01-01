import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, CATEGORIES, type Item, type Month, type Results, type Status } from "./api";
import { formatDate, formatTime, MONTHS, number, plainNumber, type Range, ranges } from "./dates";
import { Detail, siteOf } from "./Detail";
import { Duplicates } from "./Duplicates";
import { Folders } from "./Folders";
import { Timeline } from "./Timeline";

const TYPING_PAUSE = 350;
const PAGE_SIZE = 60; // of the server
const KIND_NAMES = { "": "فایل‌ها", image: "تصویرها", document: "سندها", video: "ویدئوها", audio: "صداها", page: "صفحه‌های وب" };
const KINDS = [
  ["", "همه چیز"],
  ["image", "تصویرها"],
  ["document", "سندها"],
  ["video", "ویدئوها"],
  ["audio", "صداها"],
  ["page", "صفحه‌های وب"],
];

export function App() {
  const [text, setText] = useState("");
  const periods = useMemo(() => ranges(), []);
  const [period, setPeriod] = useState<Range>(periods[0]);
  const [category, setCategory] = useState("");
  const [months, setMonths] = useState<Month[]>([]);
  const [more, setMore] = useState(false);
  const [showDuplicates, setShowDuplicates] = useState(false);
  const [kind, setKind] = useState("");
  const [like, setLike] = useState<Item | null>(null);
  const [results, setResults] = useState<Results | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<Item | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [showFolders, setShowFolders] = useState(false);
  const [stopped, setStopped] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const done = status?.counts.done ?? 0;
  const pages = status?.counts.pages ?? 0;

  const refresh = useCallback(() => api.status().then(setStatus, (e: Error) => setError(e.message)), []);
  const running = status?.progress.running ?? true;
  useEffect(() => {
    if (stopped) return;
    refresh();
    const timer = setInterval(refresh, running ? 1500 : 15000);
    return () => clearInterval(timer);
  }, [refresh, running, stopped]);

  const filters = useMemo(
    () => ({ start: period.start, end: period.end, kind, category }),
    [period, kind, category],
  );
  const browsing = !text.trim() && !like;
  useEffect(() => {
    if (browsing) api.timeline({ kind, category }).then(setMonths, (e: Error) => setError(e.message));
  }, [browsing, kind, category, done, pages]);

  // New files appear by themselves in the recent list, but never reshuffle the results of a search.
  const recentVersion = browsing ? done + pages : 0;
  useEffect(() => {
    const abort = new AbortController();
    setBusy(true);
    const timer = setTimeout(
      () =>
        (like ? api.similar(like.id, abort.signal) : api.search(text, filters, 0, abort.signal)).then(
          (found) => {
            setResults(found);
            setMore(!like && found.items.length === PAGE_SIZE);
            setError("");
            setBusy(false);
          },
          (e: Error) => {
            if (abort.signal.aborted) return;
            setError(e.message);
            setBusy(false);
          },
        ),
      text ? TYPING_PAUSE : 0,
    );
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [text, filters, like, recentVersion]);

  const loadMore = async () => {
    setMore(false);
    try {
      const next = await api.search(text, filters, items.length);
      setResults((r) => r && { ...r, items: [...r.items, ...next.items.filter((n) => !r.items.some((i) => i.id === n.id))] });
      setMore(next.items.length === PAGE_SIZE);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const forget = async (item: Item, site?: string) => {
    await (site ? api.forgetSite(site) : api.forget(item.id));
    setOpen(null);
    const gone = (i: Item) => i.id === item.id || (site && i.kind === "page" && `.${siteOf(i.paths[0])}`.endsWith(`.${site}`));
    setResults((r) => r && { ...r, items: r.items.filter((i) => !gone(i)) });
    refresh();
  };

  const items = results?.items ?? [];
  const firstRun = status !== null && status.folders.length === 0 && pages === 0;

  if (stopped)
    return (
      <main>
        <p className="notice">برنامه خاموش شد. می‌توانی این صفحه را ببندی.</p>
      </main>
    );
  return (
    <>
      <header>
        <div className="ask">
          <label htmlFor="q">دنبال چه می‌گردی؟</label>
          <textarea
            id="q"
            ref={input}
            rows={1}
            autoFocus
            dir="auto"
            value={text}
            maxLength={500}
            placeholder="همونی که پارسال دربارهٔ نورون‌ها ذخیره کردم"
            onChange={(e) => {
              setLike(null);
              setText(e.target.value.replace(/\n/g, " "));
            }}
          />
          <div className="understood" aria-live="polite">
            {like ? (
              <>
                <span>
                  شبیه <bdi>{like.name}</bdi>
                </span>
                <button onClick={() => setLike(null)}>بازگشت به جست‌وجو</button>
              </>
            ) : (
              results &&
              (results.period || results.kind) && (
                <span>
                  {KIND_NAMES[results.kind ?? ""]}
                  {results.period && `ی ${formatPeriod(results.period)}`} بالاتر می‌آیند
                </span>
              )
            )}
          </div>
        </div>
        <div className="tools">
          <select
            aria-label="بازهٔ زمانی"
            value={period.label}
            disabled={!!like}
            onChange={(e) => setPeriod(periods.find((p) => p.label === e.target.value)!)}
          >
            {(periods.includes(period) ? periods : [...periods, period]).map((p) => (
              <option key={p.label}>{p.label}</option>
            ))}
          </select>
          <select aria-label="نوع فایل" value={kind} disabled={!!like} onChange={(e) => setKind(e.target.value)}>
            {KINDS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <select aria-label="دسته" value={category} disabled={!!like} onChange={(e) => setCategory(e.target.value)}>
            <option value="">همهٔ دسته‌ها</option>
            {Object.entries(CATEGORIES).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <button onClick={() => setShowDuplicates(true)}>تکراری‌ها</button>
          <button onClick={() => setShowFolders(true)}>منبع‌ها</button>
          {status && <Indexing status={status} />}
        </div>
      </header>

      <main aria-busy={busy}>
        {browsing && months.length > 0 && (
          <Timeline
            months={months}
            selected={period.start}
            onSelect={(m) =>
              setPeriod(m ? { label: `${MONTHS[m.month - 1]} ${plainNumber(m.year)}`, start: m.start, end: m.end } : periods[0])
            }
          />
        )}
        {error && <p className="notice error">جست‌وجو انجام نشد: {error}</p>}
        {firstRun ? (
          <div className="notice">
            <p>هنوز پوشه‌ای اضافه نشده است. پوشهٔ تصاویر، سندها، ویدئوها یا صداهایت را اضافه کن تا قابل جست‌وجو شوند.</p>
            <button className="primary" onClick={() => setShowFolders(true)}>
              افزودن پوشه
            </button>
          </div>
        ) : (
          !busy && !error && items.length === 0 && (
            <p className="notice">
              {done === 0 && pages > 0 && browsing && !kind
                ? "هنوز فایلی نیست. صفحه‌های وب با جست‌وجو پیدا می‌شوند، یا با انتخاب «صفحه‌های وب» از بالا."
                : done === 0
                ? "فایل‌ها در حال خوانده شدن‌اند. هر کدام که آماده شود همین‌جا پیدا می‌شود."
                : "با این بازهٔ زمانی، نوع فایل و دسته چیزی نیست. یکی از آن‌ها را بازتر کن."}
            </p>
          )
        )}
        <ul className={busy ? "wall stale" : "wall"}>
          {items.map((item) => (
            <Tile key={item.id} item={item} onOpen={() => setOpen(item)} />
          ))}
        </ul>
        {more && !busy && (
          <button className="more" onClick={loadMore}>
            نمایش بیشتر
          </button>
        )}
      </main>

      {open && (
        <Detail
          item={open}
          onClose={() => setOpen(null)}
          onForget={(site) => forget(open, site)}
          onSimilar={() => {
            setLike(open);
            setOpen(null);
            scrollTo({ top: 0 });
          }}
        />
      )}
      {showDuplicates && <Duplicates onClose={() => setShowDuplicates(false)} />}
      {showFolders && status && <Folders status={status} onChange={refresh} onQuit={() => api.quit().then(() => setStopped(true))} onClose={() => setShowFolders(false)} />}
    </>
  );
}

const formatPeriod = ({ start, end }: { start: string; end: string }) =>
  start === end ? formatDate(start) : `${formatDate(start)} تا ${formatDate(end)}`;

const PAGE = 1 / Math.SQRT2; // the shape of A4

/** A text file has no picture, so its words are shown as a small page. */
function Sheet({ text, label }: { text: string; label: string }) {
  return (
    <span className="sheet" role="img" aria-label={label}>
      {text.split("\n").map((line, i) => (
        <span key={i} dir="auto">
          {line}
        </span>
      ))}
    </span>
  );
}

/** A page of the web: its site and its title, with the words that were found. */
function Page({ item }: { item: Item }) {
  const found = item.snippet?.map(([piece]) => piece).join("") === item.name;
  return (
    <span className="sheet">
      <span>{siteOf(item.paths[0])}</span>
      <span dir="auto">{found ? <Marked pieces={item.snippet!} /> : item.name}</span>
    </span>
  );
}

const Marked = ({ pieces }: { pieces: [string, boolean][] }) => pieces.map(([piece, match], i) => (match ? <mark key={i}>{piece}</mark> : piece));

function Tile({ item, onOpen }: { item: Item; onOpen: () => void }) {
  // Rows keep a similar height while every picture keeps its shape; extremes are cropped.
  const ratio = Math.min(2.6, Math.max(0.5, item.width && item.height ? item.width / item.height : item.kind === "audio" || item.kind === "page" ? 1.5 : PAGE));
  return (
    <li className={item.kind} style={{ "--ratio": ratio } as React.CSSProperties}>
      <button onClick={onOpen}>
        {item.thumb ? (
          <img src={`/api/assets/${item.id}/${item.kind === "video" && item.time ? `frame?time=${item.time}` : "thumb"}`} alt={item.name} loading="lazy" />
        ) : item.kind === "page" ? (
          <Page item={item} />
        ) : (
          <Sheet text={item.text || item.name} label={item.name} />
        )}
        {item.seconds !== null && (
          <span className="play">
            ▶ {item.time ? `از ${formatTime(item.time)}` : formatTime(item.seconds)}
          </span>
        )}
      </button>
      <div className="caption">
        {item.kind !== "page" && item.snippet && item.snippet.length > 0 && (
          <p dir="auto">
            <Marked pieces={item.snippet} />
          </p>
        )}
        {item.kind !== "image" && item.kind !== "page" && (
          <bdi className="name" title={item.name}>
            {item.name}
          </bdi>
        )}
        <time dateTime={item.taken_at}>{formatDate(item.taken_at)}</time>
        {item.snippet && item.page && <span>، صفحهٔ {number(item.page)}</span>}
      </div>
    </li>
  );
}

function Indexing({ status: { counts, progress, downloading } }: { status: Status }) {
  if (progress.error) return <span className="count error">خواندن فایل‌ها متوقف شد: {progress.error}</span>;
  if (downloading) return <span className="count">مدل‌ها دانلود می‌شوند. فقط بار اول است و چند دقیقه طول می‌کشد.</span>;
  if (progress.running && progress.total > 0)
    return (
      <span className="count">
        <progress value={progress.done} max={progress.total} /> {number(Math.floor(progress.done))} از {number(progress.total)} مورد خوانده شد
      </span>
    );
  return (
    <span className="count">
      {number(counts.done)} فایل{counts.pages > 0 && ` و ${number(counts.pages)} صفحهٔ وب`}
    </span>
  );
}
