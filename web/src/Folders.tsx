import { useState } from "react";
import { api, type Status } from "./api";
import { number } from "./dates";
import { Dialog } from "./Dialog";

const ERRORS: Record<string, string> = {
  not_a_folder: "این نشانی پوشه‌ای روی این کامپیوتر نیست. نشانی کامل را وارد کن.",
  own_data: "این پوشه حافظهٔ خود برنامه را در بر دارد. یک زیرپوشهٔ دیگر انتخاب کن.",
};

type Props = { status: Status; onChange: () => Promise<void>; onClose: () => void };

export function Folders({ status, onChange, onClose }: Props) {
  const [path, setPath] = useState("");
  const [error, setError] = useState("");
  const [removing, setRemoving] = useState("");
  const attempt = async (action: () => Promise<void>) => {
    try {
      await action();
      setError("");
      await onChange();
      return true;
    } catch (e) {
      const { message } = e as Error;
      setError(ERRORS[message] ?? `انجام نشد: ${message}`);
      return false;
    }
  };

  return (
    <Dialog label="پوشه‌ها" onClose={onClose} className="folders">
      <button className="close" onClick={onClose} aria-label="بستن">
        ✕
      </button>
      <h2>پوشه‌ها</h2>
      <p>تصویرها و سندهای این پوشه‌ها و زیرپوشه‌هایشان روی همین کامپیوتر خوانده می‌شوند و جایی فرستاده نمی‌شوند.</p>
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
      <p>
        <button onClick={() => attempt(api.index)} disabled={status.progress.running}>
          {status.progress.running ? "در حال خواندن فایل‌ها" : "بررسی دوبارهٔ پوشه‌ها"}
        </button>
        {status.counts.failed > 0 && <small> {number(status.counts.failed)} فایل خوانده نشد</small>}
      </p>
    </Dialog>
  );
}
