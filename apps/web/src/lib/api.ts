import { createApiClient, type ImportResult } from "@anvesha/api-client";

/** Calls go to this app's /api/v1 routes, which forward them to the Anvesha API. */
export const api = createApiClient();

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type ValidationItem = { loc?: (string | number)[]; msg?: string };

/** The API's error body ({detail, code}, or FastAPI's validation list) as a sentence. */
export function errorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      return (detail as ValidationItem[])
        .slice(0, 3)
        .map((item) => {
          const field = (item.loc ?? []).filter((part) => part !== "body").join(".");
          return field ? `${field}: ${item.msg ?? "invalid"}` : (item.msg ?? "Invalid input");
        })
        .join("; ");
    }
  }
  return fallback;
}

type Result<T> = { data?: T; error?: unknown; response: Response };

/** The response data, or an ApiError with the server's explanation. */
export async function unwrap<T>(request: Promise<Result<T>>): Promise<T> {
  let result: Result<T>;
  try {
    result = await request;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("Can't reach the server. Check your connection and try again.", 0);
  }
  const { data, error, response } = result;
  if (!response.ok) {
    const code =
      error && typeof error === "object" && "code" in error
        ? String((error as { code: unknown }).code)
        : null;
    throw new ApiError(
      errorMessage(error, `The request failed (${response.status}).`),
      response.status,
      code,
    );
  }
  return data as T;
}

export function describeError(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return "Something went wrong.";
}

async function postFile(path: string, file: File, failure: string): Promise<Response> {
  const body = new FormData();
  body.append("file", file);
  let response: Response;
  try {
    response = await fetch(path, { method: "POST", body });
  } catch {
    throw new ApiError("Can't reach the server. Check your connection and try again.", 0);
  }
  if (!response.ok) {
    const error: unknown = await response.json().catch(() => null);
    const code =
      error && typeof error === "object" && "code" in error ? String(error.code) : null;
    throw new ApiError(errorMessage(error, `${failure} (${response.status}).`), response.status, code);
  }
  return response;
}

/** Upload a file as a project source (multipart, so it bypasses the JSON client). */
export async function uploadSource(projectId: string, file: File): Promise<void> {
  await postFile(`/api/v1/projects/${projectId}/sources/upload`, file, "The upload failed");
}

/** Import references from a Zotero (or other) export: CSL JSON, BibTeX or RIS. */
export async function importReferences(projectId: string, file: File): Promise<ImportResult> {
  const response = await postFile(
    `/api/v1/projects/${projectId}/sources/import/file`,
    file,
    "The import failed",
  );
  return (await response.json()) as ImportResult;
}

/** The same-origin URL that downloads a report in another format. */
export function reportExportUrl(
  reportId: string,
  format: "markdown" | "docx" | "bibtex" | "ris" | "csljson",
  evidence = false,
): string {
  const params = new URLSearchParams({ format });
  if (evidence) params.set("evidence", "true");
  return `/api/v1/reports/${reportId}/export?${params}`;
}

/** The same-origin URL that downloads every source in a project as a bibliography. */
export function sourcesExportUrl(projectId: string, format: "bibtex" | "ris" | "csljson"): string {
  return `/api/v1/projects/${projectId}/sources/export?format=${format}`;
}

/** Summarise an import's outcome in one sentence. */
export function describeImport(result: ImportResult): string {
  const counts = result.counts as Record<string, number | undefined>;
  const parts = [
    counts.added && `${counts.added} added`,
    counts.abstract_only && `${counts.abstract_only} saved as abstracts (full text unavailable)`,
    counts.already_saved && `${counts.already_saved} already saved`,
    counts.skipped && `${counts.skipped} skipped (no link or abstract)`,
    counts.failed && `${counts.failed} failed`,
  ].filter(Boolean);
  let text = parts.join(", ") || "Nothing imported";
  if (result.truncated) text += `. Only the first ${result.items.length} of ${result.found} were imported`;
  return `${text}.`;
}
