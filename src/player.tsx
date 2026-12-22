import { useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";
import { Download, FolderOpen, Pause, Play } from "lucide-react";
import { api, formatClock, previewUrl, type OutputFile } from "./bridge";

const errorMessage = (error: unknown) =>
  typeof error === "string" ? error : error instanceof Error ? error.message : "Preview unavailable.";

export interface StemCardProps {
  title: string;
  file: OutputFile;
  onOpen: (file: OutputFile) => void;
  onSave: (file: OutputFile) => void;
  compact?: boolean;
}

export function StemCard({ title, file, onOpen, onSave, compact = false }: StemCardProps) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const [src, setSrc] = useState("");
  const [peaks, setPeaks] = useState<number[]>([]);
  const [duration, setDuration] = useState(0);
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [loading, setLoading] = useState(true);
  const [previewError, setPreviewError] = useState("");

  const fallbackBars = useMemo(
    () => Array.from({ length: 56 }, (_, index) => 0.28 + 0.5 * Math.abs(Math.sin(index * 1.73) * Math.cos(index * 0.41))),
    [],
  );
  const bars = peaks.length ? peaks : fallbackBars;
  const progress = duration > 0 ? Math.min(1, Math.max(0, time / duration)) : 0;

  useEffect(() => {
    let disposed = false;
    const audio = audioRef.current;
    if (audio) {
      try {
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
      } catch {
        // jsdom and some embedded engines do not implement load().
      }
    }
    setSrc("");
    setPeaks([]);
    setDuration(0);
    setTime(0);
    setPlaying(false);
    setPreviewError("");
    setLoading(true);

    void (async () => {
      try {
        const preview = await api.prepareAudioPreview(file.path);
        if (disposed) return;
        const safePeaks = Array.isArray(preview?.peaks)
          ? preview.peaks.filter(value => typeof value === "number" && Number.isFinite(value))
          : [];
        const safeDuration =
          typeof preview?.duration === "number" && Number.isFinite(preview.duration) && preview.duration > 0
            ? preview.duration
            : 0;
        setPeaks(safePeaks);
        setDuration(safeDuration);
        setSrc(previewUrl(file.path));
        setLoading(false);
      } catch (error) {
        if (!disposed) {
          setLoading(false);
          setPreviewError(errorMessage(error));
        }
      }
    })();

    return () => {
      disposed = true;
      const current = audioRef.current;
      if (current) {
        try {
          current.pause();
          current.removeAttribute("src");
          current.load();
        } catch {
          // Ignore unsupported media APIs during teardown.
        }
      }
    };
  }, [file.path]);

  async function togglePlayback() {
    const audio = audioRef.current;
    if (!audio || !src) return;
    if (playing) {
      audio.pause();
      return;
    }
    try {
      if (audio.ended || (duration > 0 && audio.currentTime >= duration - 0.05)) {
        audio.currentTime = 0;
        setTime(0);
      }
      await audio.play();
    } catch (error) {
      setPlaying(false);
      setPreviewError(errorMessage(error));
    }
  }

  function seek(event: ChangeEvent<HTMLInputElement>) {
    const next = Number(event.currentTarget.value);
    if (!Number.isFinite(next)) return;
    const clamped = Math.max(0, duration > 0 ? Math.min(next, duration) : next);
    setTime(clamped);
    if (audioRef.current && src) {
      try {
        audioRef.current.currentTime = clamped;
      } catch {
        // Metadata may not be ready yet; the next play/seek will apply it.
      }
    }
  }

  function handleLoadedMetadata() {
    const audio = audioRef.current;
    if (audio && Number.isFinite(audio.duration) && audio.duration > 0) {
      setDuration(audio.duration);
    }
    setLoading(false);
  }

  return (
    <article className={`stem-card${compact ? " compact" : ""}`}>
      <h3>{title}</h3>
      <div className="stem-player">
        <button
          type="button"
          className="play-button"
          aria-label={`${playing ? "Pause" : "Play"} ${title}`}
          disabled={!src || loading}
          onClick={() => void togglePlayback()}
        >
          {playing ? <Pause size={15} fill="currentColor" /> : <Play size={15} fill="currentColor" />}
        </button>

        <div className={`waveform${loading ? " loading" : ""}`}>
          <div className="wave-bars" aria-hidden="true">
            {bars.map((peak, index) => {
              const height = Math.max(5, Math.min(100, Math.round(peak * 100)));
              const isPlayed = (index + 0.5) / bars.length <= progress;
              return (
                <span
                  key={index}
                  className={`wave-bar${isPlayed ? " played" : ""}`}
                  style={{ height: `${height}%` }}
                />
              );
            })}
          </div>
          <input
            type="range"
            className="scrubber"
            aria-label={`Seek ${title}`}
            min={0}
            max={Math.max(duration, 0.01)}
            step={0.01}
            value={duration > 0 ? Math.min(time, duration) : 0}
            disabled={!src || duration <= 0}
            onChange={seek}
          />
        </div>

        <span className="stem-time" aria-label={`${title} playback time`}>
          {formatClock(time)} / {formatClock(duration)}
        </span>

        <div className="stem-actions">
          <button
            type="button"
            className="icon-button outlined"
            aria-label={`Open Folder ${title}`}
            title="Open Folder"
            onClick={() => onOpen(file)}
          >
            <FolderOpen size={16} />
          </button>
          <button
            type="button"
            className="icon-button outlined"
            aria-label={`Save ${title}`}
            title="Save"
            onClick={() => onSave(file)}
          >
            <Download size={16} />
          </button>
        </div>
      </div>
      {previewError && <p className="player-error" role="status">{previewError}</p>}
      <audio
        ref={audioRef}
        src={src || undefined}
        preload="metadata"
        onLoadedMetadata={handleLoadedMetadata}
        onDurationChange={handleLoadedMetadata}
        onTimeUpdate={event => setTime(event.currentTarget.currentTime)}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => {
          setPlaying(false);
          setTime(duration);
        }}
        onError={() => {
          if (src) {
            setPlaying(false);
            setLoading(false);
            setPreviewError("Preview could not be loaded.");
          }
        }}
      />
    </article>
  );
}
