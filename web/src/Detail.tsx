import { useState } from "react";
import { api, type Item } from "./api";
import { formatDate } from "./dates";
import { Dialog } from "./Dialog";

const SOURCE = { exif: "تاریخ عکس‌برداری", filename: "تاریخ در نام فایل", mtime: "تاریخ آخرین تغییر فایل" };

type Props = { item: Item; onClose: () => void; onForget: () => Promise<void>; onSimilar: () => void };

export function Detail({ item, onClose, onForget, onSimilar }: Props) {
  const [message, setMessage] = useState("");
  const [asking, setAsking] = useState(false);
  const attempt = (action: Promise<unknown>, success = "") =>
    action.then(
      () => setMessage(success),
      (e: Error) => setMessage(`انجام نشد: ${e.message}`),
    );

  return (
    <Dialog label={item.name} onClose={onClose} className="detail">
      <a className="picture" href={`/api/assets/${item.id}/file`} target="_blank" rel="noreferrer" title="باز کردن در اندازهٔ کامل">
        <img src={`/api/assets/${item.id}/file`} alt={item.name} />
      </a>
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
        <div className="actions">
          <button className="primary" onClick={() => attempt(api.reveal(item.id))}>
            نمایش در پوشه
          </button>
          <button onClick={onSimilar}>تصویرهای شبیه این</button>
          {item.ocr_text && (
            <button onClick={() => attempt(navigator.clipboard.writeText(item.ocr_text), "متن کپی شد")}>کپی متن</button>
          )}
        </div>
        <p role="status" className="message">
          {message}
        </p>
        {item.ocr_text && (
          <section>
            <h3>متن داخل تصویر</h3>
            <div className="text">
              {item.ocr_text.split("\n").map((line, i) => (
                <p key={i} dir="auto">
                  {line}
                </p>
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
              <p>این تصویر و متنش از حافظه پاک می‌شود و دوباره خوانده نمی‌شود. خود فایل سر جایش می‌ماند.</p>
              <button className="danger" onClick={() => attempt(onForget())}>
                فراموش کن
              </button>
              <button onClick={() => setAsking(false)}>نگه دار</button>
            </>
          ) : (
            <button onClick={() => setAsking(true)}>فراموش کردن این تصویر</button>
          )}
        </section>
      </div>
    </Dialog>
  );
}
