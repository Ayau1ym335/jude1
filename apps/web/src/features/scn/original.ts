// FN-SCN-12 download original scan, client side (TSK-SCN-12-U; FR-011, SEC-15, SEC-16).
//
// GET /api/v1/scans/{id}/original returns the uploaded bytes unchanged (re-hashed on read).
// The server checks the case scope, logs the read before sending a byte, and names the file
// J-xxxxxxxx_scan_<n>.<ext>, never the uploaded name. Its SHA-256 is in the ETag and in the
// case contents, so the download can be checked against the hash shown there.
export function originalHref(scanId: string): string {
  return `/api/v1/scans/${encodeURIComponent(scanId)}/original`;
}
