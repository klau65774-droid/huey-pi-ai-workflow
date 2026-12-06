import type {
  BenchmarksResponse,
  InspectionResponse,
  LabSimulateResponse,
  MetaResponse,
  PresetsListResponse,
  SecurityAuditResponse,
} from "../types/api";

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(message: string, status: number, code: string, requestId: string | null) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException
    ? err.name === "AbortError"
    : err instanceof Error && err.name === "AbortError";
}

async function requestJson<T>(url: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body != null && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  init.signal?.throwIfAborted();
  const response = await fetch(url, { ...init, headers });
  init.signal?.throwIfAborted();

  const requestId = response.headers.get("x-request-id");
  let body: unknown = null;
  try {
    body = await response.json();
  } catch (err) {
    init.signal?.throwIfAborted();
    if (isAbortError(err)) throw err;
    if (response.ok) {
      throw new ApiClientError("The backend returned an unreadable JSON response.", response.status, "INVALID_RESPONSE", requestId);
    }
  }
  init.signal?.throwIfAborted();

  if (!response.ok) {
    if (
      body &&
      typeof body === "object" &&
      "error" in body &&
      body.error &&
      typeof body.error === "object"
    ) {
      const errObj = body.error as Record<string, unknown>;
      throw new ApiClientError(
        String(errObj.message ?? `Request failed (${response.status})`),
        response.status,
        String(errObj.code ?? "HTTP_ERROR"),
        typeof errObj.request_id === "string" ? errObj.request_id : requestId,
      );
    }
    throw new ApiClientError(`HTTP ${response.status} error`, response.status, "HTTP_ERROR", requestId);
  }
  if (body === null || typeof body !== "object" || Array.isArray(body)) {
    throw new ApiClientError("The backend returned an unexpected response.", response.status, "INVALID_RESPONSE", requestId);
  }
  return body as T;
}

export const api = {
  getMeta(signal?: AbortSignal): Promise<MetaResponse> {
    return requestJson<MetaResponse>("/api/v1/meta", { method: "GET", signal });
  },
  getPresets(signal?: AbortSignal): Promise<PresetsListResponse> {
    return requestJson<PresetsListResponse>("/api/v1/presets", { method: "GET", signal });
  },
  inspectPreset(
    payload: { preset_id: string; policy_overrides?: Record<string, unknown> | null },
    signal?: AbortSignal,
  ): Promise<InspectionResponse> {
    return requestJson<InspectionResponse>("/api/v1/inspect/preset", {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    });
  },
  inspectCustom(
    nodesJson: string,
    options: Record<string, unknown>,
    signal?: AbortSignal,
  ): Promise<InspectionResponse> {
    const nodes: unknown = JSON.parse(nodesJson);
    if (!Array.isArray(nodes) || nodes.length === 0) {
      return Promise.reject(new ApiClientError("Enter a non-empty array of workflow nodes.", 0, "INVALID_WORKFLOW_GRAPH", null));
    }
    const fields = JSON.stringify(options).slice(1, -1);
    return requestJson<InspectionResponse>("/api/v1/inspect/custom", {
      method: "POST",
      body: `{"nodes":${nodesJson}${fields ? "," + fields : ""}}`,
      signal,
    });
  },
  simulateLab(payload: Record<string, unknown>, signal?: AbortSignal): Promise<LabSimulateResponse> {
    return requestJson<LabSimulateResponse>("/api/v1/lab/simulate", {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    });
  },
  securityAudit(payload: Record<string, unknown>, signal?: AbortSignal): Promise<SecurityAuditResponse> {
    return requestJson<SecurityAuditResponse>("/api/v1/security/audit", {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    });
  },
  getBenchmarks(signal?: AbortSignal): Promise<BenchmarksResponse> {
    return requestJson<BenchmarksResponse>("/api/v1/benchmarks", { method: "GET", signal });
  },
};
