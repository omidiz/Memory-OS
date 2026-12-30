import { useEffect, useState } from "react";
import { api, type Copy } from "./api";
import { number } from "./dates";
import { Dialog } from "./Dialog";

const megabytes = (bytes: number) =>
  bytes < 1e6
    ? `${number(Math.max(1, Math.round(bytes / 1e3)))} کیلوبایت`
    : `${(bytes / 1e6).toLocaleString("fa-IR", { maximumFractionDigits: 1 })} مگابایت`;

export function Duplicates({ onClose }: { onClose: () => void }) {
  const [groups, setGroups] = useState<Copy[][] | null>(null);
  const [error, setError] = useState("");
  const fail = (e: Error) => setError(`انجام نشد: ${e.message}`);
  useEffect(() => {
    api.duplicates().then(setGroups, fail);
  }, []);

  return (
    <Dialog label="تصویرهای تکراری" onClose={onClose} className="duplicates">
      <button className="close" onClick={onClose} aria-label="بستن">
        ✕
      </button>
      <h2>تصویرهای تکراری</h2>
      <p>
        نسخه‌های یک تصویر با اندازه یا کیفیت متفاوت. برنامه چیزی را حذف نمی‌کند؛ فایل را در پوشه‌اش پیدا کن و خودت تصمیم بگیر.
      </p>
      {error && <p className="error">{error}</p>}
      {!groups && !error && <p role="status">در حال مقایسهٔ تصویرها</p>}
      {groups?.length === 0 && <p>تصویر تکراری پیدا نشد.</p>}
      {groups?.map((group) => (
        <ul key={group[0].id}>
          {group.map((item) => (
            <li key={item.id}>
              <a href={`/api/assets/${item.id}/file`} target="_blank" rel="noreferrer">
                <img src={`/api/assets/${item.id}/thumb`} alt={item.name} loading="lazy" />
              </a>
              <bdi title={item.paths.join("\n")}>{item.name}</bdi>
              <small>
                {number(item.width!)} در {number(item.height!)}، {megabytes(item.size)}
              </small>
              <button onClick={() => api.reveal(item.id).catch(fail)}>نمایش در پوشه</button>
            </li>
          ))}
        </ul>
      ))}
    </Dialog>
  );
}
