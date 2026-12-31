// Times from the server.
//
// The server writes its clock in UTC without saying so ("2026-12-31T21:02:23"),
// and a browser reads a time with no zone as local time. In Ghana the two are
// the same, which is why nobody noticed; anywhere else every "2 hours ago" was
// off by the distance from Greenwich.

/** Milliseconds since the epoch for a server timestamp or a number; NaN if it is neither. */
export function serverTime(value) {
  if (typeof value === 'number') return value
  if (!value) return NaN
  const text = String(value)
  const zoned = /[zZ]$|[+-]\d\d:?\d\d$/.test(text)
  return Date.parse(zoned ? text : `${text}Z`)
}
