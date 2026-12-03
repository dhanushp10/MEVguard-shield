import { formatUnits, parseUnits } from "ethers";

/** Base-unit string/BigInt -> "12,345.6789" (display only). */
export function fmt(value, places = 4) {
  if (value === null || value === undefined || value === "") return "—";
  const big = BigInt(value);
  const neg = big < 0n;
  const [whole, frac = ""] = formatUnits(neg ? -big : big, 18).split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${neg ? "-" : ""}${grouped}.${(frac + "0".repeat(places)).slice(0, places)}`;
}

/** "12.5" -> base units BigInt, or null when the text is not a valid positive amount. */
export function parseTokens(text) {
  try {
    const v = parseUnits(String(text).trim(), 18);
    return v > 0n ? v : null;
  } catch {
    return null;
  }
}

export const short = (addr) => (addr ? `${addr.slice(0, 6)}…${addr.slice(-4)}` : "—");
export const bps = (n) => (n === null || n === undefined ? "—" : `${n} bps (${(n / 100).toFixed(2)}%)`);
export const pct = (x) => (x === null || x === undefined ? "n/a" : `${(x * 100).toFixed(1)}%`);
export const num = (x, d = 3) => (x === null || x === undefined ? "n/a" : Number(x).toFixed(d));
