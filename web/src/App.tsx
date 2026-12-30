import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type Item, type Results, type Status } from "./api";
import { formatDate, number, ranges } from "./dates";
import { Detail } from "./Detail";
import { Folders } from "./Folders";

const TYPING_PAUSE = 350;

export function App() {
  const [text, setText] = useState("");
  const [range, setRange] = useState(0);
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

  // New images appear by themselves in the recent list, but never reshuffle the results of a search.
  const recentVersion = text.trim() || like ? 0 : done;
  useEffect(() => {
    const abort = new AbortController();
    const { start, end } = periods[range];
    setBusy(true);
    const timer = setTimeout(
      () =>
        (like ? api.similar(like.id, abort.signal) : api.search(text, start, end, abort.signal)).then(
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
  }, [text, range, like, periods, recentVersion]);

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
          <label htmlFor="q">دنبال چه تصویری هستی؟</label>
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
              results?.period && (
                <span>
                  تصویرهای{" "}
                  {results.period.start === results.period.end
                    ? formatDate(results.period.start)
                    : `${formatDate(results.period.start)} تا ${formatDate(results.period.end)}`}{" "}
                  بالاتر می‌آیند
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
          <button onClick={() => setShowFolders(true)}>پوشه‌ها</button>
          {status && <Indexing status={status} />}
        </div>
      </header>

      <main aria-busy={busy}>
        {error && <p className="notice error">جست‌وجو انجام نشد: {error}</p>}
        {firstRun ? (
          <div className="notice">
            <p>هنوز پوشه‌ای اضافه نشده است. پوشهٔ تصاویر یا اسکرین‌شات‌هایت را اضافه کن تا قابل جست‌وجو شوند.</p>
            <button className="primary" onClick={() => setShowFolders(true)}>
              افزودن پوشه
            </button>
          </div>
        ) : (
          !busy && !error && items.length === 0 && (
            <p className="notice">
              {done === 0
                ? "تصویرها در حال خوانده شدن‌اند. هر کدام که آماده شود همین‌جا پیدا می‌شود."
                : "در این بازهٔ زمانی تصویری نیست. بازهٔ بزرگ‌تری انتخاب کن."}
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

function Tile({ item, onOpen }: { item: Item; onOpen: () => void }) {
  // Rows keep a similar height while every picture keeps its shape; extremes are cropped.
  const ratio = Math.min(2.6, Math.max(0.5, item.width / item.height));
  return (
    <li style={{ "--ratio": ratio } as React.CSSProperties}>
      <button onClick={onOpen}>
        <img src={`/api/assets/${item.id}/thumb`} alt={item.name} loading="lazy" />
      </button>
      <div className="caption">
        {item.snippet && item.snippet.length > 0 && (
          <p dir="auto">
            {item.snippet.map(([piece, match], i) => (match ? <mark key={i}>{piece}</mark> : piece))}
          </p>
        )}
        <time dateTime={item.taken_at}>{formatDate(item.taken_at)}</time>
      </div>
    </li>
  );
}

function Indexing({ status: { counts, progress } }: { status: Status }) {
  if (progress.error) return <span className="count error">خواندن تصویرها متوقف شد: {progress.error}</span>;
  if (progress.running && progress.total > 0)
    return (
      <span className="count">
        <progress value={progress.done} max={progress.total} /> {number(progress.done)} از {number(progress.total)} تصویر خوانده شد
      </span>
    );
  return <span className="count">{number(counts.done)} تصویر</span>;
}
