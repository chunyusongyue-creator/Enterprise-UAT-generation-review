/** Display-only byte count for a log; never invent 0 when the source is unknown. */
export function formatLogBytes(primary?: number | null, fallback?: number | null): string {
  const value = primary ?? fallback;
  if (value === undefined || value === null || Number.isNaN(Number(value))) return "N/A";
  return `${Number(value)} bytes`;
}
