import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { useI18n } from "../i18n";
import { localizeLogLines } from "../utils/logLocalization";

interface LogMeta {
  status?: string;
  stage?: string;
  percent?: number;
  total_lines?: number;
  total_bytes?: number;
  next_offset?: number;
}

/** Incremental Run-scoped log reader. Only newly appended bytes are fetched. */
export function useTaskLog(runId: string, active: boolean) {
  const { language } = useI18n();
  const [lines, setLines] = useState<string[]>([]);
  const [meta, setMeta] = useState<LogMeta | null>(null);
  const offsetRef = useRef(0);
  const timerRef = useRef<number | undefined>(undefined);

  useEffect(() => {
    setLines([]);
    setMeta(null);
    offsetRef.current = 0;
  }, [runId]);

  useEffect(() => {
    if (!runId || !active) return;
    let cancelled = false;
    const tick = async () => {
      try {
        const offset = offsetRef.current;
        const query = offset
          ? `after_bytes=${offset}`
          : "tail_bytes=65536";
        const data = await api.get<{
          lines: string[]; next_offset: number; total_bytes: number;
          status?: string; stage?: string; percent?: number;
        }>(`/api/tasks/${runId}/logs?${query}`);
        if (!cancelled) {
          setMeta(data);
          if (data.lines.length) {
            setLines((prev) => [...prev, ...data.lines].slice(-1500));
          }
          offsetRef.current = data.next_offset || offset;
        }
      } catch {
        /* stale/ended jobs do not break the page */
      } finally {
        if (!cancelled) timerRef.current = window.setTimeout(tick, 2500);
      }
    };
    void tick();
    return () => {
      cancelled = true;
      if (timerRef.current) window.clearTimeout(timerRef.current);
    };
  }, [runId, active]);

  return { lines: localizeLogLines(lines, language), meta };
}
