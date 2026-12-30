import type { Month } from "./api";
import { MONTHS, number, plainNumber } from "./dates";

type Props = { months: Month[]; selected: string; onSelect: (month: Month | null) => void };

/** How many files each month has, newest first. Choosing a month shows only its files. */
export function Timeline({ months, selected, onSelect }: Props) {
  const most = Math.max(...months.map((m) => m.count));
  const years = [...new Set(months.map((m) => m.year))];
  return (
    <nav className="timeline" aria-label="ماه‌ها">
      {years.map((year) => (
        <section key={year}>
          <ol>
            {months
              .filter((m) => m.year === year)
              .map((m) => (
                <li key={m.start}>
                  <button aria-pressed={selected === m.start} onClick={() => onSelect(selected === m.start ? null : m)}>
                    <span className="amount">{number(m.count)}</span>
                    <span className="bar" style={{ "--share": m.count / most } as React.CSSProperties} />
                    <span>{MONTHS[m.month - 1]}</span>
                  </button>
                </li>
              ))}
          </ol>
          <h3>{plainNumber(year)}</h3>
        </section>
      ))}
    </nav>
  );
}
