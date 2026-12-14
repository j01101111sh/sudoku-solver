/**
 * Lightweight, CSP-strict client utilities for Django 6.0 Template Partials.
 *
 * Sends `X-Partial-Request: true` and Django's `X-CSRFToken` header on mutating
 * requests, then parses and swaps returned HTML fragments safely via `DOMParser`
 * while stripping `<script>` elements and inline `on*` event attributes.
 */

/** Request header signaling Django views to render a template partial fragment. */
export const PARTIAL_REQUEST_HEADER = "X-Partial-Request";

/** Request header used by Django's CSRF middleware for AJAX/fetch requests. */
export const CSRF_HEADER = "X-CSRFToken";

/** Default cookie name storing Django's CSRF token. */
export const CSRF_COOKIE_NAME = "csrftoken";

/** Supported HTTP methods for partial requests. */
export type HttpMethod =
  | "GET"
  | "POST"
  | "PUT"
  | "PATCH"
  | "DELETE"
  | "HEAD"
  | "OPTIONS";

/** Options accepted by {@link requestPartial} and {@link fetchPartial}. */
export interface PartialRequestOptions {
  /** HTTP method to send. Defaults to `"GET"`. */
  method?: HttpMethod;
  /** Optional request payload for non-GET requests. */
  body?: BodyInit | null;
  /** Additional HTTP headers merged into the request. */
  headers?: HeadersInit;
  /** Optional `AbortSignal` to cancel an in-flight request. */
  signal?: AbortSignal;
  /** Cookie name used to read the CSRF token. Defaults to `"csrftoken"`. */
  csrfCookieName?: string;
  /** Explicit cookie header string override (primarily useful in unit tests). */
  cookieSource?: string;
}

/** Callback invoked when a delegated partial trigger fails to fetch or swap. */
export type PartialErrorHandler = (error: unknown, trigger: HTMLElement) => void;

/** Visual severity variants supported by {@link showToast}. */
export type ToastVariant = "info" | "success" | "error";

/** Error thrown when a partial fragment request receives a non-2xx HTTP response. */
export class PartialRequestError extends Error {
  /** HTTP status code returned by the server. */
  public readonly status: number;

  /** HTTP status reason phrase returned by the server. */
  public readonly statusText: string;

  /** Endpoint URL that failed to load. */
  public readonly url: string;

  /**
   * Creates a new {@link PartialRequestError}.
   *
   * @param url - Requested partial endpoint URL.
   * @param status - HTTP response status code.
   * @param statusText - HTTP response status text.
   */
  public constructor(url: string, status: number, statusText: string) {
    const detail = statusText.length > 0 ? `${status} ${statusText}` : `${status}`;
    super(`Partial request to "${url}" failed with HTTP ${detail}`);
    this.name = "PartialRequestError";
    this.url = url;
    this.status = status;
    this.statusText = statusText;
  }
}

/** HTTP methods considered CSRF-safe by Django and RFC 9110. */
const SAFE_HTTP_METHODS: ReadonlySet<string> = new Set(["GET", "HEAD", "OPTIONS"]);

/** All supported uppercase HTTP method names. */
const ALLOWED_HTTP_METHODS: ReadonlySet<string> = new Set<HttpMethod>([
  "GET",
  "POST",
  "PUT",
  "PATCH",
  "DELETE",
  "HEAD",
  "OPTIONS",
]);

/** Selector matching elements wired to trigger Django partial refreshes. */
const PARTIAL_TRIGGER_SELECTOR = "[data-partial-url][data-partial-target]";

/**
 * Type guard checking whether an uppercase string is a supported {@link HttpMethod}.
 *
 * @param value - Candidate uppercase HTTP method string.
 * @returns `true` if `value` is a supported {@link HttpMethod}.
 */
function isHttpMethod(value: string): value is HttpMethod {
  return ALLOWED_HTTP_METHODS.has(value);
}

/**
 * Reads a named cookie value safely from `document.cookie` or an explicit cookie string.
 *
 * Preserves `=` characters inside cookie values (such as base64 tokens) and
 * gracefully handles malformed percent-encoding without throwing.
 *
 * @param name - Exact cookie name to look up (for example, `"csrftoken"`).
 * @param cookieString - Optional raw cookie string; defaults to `document.cookie`.
 * @returns Decoded cookie value, or `null` if not found.
 */
export function getCookie(name: string, cookieString?: string): string | null {
  if (name.length === 0) {
    return null;
  }

  const source =
    cookieString !== undefined
      ? cookieString
      : typeof document !== "undefined"
        ? document.cookie
        : "";

  if (source.trim().length === 0) {
    return null;
  }

  for (const entry of source.split(";")) {
    const trimmed = entry.trim();
    const separatorIndex = trimmed.indexOf("=");
    if (separatorIndex === -1) {
      continue;
    }

    const cookieKey = trimmed.slice(0, separatorIndex).trim();
    if (cookieKey !== name) {
      continue;
    }

    const rawValue = trimmed.slice(separatorIndex + 1);
    try {
      return decodeURIComponent(rawValue);
    } catch {
      return rawValue;
    }
  }

  return null;
}

