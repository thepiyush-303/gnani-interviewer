/**
 * The visitor's IP address to pass to the API (rate limits, audit log), from
 * X-Forwarded-For (decisions.md Q15, D16).
 *
 * Next.js keeps an X-Forwarded-For header the visitor sent and only fills it in
 * when it's missing, so the visitor can write anything there. Each proxy we run
 * (load balancer, CDN) appends the address it saw on the right. With
 * TRUSTED_PROXY_HOPS = N, the address N places from the right was added by our
 * own outermost proxy, so it is the real visitor; everything to its left is
 * ignored. If the header is shorter than N, it didn't come through our proxies
 * and nothing is passed on.
 *
 * 0 (the default, for running on your own machine) passes the header on as is.
 * Production must run behind a proxy that appends the address, and set N.
 */
export function visitorForwardedFor(header: string | null, hopsSetting = process.env.TRUSTED_PROXY_HOPS): string | null {
  if (!header) return null;
  const hops = Number.parseInt(hopsSetting ?? "0", 10);
  if (!Number.isInteger(hops) || hops <= 0) return header;
  const chain = header
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
  return chain.length >= hops ? (chain[chain.length - hops] ?? null) : null;
}
