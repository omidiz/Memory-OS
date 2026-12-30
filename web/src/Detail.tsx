import { useEffect, useState } from "react";
import { api, CATEGORIES, type Item } from "./api";
import { formatDate, formatTime, number } from "./dates";
import { Dialog } from "./Dialog";
import { Player, Scenes, type Seek, Transcript, useMoments } from "./Player";

const SIMILAR = { image: "تصویرهای شبیه این", document: "سندهای شبیه این", video: "ویدئوهای شبیه این", audio: "صداهای شبیه این" };
const SOURCE = { exif: "تاریخ عکس‌برداری یا ضبط", filename: "تاریخ در نام فایل", mtime: "تاریخ آخرین تغییر فایل" };

type Props = { item: Item; onClose: () => void; onForget: () => Promise<void>; onSimilar: () => void };

export function Detail({ item, onClose, onForget, onSimilar }: Props) {
  const [message, setMessage] = useState("");
  const [asking, setAsking] = useState(false);
  const attempt = (action: Promise<unknown>, success = "") =>
    action.then(
      () => setMessage(success),
      (e: Error) => setMessage(`انجام نشد: ${e.message}`),
    );

  const [categories, setCategories] = useState<string[]>([]);
  useEffect(() => {
    api.categories(item.id).then(setCategories, (e: Error) => setMessage(`انجام نشد: ${e.message}`));
  }, [item.id]);
  const toggle = async (name: string) => {
    const member = !categories.includes(name);
    await api.correct(item.id, name, member);
    setCategories(member ? [...categories, name] : categories.filter((c) => c !== name));
  };

  const isDocument = item.kind === "document";
  const isTimed = item.kind === "video" || item.kind === "audio";
  const moments = useMoments(item);
  const [time, setTime] = useState(item.time ?? 0);
  const [seek, setSeek] = useState<Seek>(null);
  const go = (to: number) => {
    setTime(to);
    setSeek({ time: to });
  };
  const file = `/api/assets/${item.id}/file${item.page ? `#page=${item.page}` : ""}`;

  return (
    <Dialog label={item.name} onClose={onClose} className="detail">
      {isTimed ? (
        <div className={`picture ${item.kind}`}>
          <Player item={item} onTime={setTime} seek={seek} />
        </div>
      ) : (
          <a className="picture" href={file} target="_blank" rel="noreferrer" title={isDocument ? "باز کردن سند" : "باز کردن در اندازهٔ کامل"}>
            {item.kind === "image" ? (
              <img src={file} alt={item.name} />
            ) : item.page ? (
              <img src={`/api/assets/${item.id}/pages/${item.page}`} alt={`صفحهٔ ${number(item.page)} از ${item.name}`} />
            ) : (
              <Lines text={item.text} />
            )}
          </a>
      )}
      <div className="facts">
        <button className="close" onClick={onClose} aria-label="بستن">
          ✕
        </button>
        <h2>
          <bdi>{item.name}</bdi>
        </h2>
        <p title={SOURCE[item.date_source]}>
          {formatDate(item.taken_at)}
          {item.date_source === "mtime" && <small> بر اساس {SOURCE.mtime}</small>}
        </p>
        {item.page && item.pages && (
          <p>
            صفحهٔ {number(item.page)} از {number(item.pages)}
          </p>
        )}
        {item.seconds !== null && <p>مدت {formatTime(item.seconds)}</p>}
        {item.note && (
          <p className="error">
            {isTimed
              ? "فقط چهار ساعت اول این فایل خوانده شد و قابل جست‌وجوست."
              : "همهٔ سند خوانده نشد: فقط صفحه‌های اول آن قابل جست‌وجوست."}
          </p>
        )}
        <div className="actions">
          <button className="primary" onClick={() => attempt(api.reveal(item.id))}>
            نمایش در پوشه
          </button>
          <button onClick={onSimilar}>{SIMILAR[item.kind]}</button>
          {item.text && (
            <button onClick={() => attempt(navigator.clipboard.writeText(moments ? moments.lines.map((l) => l.text).join("\n") : item.text), "متن کپی شد")}>کپی متن</button>
          )}
        </div>
        <p role="status" className="message">
          {message}
        </p>
        {moments && <Scenes item={item} moments={moments} time={time} onSeek={go} />}
        {moments && <Transcript item={item} moments={moments} time={time} onSeek={go} />}
        {!isTimed && item.text && (item.page || !isDocument) && (
          <section>
            <h3>{isDocument ? "بخش پیداشده" : "متن داخل تصویر"}</h3>
            <Lines text={item.text} />
          </section>
        )}
        {!isTimed && (
          <section>
            <h3>دسته</h3>
            <div className="categories">
              {Object.entries(CATEGORIES).map(([name, label]) => (
                <button key={name} aria-pressed={categories.includes(name)} onClick={() => attempt(toggle(name))}>
                  {label}
                </button>
              ))}
            </div>
          </section>
        )}
        <section>
          <h3>{item.paths.length > 1 ? `${item.paths.length.toLocaleString("fa-IR")} نسخهٔ یکسان` : "محل فایل"}</h3>
          <ul className="paths" dir="ltr">
            {item.paths.map((path) => (
              <li key={path}>{path}</li>
            ))}
          </ul>
        </section>
        <section className="forget">
          {asking ? (
            <>
              <p>این فایل و متنش از حافظه پاک می‌شود و دوباره خوانده نمی‌شود. خود فایل سر جایش می‌ماند.</p>
              <button className="danger" onClick={() => attempt(onForget())}>
                فراموش کن
              </button>
              <button onClick={() => setAsking(false)}>نگه دار</button>
            </>
          ) : (
            <button onClick={() => setAsking(true)}>فراموش کردن این فایل</button>
          )}
        </section>
      </div>
    </Dialog>
  );
}

function Lines({ text }: { text: string }) {
  return (
    <div className="text">
      {text.split("\n").map((line, i) => (
        <p key={i} dir="auto">
          {line}
        </p>
      ))}
    </div>
  );
}
