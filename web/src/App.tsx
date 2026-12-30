import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type Item, type Results, type Status } from "./api";
import { formatDate, number, ranges } from "./dates";
import { Detail } from "./Detail";
import { Folders } from "./Folders";

const TYPING_PAUSE = 350;
const KIND_NAMES = { "": "فایل‌ها", image: "تصویرها", document: "سندها" };
const KINDS = [
  ["", "همه چیز"],
  ["image", "تصویرها"],
  ["document", "سندها"],
];

export function App() {
  const [text, setText] = useState("");
  const [range, setRange] = useState(0);
  const [kind, setKind] = useState("");
  const [like, setLike] = useState<Item | null>(null);
  const [results, setResults] = useState<Results | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<Item | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [showFolders, setShowFolders] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const periods = useMemo(() => ranges(), []);
  const done = status?.counts.done ?? 0;

  const refresh = useCallback(() => api.status().then(setStatus, (e: Error) => setError(e.message)), []);
  const running = status?.progress.running ?? true;
  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, running ? 1500 : 15000);
    return () => clearInterval(timer);
  }, [refresh, running]);

  // New files appear by themselves in the recent list, but never reshuffle the results of a search.
  const recentVersion = text.trim() || like ? 0 : done;
  useEffect(() => {
    const abort = new AbortController();
    const { start, end } = periods[range];
    setBusy(true);
    const timer = setTimeout(
      () =>
        (like ? api.similar(like.id, abort.signal) : api.search(text, start, end, kind, abort.signal)).then(
          (found) => {
            setResults(found);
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
  }, [text, range, kind, like, periods, recentVersion]);

  const forget = async (item: Item) => {
    await api.forget(item.id);
    setOpen(null);
    setResults((r) => r && { ...r, items: r.items.filter((i) => i.id !== item.id) });
    refresh();
  };

  const items = results?.items ?? [];
  const firstRun = status !== null && status.folders.length === 0;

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
          <select aria-label="بازهٔ زمانی" value={range} disabled={!!like} onChange={(e) => setRange(+e.target.value)}>
            {periods.map((p, i) => (
              <option key={p.label} value={i}>
                {p.label}
              </option>
            ))}
          </select>
          <select aria-label="نوع فایل" value={kind} disabled={!!like} onChange={(e) => setKind(e.target.value)}>
            {KINDS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <button onClick={() => setShowFolders(true)}>پوشه‌ها</button>
          {status && <Indexing status={status} />}
        </div>
      </header>

      <main aria-busy={busy}>
        {error && <p className="notice error">جست‌وجو انجام نشد: {error}</p>}
        {firstRun ? (
          <div className="notice">
            <p>هنوز پوشه‌ای اضافه نشده است. پوشهٔ تصاویر، اسکرین‌شات‌ها یا سندهایت را اضافه کن تا قابل جست‌وجو شوند.</p>
            <button className="primary" onClick={() => setShowFolders(true)}>
              افزودن پوشه
            </button>
          </div>
        ) : (
          !busy && !error && items.length === 0 && (
            <p className="notice">
              {done === 0
                ? "فایل‌ها در حال خوانده شدن‌اند. هر کدام که آماده شود همین‌جا پیدا می‌شود."
                : "با این بازهٔ زمانی و نوع فایل چیزی نیست. یکی از آن‌ها را بازتر کن."}
            </p>
          )
        )}
        <ul className={busy ? "wall stale" : "wall"}>
          {items.map((item) => (
            <Tile key={item.id} item={item} onOpen={() => setOpen(item)} />
          ))}
        </ul>
      </main>

      {open && (
        <Detail
          item={open}
          onClose={() => setOpen(null)}
          onForget={() => forget(open)}
          onSimilar={() => {
            setLike(open);
            setOpen(null);
            scrollTo({ top: 0 });
          }}
        />
      )}
      {showFolders && status && <Folders status={status} onChange={refresh} onClose={() => setShowFolders(false)} />}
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

function Tile({ item, onOpen }: { item: Item; onOpen: () => void }) {
  // Rows keep a similar height while every picture keeps its shape; extremes are cropped.
  const ratio = Math.min(2.6, Math.max(0.5, item.width && item.height ? item.width / item.height : PAGE));
  return (
    <li style={{ "--ratio": ratio } as React.CSSProperties}>
      <button onClick={onOpen}>
        {item.thumb ? (
          <img src={`/api/assets/${item.id}/thumb`} alt={item.name} loading="lazy" />
        ) : (
          <Sheet text={item.text} label={item.name} />
        )}
      </button>
      <div className="caption">
        {item.snippet && item.snippet.length > 0 && (
          <p dir="auto">
            {item.snippet.map(([piece, match], i) => (match ? <mark key={i}>{piece}</mark> : piece))}
          </p>
        )}
        {item.kind === "document" && (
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

function Indexing({ status: { counts, progress } }: { status: Status }) {
  if (progress.error) return <span className="count error">خواندن فایل‌ها متوقف شد: {progress.error}</span>;
  if (progress.running && progress.total > 0)
    return (
      <span className="count">
        <progress value={progress.done} max={progress.total} /> {number(progress.done)} از {number(progress.total)} فایل خوانده شد
      </span>
    );
  return <span className="count">{number(counts.done)} فایل</span>;
}
