export function normalizeApiBaseUrl(url?: string | null): string | undefined {
  const trimmed = url?.trim().replace(/\/+$/, "");
  return trimmed || undefined;
}

export function isRemoteApiOrigin(url?: string | null): boolean {
  const normalized = normalizeApiBaseUrl(url);
  if (!normalized) {
    return false;
  }
  return !/^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/i.test(normalized);
}

export function resolveCandidateApiBaseUrls(configuredUrl?: string | null): string[] {
  const normalized = normalizeApiBaseUrl(configuredUrl);
  if (normalized && isRemoteApiOrigin(normalized)) {
    return [normalized];
  }
  return Array.from(
    new Set(
      [
        normalized,
        "http://127.0.0.1:8000",
        "http://127.0.0.1:8001",
        "http://localhost:8000",
        "http://localhost:8001",
      ].filter(Boolean) as string[],
    ),
  );
}

export function buildNetworkErrorMessage(activeUrl: string, remote: boolean): string {
  if (remote) {
    return `The ATLAS neural backend at ${activeUrl} is unreachable right now, sir. Please verify the deployment service status.`;
  }
  return "The ATLAS neural backend appears to be offline or unreachable on ports 8000 and 8001, sir. Please start the backend service via 'run_backend.ps1' or 'python -m uvicorn backend.app.main:app'.";
}

export function mapHttpErrorMessage(
  status: number,
  bodyMessage?: string | null,
  retryAfter?: number,
): string {
  if (bodyMessage) {
    return bodyMessage;
  }
  if (status === 429) {
    return retryAfter !== undefined && !isNaN(retryAfter)
      ? `Rate limit reached. Please wait ${retryAfter} seconds before trying again.`
      : "Too many requests. Please wait a moment before trying again.";
  }
  if (status === 401) {
    return "Authentication is required to perform this action.";
  }
  if (status === 403) {
    return "You do not have permission to perform this action.";
  }
  if (status === 413) {
    return "Request payload exceeds maximum allowed size.";
  }
  return "The ATLAS backend is unavailable right now.";
}