/**
 * Outcome of a partial request that resolved with an HTTP response, whatever its status.
 */
export interface PartialResponse {
  /** `true` when the server answered with a 2xx status. */
  readonly ok: boolean;

  /** HTTP status code returned by the server. */
  readonly status: number;

  /** HTTP status reason phrase returned by the server. */
  readonly statusText: string;

  /** Server-rendered HTML fragment (a success partial or an error partial). */
  readonly html: string;
}

/**
 * Requests an HTML fragment from a Django 6.0 template partial endpoint without
 * treating non-2xx statuses as exceptions.
 *
 * Use this when the server renders an error partial (e.g. a 400 validation banner)
 * that should be swapped into the page. Returning the body as a normal value keeps
 * server markup out of exception objects, so error-handling code never feeds
 * exception text into an HTML sink.
 *
 * Always attaches `X-Partial-Request: true` and `credentials: "same-origin"`.
 * On non-safe methods (`POST`, `PUT`, `PATCH`, `DELETE`), automatically reads
 * Django's CSRF cookie and attaches `X-CSRFToken` unless already provided.
 *
 * @param url - Endpoint URL returning a Django template partial HTML fragment.
 * @param options - Optional HTTP method, payload, headers, signal, or cookie overrides.
 * @returns Promise resolving to the response status and HTML body.
 * @throws {TypeError} When the network request itself fails (rejected `fetch`).
 */
export async function requestPartial(
  url: string,
  options?: PartialRequestOptions,
): Promise<PartialResponse> {
  const method: HttpMethod = options?.method ?? "GET";
  const headers = new Headers(options?.headers);
  headers.set(PARTIAL_REQUEST_HEADER, "true");

  if (!headers.has("Accept")) {
    headers.set("Accept", "text/html");
  }

  if (!SAFE_HTTP_METHODS.has(method) && !headers.has(CSRF_HEADER)) {
    const cookieName = options?.csrfCookieName ?? CSRF_COOKIE_NAME;
    const csrfToken =
      options?.cookieSource !== undefined
        ? getCookie(cookieName, options.cookieSource)
        : getCookie(cookieName);

    if (csrfToken !== null && csrfToken.length > 0) {
      headers.set(CSRF_HEADER, csrfToken);
    }
  }

  const requestInit: RequestInit = {
    method,
    headers,
    credentials: "same-origin",
  };

  if (options?.body !== undefined) {
    requestInit.body = options.body;
  }

  if (options?.signal !== undefined) {
    requestInit.signal = options.signal;
  }

  const response = await fetch(url, requestInit);
  const html = await response.text();
  return {
    ok: response.ok,
    status: response.status,
    statusText: response.statusText,
    html,
  };
}

/**
 * Fetches an HTML fragment from a Django 6.0 template partial endpoint.
 *
 * Shares request behaviour with {@link requestPartial} but rejects on non-2xx
 * statuses. The response body is intentionally not attached to the thrown error.
 *
 * @param url - Endpoint URL returning a Django template partial HTML fragment.
 * @param options - Optional HTTP method, payload, headers, signal, or cookie overrides.
 * @returns Promise resolving to the returned HTML string.
 * @throws {PartialRequestError} When the server responds with a non-2xx HTTP status.
 */
export async function fetchPartial(
  url: string,
  options?: PartialRequestOptions,
): Promise<string> {
  const result = await requestPartial(url, options);
  if (!result.ok) {
    throw new PartialRequestError(url, result.status, result.statusText);
  }

  return result.html;
}

/**
 * Safely parses an HTML fragment via `DOMParser` and replaces a target element's children.
 *
 * Defensively strips all executable `<script>` nodes (retaining inert
 * `<script type="application/json">` data blocks emitted by Django's `json_script`)
 * and all inline `on*` event handler attributes before importing nodes into the
 * target's document, keeping updates CSP-safe.
 *
 * @param target - Container DOM element whose children will be replaced.
 * @param html - HTML fragment markup returned by a Django partial view.
 */
export function swapPartial(target: Element, html: string): void {
  const parser = new DOMParser();
  const parsedDocument = parser.parseFromString(html, "text/html");

  for (const scriptNode of parsedDocument.body.querySelectorAll("script")) {
    const scriptType = (scriptNode.getAttribute("type") ?? "").trim().toLowerCase();
    if (scriptType !== "application/json") {
      scriptNode.remove();
    }
  }

  for (const element of parsedDocument.body.querySelectorAll("*")) {
    for (const attribute of Array.from(element.attributes)) {
      if (attribute.name.toLowerCase().startsWith("on")) {
        element.removeAttribute(attribute.name);
      }
    }
  }

  const ownerDoc = target.ownerDocument;
  const importedNodes = Array.from(parsedDocument.body.childNodes, (node) =>
    ownerDoc.importNode(node, true),
  );

  target.replaceChildren(...importedNodes);
}

/**
 * Resolves the HTTP method declared on a partial trigger element.
 *
 * @param trigger - Element containing optional `data-partial-method`.
 * @returns Validated {@link HttpMethod}, defaulting to `"GET"`.
 */
