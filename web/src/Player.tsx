import { useEffect, useRef, useState } from "react";
import { api, type Item, type Moments } from "./api";
import { formatTime } from "./dates";

const STRIP = 24; // pictures; each is taken out of the video when it is shown

/** Plays a video or sound file from the moment that was found. */
export function Player({ item, onTime, seek }: { item: Item; onTime: (time: number) => void; seek: Seek }) {
  const [failed, setFailed] = useState(false);
  const player = useRef<HTMLVideoElement>(null);
  const start = useRef(item.time ?? 0);
  useEffect(() => {
    if (seek && player.current) {
      player.current.currentTime = seek.time;
      player.current.play().catch(() => {}); // the browser may want a click first
    }
  }, [seek]);

  if (failed)
    return (
      <div className="unplayable">
        {item.kind === "video" && <img src={`/api/assets/${item.id}/frame?time=${seek?.time ?? start.current}`} alt={item.name} />}
        <p>
          مرورگر این قالب را پخش نمی‌کند. با «نمایش در پوشه» آن را در برنامهٔ خودت باز کن
          {start.current > 0 && ` و به دقیقهٔ ${formatTime(start.current)} برو`}.
        </p>
      </div>
    );
  const common = {
    ref: player,
    src: `/api/assets/${item.id}/file`,
    controls: true,
    preload: "metadata",
    onLoadedMetadata: () => {
      if (player.current) player.current.currentTime = start.current;
    },
    onTimeUpdate: () => player.current && onTime(player.current.currentTime),
    onError: () => setFailed(true),
  };
  return item.kind === "video" ? <video {...common} aria-label={item.name} /> : <audio {...common} aria-label={item.name} />;
}

export type Seek = { time: number } | null;

export function useMoments(item: Item): Moments | null {
  const [moments, setMoments] = useState<Moments | null>(null);
  const timed = item.kind === "video" || item.kind === "audio";
  useEffect(() => {
    if (timed) api.moments(item.id).then(setMoments, () => setMoments({ scenes: [], lines: [] }));
  }, [item.id, timed]);
  return moments;
}

type Props = { item: Item; moments: Moments; time: number; onSeek: (time: number) => void };

export function Scenes({ item, moments, time, onSeek }: Props) {
  const step = Math.max(1, Math.ceil(moments.scenes.length / STRIP));
  const scenes = moments.scenes.filter((_, i) => i % step === 0);
  const current = scenes.findLastIndex((scene) => scene <= time + 0.5);
  if (scenes.length < 2) return null;
  return (
    <section>
      <h3>صحنه‌ها</h3>
      <ol className="scenes">
        {scenes.map((scene, i) => (
          <li key={scene}>
            <button aria-current={i === current} onClick={() => onSeek(scene)}>
              <img src={`/api/assets/${item.id}/frame?time=${scene}`} alt="" loading="lazy" />
              <time>{formatTime(scene)}</time>
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function Transcript({ item, moments, time, onSeek }: Props) {
  const list = useRef<HTMLOListElement>(null);
  const current = moments.lines.findLastIndex((line) => line.time <= time + 0.5);
  useEffect(() => {
    // Scrolls the list alone, not the page around it.
    const line = list.current?.children[current] as HTMLElement | undefined;
    if (line && list.current) list.current.scrollTop = line.offsetTop - list.current.clientHeight / 3;
  }, [current]);
  if (moments.lines.length === 0) return item.seconds ? <p className="quiet">گفتار یا نوشته‌ای در آن پیدا نشد.</p> : null;
  return (
    <section>
      <h3>گفته‌ها و نوشته‌ها</h3>
      <ol className="transcript" ref={list}>
        {moments.lines.map((line, i) => (
          <li key={i}>
            <button aria-current={i === current} onClick={() => onSeek(line.time)}>
              <time>{formatTime(line.time)}</time>
              <span dir="auto">
                {line.text}
                {!line.spoken && <small> (روی تصویر)</small>}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}

