const long = new Intl.DateTimeFormat("fa-IR", { day: "numeric", month: "long", year: "numeric" });
const parts = new Intl.DateTimeFormat("en-US-u-ca-persian-nu-latn", { year: "numeric", month: "numeric", day: "numeric" });

/** "2026-12-30" or a full local time, without the shift that Date applies to bare dates. */
const parse = (iso: string) => new Date(iso.length === 10 ? `${iso}T00:00:00` : iso);
export const formatDate = (iso: string) => long.format(parse(iso));
export const MONTHS = "فروردین اردیبهشت خرداد تیر مرداد شهریور مهر آبان آذر دی بهمن اسفند".split(" ");
export const plainNumber = (n: number) => n.toLocaleString("fa-IR", { useGrouping: false });
export const number = (n: number) => n.toLocaleString("fa-IR");

const isoDay = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

function jalali(d: Date) {
  const get = (type: string) => parseInt(parts.formatToParts(d).find((p) => p.type === type)!.value, 10);
  return { year: get("year"), month: get("month"), day: get("day") };
}

/** 1 Farvardin falls between 19 and 22 March. */
function newYear(jalaliYear: number): Date {
  for (let day = 19; day <= 22; day++) {
    const d = new Date(jalaliYear + 621, 2, day);
    const j = jalali(d);
    if (j.month === 1 && j.day === 1) return d;
  }
  throw new Error(`No new year in ${jalaliYear}`);
}

export type Range = { label: string; start: string; end: string };

export function ranges(today = new Date()): Range[] {
  const ago = (days: number) => isoDay(new Date(today.getFullYear(), today.getMonth(), today.getDate() - days));
  const year = jalali(today).year;
  return [
    { label: "همهٔ زمان‌ها", start: "", end: "" },
    { label: "۷ روز اخیر", start: ago(7), end: "" },
    { label: "۳۰ روز اخیر", start: ago(30), end: "" },
    ...Array.from({ length: 6 }, (_, back) => {
      const next = newYear(year - back + 1);
      return {
        label: `سال ${plainNumber(year - back)}`,
        start: isoDay(newYear(year - back)),
        end: isoDay(new Date(next.getFullYear(), next.getMonth(), next.getDate() - 1)),
      };
    }),
  ];
}

/** Seconds as a player shows them: ۳:۰۷ or ۱:۰۲:۰۳ */
export const formatTime = (seconds: number) => {
  const whole = Math.floor(seconds);
  const parts = [Math.floor(whole / 3600), Math.floor(whole / 60) % 60, whole % 60];
  if (parts[0] === 0) parts.shift();
  return parts.map((part, i) => part.toLocaleString("fa-IR", { minimumIntegerDigits: i ? 2 : 1 })).join(":");
};