function getTriggerMethod(trigger: HTMLElement): HttpMethod {
  const rawMethod = trigger.getAttribute("data-partial-method");
  if (rawMethod === null) {
    return "GET";
  }

  const normalized = rawMethod.trim().toUpperCase();
  return isHttpMethod(normalized) ? normalized : "GET";
}

/**
 * Binds delegated click handling for elements with `[data-partial-url]` and `[data-partial-target]`.
 *
 * Using document-level delegation ensures buttons embedded inside newly swapped
 * partial fragments continue to work without re-initialization. Sets `aria-busy="true"`
 * while a request is in flight and dispatches `partial:swapped` or `partial:error`
 * custom events on the target element.
 *
 * @param root - Document on which to register the delegated listener. Defaults to `document`.
 * @param onError - Optional callback invoked if fetching or swapping fails.
 * @returns Cleanup function that removes the delegated click listener.
 */
export function initPartialTriggers(
  root: Document = document,
  onError?: PartialErrorHandler,
): () => void {
  const handleClick = (event: Event): void => {
    const eventTarget = event.target;
    if (!(eventTarget instanceof Element)) {
      return;
    }

    const trigger = eventTarget.closest<HTMLElement>(PARTIAL_TRIGGER_SELECTOR);
    if (trigger === null) {
      return;
    }

    const url = trigger.getAttribute("data-partial-url")?.trim() ?? "";
    const targetSelector = trigger.getAttribute("data-partial-target")?.trim() ?? "";
    if (url.length === 0 || targetSelector.length === 0) {
      return;
    }

    const targetElement = root.querySelector(targetSelector);
    if (targetElement === null) {
      return;
    }

    event.preventDefault();
    if (trigger.getAttribute("aria-busy") === "true") {
      return;
    }

    const method = getTriggerMethod(trigger);
    trigger.setAttribute("aria-busy", "true");
    targetElement.setAttribute("aria-busy", "true");

    void (async (): Promise<void> => {
      try {
        const html = await fetchPartial(url, { method });
        swapPartial(targetElement, html);
        targetElement.dispatchEvent(
          new CustomEvent("partial:swapped", {
            bubbles: true,
            detail: { url, targetSelector },
          }),
        );
      } catch (error: unknown) {
        targetElement.dispatchEvent(
          new CustomEvent("partial:error", {
            bubbles: true,
            detail: { url, targetSelector, error },
          }),
        );
        if (onError !== undefined) {
          onError(error, trigger);
        }
      } finally {
        trigger.removeAttribute("aria-busy");
        targetElement.removeAttribute("aria-busy");
      }
    })();
  };

  root.addEventListener("click", handleClick);

  return (): void => {
    root.removeEventListener("click", handleClick);
  };
}

/** CSS utility classes applied per {@link ToastVariant}. */
const TOAST_VARIANT_CLASSES: Readonly<Record<ToastVariant, readonly string[]>> = {
  info: [
    "border-slate-300",
    "bg-white",
    "text-slate-900",
    "dark:border-slate-700",
    "dark:bg-slate-800",
    "dark:text-slate-100",
  ],
  success: [
    "border-emerald-300",
    "bg-emerald-50",
    "text-emerald-950",
    "dark:border-emerald-800",
    "dark:bg-emerald-950",
    "dark:text-emerald-100",
  ],
  error: [
    "border-rose-300",
    "bg-rose-50",
    "text-rose-950",
    "dark:border-rose-800",
    "dark:bg-rose-950",
    "dark:text-rose-100",
  ],
};

/** Default auto-dismiss duration for toast notifications in milliseconds. */
const TOAST_DISMISS_MS = 4500;

/**
 * Displays a transient, CSP-safe toast notification inside `#toast-region`.
 *
 * Uses CSS classes only (zero inline `style` attributes) and auto-dismisses
 * after a brief delay.
 *
 * @param message - Human-readable notification text.
 * @param variant - Visual severity (`"info"`, `"success"`, or `"error"`). Defaults to `"info"`.
 * @param root - Target document containing `#toast-region`. Defaults to `document`.
 * @returns The created toast element, or `null` if `#toast-region` is absent.
 */
export function showToast(
  message: string,
  variant: ToastVariant = "info",
  root: Document = document,
): HTMLDivElement | null {
  const region = root.getElementById("toast-region");
  if (region === null) {
    return null;
  }

  const toast = root.createElement("div");
  toast.setAttribute("role", variant === "error" ? "alert" : "status");
  toast.setAttribute("data-toast", "");
  toast.setAttribute("data-toast-variant", variant);
  toast.classList.add(
    "pointer-events-auto",
    "rounded-xl",
    "border",
    "px-4",
    "py-2.5",
    "text-sm",
    "font-medium",
    "shadow-md",
    ...TOAST_VARIANT_CLASSES[variant],
  );
  toast.textContent = message;

  region.append(toast);

  if (typeof setTimeout === "function") {
    setTimeout(() => {
      toast.remove();
    }, TOAST_DISMISS_MS);
  }

  return toast;
}

