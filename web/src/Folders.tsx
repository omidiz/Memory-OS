import { useCallback, useEffect, useState } from "react";
import { api, type Histories, type Status } from "./api";
import { number } from "./dates";
import { Dialog } from "./Dialog";

const ERRORS: Record<string, string> = {
  not_a_folder: "این نشانی پوشه‌ای روی این کامپیوتر نیست. نشانی کامل را وارد کن.",
  own_data: "این پوشه حافظهٔ خود برنامه را در بر دارد. یک زیرپوشهٔ دیگر انتخاب کن.",
};

type Props = { status: Status; onChange: () => Promise<void>; onQuit: () => Promise<void>; onClose: () => void };

export function Folders({ status, onChange, onQuit, onClose }: Props) {
  const [path, setPath] = useState("");
  const [error, setError] = useState("");
  const [removing, setRemoving] = useState("");
  const [histories, setHistories] = useState<Histories>({ browsers: [], forgotten: [] });
  const refresh = useCallback(() => api.histories().then(setHistories, (e: Error) => setError(e.message)), []);
  // Again when something was read, so that the numbers are right.
  useEffect(() => void refresh(), [refresh, status.progress.running, status.counts.pages]);
  const attempt = async (action: () => Promise<void>) => {
    try {
      await action();
      setError("");
      await Promise.all([onChange(), refresh()]);
      return true;
    } catch (e) {
      const { message } = e as Error;
      setError(ERRORS[message] ?? `انجام نشد: ${message}`);
      return false;
    }
  };

  return (
    <Dialog label="منبع‌ها" onClose={onClose} className="folders">
      <button className="close" onClick={onClose} aria-label="بستن">
        ✕
      </button>
      <h2>پوشه‌ها</h2>
      <p>تصویرها، سندها، ویدئوها و صداهای این پوشه‌ها و زیرپوشه‌هایشان روی همین کامپیوتر خوانده می‌شوند و جایی فرستاده نمی‌شوند.</p>
      <ul>
        {status.folders.map((folder) => (
          <li key={folder}>
            <bdi dir="ltr">{folder}</bdi>
            {removing === folder ? (
              <span>
                <button className="danger" onClick={() => attempt(() => api.removeFolder(folder))}>
                  حذف از حافظه
                </button>
                <button onClick={() => setRemoving("")}>نگه دار</button>
              </span>
            ) : (
              <button onClick={() => setRemoving(folder)}>حذف</button>
            )}
          </li>
        ))}
      </ul>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (await attempt(() => api.addFolder(path.trim()))) setPath("");
        }}
      >
        <label htmlFor="folder">نشانی کامل پوشه</label>
        <div>
          <input id="folder" dir="ltr" required value={path} onChange={(e) => setPath(e.target.value)} placeholder="C:\Users\me\Pictures" />
          <button className="primary">افزودن پوشه</button>
        </div>
      </form>
      {error && <p className="error">{error}</p>}
      <h2 className="next">تاریخچهٔ مرورگر</h2>
      <p>
        خاموش است، مگر خودت روشنش کنی. فقط عنوان و نشانی صفحه‌ها خوانده می‌شود و چیزی از اینترنت گرفته نمی‌شود. اگر صفحه‌ای را
        در مرورگر پاک کنی از این‌جا هم پاک می‌شود، مگر این‌که آخرین بازدیدش قدیمی‌تر از ۸۰ روز باشد. آن‌ها را همین‌جا فراموش کن.
      </p>
      {histories.browsers.length === 0 && <p className="quiet">مرورگری روی این کامپیوتر پیدا نشد.</p>}
      <ul>
        {histories.browsers.map(({ path, name, on, pages, error }) => (
          <li key={path}>
            <span>
              <bdi title={path}>{name}</bdi>
              {on && !error && <small> {number(pages)} صفحه</small>}
              {error && <small className="error"> خوانده نشد. شاید سیستم‌عامل اجازه نمی‌دهد: <bdi>{error}</bdi></small>}
            </span>
            {removing === path ? (
              <span>
                <button className="danger" onClick={() => attempt(() => api.removeHistory(path)).then(() => setRemoving(""))}>
                  حذف صفحه‌ها از حافظه
                </button>
                <button onClick={() => setRemoving("")}>نگه دار</button>
              </span>
            ) : on ? (
              <button onClick={() => setRemoving(path)}>خاموش کن</button>
            ) : (
              <button onClick={() => attempt(() => api.addHistory(path))}>روشن کن</button>
            )}
          </li>
        ))}
      </ul>
      {histories.forgotten.length > 0 && (
        <>
          <h3>سایت‌هایی که هرگز به یاد سپرده نمی‌شوند</h3>
          <ul>
            {histories.forgotten.map((site) => (
              <li key={site}>
                <bdi dir="ltr">{site}</bdi>
                <button onClick={() => attempt(() => api.allowSite(site))}>دوباره مجاز کن</button>
              </li>
            ))}
          </ul>
        </>
      )}
      <p>
        <button onClick={() => attempt(api.index)} disabled={status.progress.running}>
          {status.progress.running ? "در حال خواندن فایل‌ها" : "بررسی دوباره"}
        </button>
        {status.counts.failed > 0 && <small> {number(status.counts.failed)} فایل خوانده نشد</small>}
        {status.can_quit && (
          <button className="quit" onClick={() => onQuit().catch((e: Error) => setError(`انجام نشد: ${e.message}`))}>
            خاموش کردن برنامه
          </button>
        )}
      </p>
    </Dialog>
  );
}
