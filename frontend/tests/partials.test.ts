/**
 * Vitest unit tests for Django 6.0 template partial utilities (`src/partials.ts`).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  CSRF_COOKIE_NAME,
  CSRF_HEADER,
  fetchPartial,
  getCookie,
  initPartialTriggers,
  PARTIAL_REQUEST_HEADER,
  PartialRequestError,
  requestPartial,
  swapPartial,
} from "../src/partials";

/**
 * Clears all cookies currently attached to `document.cookie`.
 */
function clearDocumentCookies(): void {
  const entries = document.cookie.split(";");
  for (const entry of entries) {
    const separatorIndex = entry.indexOf("=");
    const cookieName = (separatorIndex === -1 ? entry : entry.slice(0, separatorIndex)).trim();
    if (cookieName.length > 0) {
      document.cookie = `${cookieName}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/`;
    }
  }
}

/**
 * Returns the first recorded call tuple from a spy or throws a descriptive error.
 *
 * @param calls - Recorded argument tuples from a Vitest mock.
 * @returns First recorded call tuple.
 */
function requireFirstCall<T>(calls: readonly T[]): T {
  const firstCall = calls[0];
  if (firstCall === undefined) {
    throw new Error("Expected spy to have been called at least once");
  }
  return firstCall;
}

/**
 * Flushes pending promise microtasks and macrotasks so async click handlers settle.
 *
 * @returns Promise resolving on the next timer tick.
 */
function flushAsyncWork(): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, 0);
  });
}

describe("getCookie", () => {
  beforeEach(() => {
    clearDocumentCookies();
  });

  it("extracts Django csrftoken from document.cookie", () => {
    document.cookie = "sessionid=session-xyz; path=/";
    document.cookie = `${CSRF_COOKIE_NAME}=csrf-token-abc123; path=/`;

    expect(getCookie(CSRF_COOKIE_NAME)).toBe("csrf-token-abc123");
    expect(getCookie("sessionid")).toBe("session-xyz");
  });

  it("preserves equals signs inside cookie values and decodes URI components", () => {
    const cookieSource = "other=1; csrftoken=base64==token%2Bplus; trailing=ok";

    expect(getCookie("csrftoken", cookieSource)).toBe("base64==token+plus");
  });

  it("matches exact cookie names without matching suffix collisions", () => {
    const cookieSource = "prefix_csrftoken=wrong; csrftoken=expected";

    expect(getCookie("csrftoken", cookieSource)).toBe("expected");
  });

  it("returns null for missing cookies, empty names, or empty cookie strings", () => {
    expect(getCookie("", "csrftoken=abc")).toBeNull();
    expect(getCookie("csrftoken", "")).toBeNull();
    expect(getCookie("missing", "csrftoken=abc")).toBeNull();
  });

  it("returns the raw value gracefully when URI decoding fails", () => {
    expect(getCookie("csrftoken", "csrftoken=%E0%A4%A")).toBe("%E0%A4%A");
  });
});

describe("fetchPartial", () => {
  beforeEach(() => {
    clearDocumentCookies();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("sends X-Partial-Request without X-CSRFToken on GET requests", async () => {
    document.cookie = `${CSRF_COOKIE_NAME}=should-not-attach; path=/`;
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("<p>Status OK</p>", { status: 200 }));

    const html = await fetchPartial("/status/");

    expect(html).toBe("<p>Status OK</p>");
    const [url, init] = requireFirstCall(fetchSpy.mock.calls);
    expect(url).toBe("/status/");
    expect(init?.method).toBe("GET");
    expect(init?.credentials).toBe("same-origin");

    const headers = new Headers(init?.headers);
    expect(headers.get(PARTIAL_REQUEST_HEADER)).toBe("true");
    expect(headers.get("Accept")).toBe("text/html");
    expect(headers.get(CSRF_HEADER)).toBeNull();
  });

  it("attaches X-CSRFToken from csrftoken cookie on non-GET requests", async () => {
    document.cookie = `${CSRF_COOKIE_NAME}=token-987654; path=/`;
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("<section>Solved</section>", { status: 200 }));

    const html = await fetchPartial("/puzzles/solve/", {
      method: "POST",
      body: JSON.stringify({ grid: "0".repeat(81) }),
      headers: { "Content-Type": "application/json" },
    });

    expect(html).toBe("<section>Solved</section>");
    const [, init] = requireFirstCall(fetchSpy.mock.calls);
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify({ grid: "0".repeat(81) }));

    const headers = new Headers(init?.headers);
    expect(headers.get(PARTIAL_REQUEST_HEADER)).toBe("true");
    expect(headers.get(CSRF_HEADER)).toBe("token-987654");
    expect(headers.get("Content-Type")).toBe("application/json");
  });

  it("preserves an explicit X-CSRFToken header override", async () => {
    document.cookie = `${CSRF_COOKIE_NAME}=cookie-token; path=/`;
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("<div>Updated</div>", { status: 200 }));

    await fetchPartial("/puzzles/update/", {
      method: "PATCH",
      headers: { [CSRF_HEADER]: "explicit-header-token" },
    });

    const [, init] = requireFirstCall(fetchSpy.mock.calls);
    const headers = new Headers(init?.headers);
    expect(headers.get(CSRF_HEADER)).toBe("explicit-header-token");
  });

  it("throws PartialRequestError on non-2xx HTTP responses", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(
      async () => new Response("Forbidden", { status: 403, statusText: "Forbidden" }),
    );

    await expect(fetchPartial("/puzzles/solve/", { method: "POST" })).rejects.toMatchObject({
      name: "PartialRequestError",
      status: 403,
      statusText: "Forbidden",
      url: "/puzzles/solve/",
    });

    await expect(fetchPartial("/puzzles/solve/", { method: "POST" })).rejects.toBeInstanceOf(
      PartialRequestError,
    );
  });

  it("does not attach the response body to PartialRequestError", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(
      async () => new Response("<b>secret body</b>", { status: 500, statusText: "Server Error" }),
    );

    const error: unknown = await fetchPartial("/puzzles/solve/").catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(PartialRequestError);
    expect(Object.values(error as object)).not.toContain("<b>secret body</b>");
    expect((error as Error).message).not.toContain("secret body");
  });
});

describe("requestPartial", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    clearDocumentCookies();
  });

  it("resolves with ok status and HTML on 2xx responses", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response("<p>done</p>", { status: 200, statusText: "OK" }),
    );

    await expect(requestPartial("/puzzles/solve/", { method: "POST" })).resolves.toEqual({
      ok: true,
      status: 200,
      statusText: "OK",
      html: "<p>done</p>",
    });
  });

  it("resolves (does not throw) with the error partial on non-2xx responses", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response('<div role="alert">Invalid puzzle</div>', {
        status: 400,
        statusText: "Bad Request",
      }),
    );

    await expect(requestPartial("/puzzles/solve/", { method: "POST" })).resolves.toEqual({
      ok: false,
      status: 400,
      statusText: "Bad Request",
      html: '<div role="alert">Invalid puzzle</div>',
    });
  });

  it("attaches partial request and CSRF headers like fetchPartial", async () => {
    document.cookie = `${CSRF_COOKIE_NAME}=request-token; path=/`;
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("", { status: 200 }));

    await requestPartial("/puzzles/hint/", { method: "POST" });

    const [, init] = requireFirstCall(fetchSpy.mock.calls);
    const headers = new Headers(init?.headers);
    expect(headers.get(PARTIAL_REQUEST_HEADER)).toBe("true");
    expect(headers.get(CSRF_HEADER)).toBe("request-token");
    expect(init?.credentials).toBe("same-origin");
  });

  it("rejects when the network request fails", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));

    await expect(requestPartial("/puzzles/solve/")).rejects.toBeInstanceOf(TypeError);
  });
});

describe("swapPartial", () => {
  beforeEach(() => {
    document.body.replaceChildren();
  });

  it("replaces container children safely with parsed HTML fragment nodes", () => {
    const container = document.createElement("div");
    const stale = document.createElement("span");
    stale.textContent = "Stale content";
    container.append(stale);
    document.body.append(container);

    swapPartial(container, '<article data-card="status"><h2>Ready</h2><p>All green</p></article>');

    expect(container.querySelector("span")).toBeNull();
    expect(container.querySelector("h2")?.textContent).toBe("Ready");
    expect(container.querySelector("p")?.textContent).toBe("All green");
  });

  it("defensively strips script elements and inline event handler attributes", () => {
    const container = document.createElement("div");
    document.body.append(container);

    swapPartial(
      container,
      [
        "<script>window.__leadingInjected = true;</script>",
        '<div id="safe-panel" onmouseover="evil()">',
        '  <button type="button" onclick="evil()" data-safe="yes">Refresh</button>',
        "  <script>window.__nestedInjected = true;</script>",
        "</div>",
        "<script>window.__trailingInjected = true;</script>",
      ].join(""),
    );

    expect(container.querySelectorAll("script")).toHaveLength(0);
    const panel = container.querySelector("#safe-panel");
    const button = container.querySelector("button");
    expect(panel?.hasAttribute("onmouseover")).toBe(false);
    expect(button?.hasAttribute("onclick")).toBe(false);
    expect(button?.getAttribute("data-safe")).toBe("yes");
    expect(button?.textContent).toBe("Refresh");
  });

  it("clears container children cleanly when given empty markup", () => {
    const container = document.createElement("div");
    const child = document.createElement("p");
    child.textContent = "Existing";
    container.append(child);

    swapPartial(container, "");

    expect(container.childNodes).toHaveLength(0);
  });
});

describe("initPartialTriggers", () => {
  beforeEach(() => {
    clearDocumentCookies();
    document.body.replaceChildren();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("fetches and swaps fragments when clicking triggers or their child nodes", async () => {
    const target = document.createElement("section");
    target.id = "status-card";
    target.textContent = "Initial";

    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("data-partial-url", "/?partial=status");
    button.setAttribute("data-partial-target", "#status-card");
    const iconSpan = document.createElement("span");
    iconSpan.textContent = "Refresh";
    button.append(iconSpan);

    document.body.append(target, button);

    let callCount = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => {
      callCount += 1;
      return new Response(
        `<p>Updated #${callCount}</p><button type="button" data-partial-url="/?partial=status" data-partial-target="#status-card">Again</button>`,
        { status: 200 },
      );
    });

    const swappedEvents: CustomEvent[] = [];
    target.addEventListener("partial:swapped", (event: Event) => {
      swappedEvents.push(event as CustomEvent);
    });

    const cleanup = initPartialTriggers(document);

    iconSpan.click();
    await flushAsyncWork();

    expect(target.querySelector("p")?.textContent).toBe("Updated #1");
    expect(button.hasAttribute("aria-busy")).toBe(false);
    expect(target.hasAttribute("aria-busy")).toBe(false);
    expect(swappedEvents).toHaveLength(1);

    // Delegated listener continues handling buttons inserted inside the swapped partial.
    const swappedButton = target.querySelector<HTMLButtonElement>("[data-partial-url]");
    expect(swappedButton).not.toBeNull();
    swappedButton?.click();
    await flushAsyncWork();

    expect(target.querySelector("p")?.textContent).toBe("Updated #2");
    expect(swappedEvents).toHaveLength(2);

    cleanup();
  });

  it("supports POST triggers with automatic CSRF token injection", async () => {
    document.cookie = `${CSRF_COOKIE_NAME}=post-csrf-token; path=/`;

    const target = document.createElement("div");
    target.id = "result-panel";
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("data-partial-url", "/puzzles/ping/");
    button.setAttribute("data-partial-target", "#result-panel");
    button.setAttribute("data-partial-method", "post");
    document.body.append(target, button);

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("<p>Queued</p>", { status: 200 }));

    const cleanup = initPartialTriggers(document);
    button.click();
    await flushAsyncWork();

    const [, init] = requireFirstCall(fetchSpy.mock.calls);
    const headers = new Headers(init?.headers);
    expect(init?.method).toBe("POST");
    expect(headers.get(PARTIAL_REQUEST_HEADER)).toBe("true");
    expect(headers.get(CSRF_HEADER)).toBe("post-csrf-token");
    expect(target.querySelector("p")?.textContent).toBe("Queued");

    cleanup();
  });

  it("dispatches partial:error, invokes onError, and resets aria-busy on failure", async () => {
    const target = document.createElement("div");
    target.id = "status-card";
    target.textContent = "Unchanged";

    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("data-partial-url", "/broken/");
    button.setAttribute("data-partial-target", "#status-card");
    document.body.append(target, button);

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response("Server error", { status: 500, statusText: "Internal Server Error" }),
    );

    const onError = vi.fn((_error: unknown, _trigger: HTMLElement): void => {});
    let errorEventCount = 0;
    target.addEventListener("partial:error", () => {
      errorEventCount += 1;
    });

    const cleanup = initPartialTriggers(document, onError);
    button.click();
    await flushAsyncWork();

    expect(target.textContent).toBe("Unchanged");
    expect(button.hasAttribute("aria-busy")).toBe(false);
    expect(target.hasAttribute("aria-busy")).toBe(false);
    expect(errorEventCount).toBe(1);
    expect(onError).toHaveBeenCalledTimes(1);

    const [reportedError, reportedTrigger] = requireFirstCall(onError.mock.calls);
    expect(reportedError).toBeInstanceOf(PartialRequestError);
    expect(reportedTrigger).toBe(button);

    cleanup();
  });

  it("stops responding to clicks after cleanup is invoked", async () => {
    const target = document.createElement("div");
    target.id = "status-card";
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("data-partial-url", "/status/");
    button.setAttribute("data-partial-target", "#status-card");
    document.body.append(target, button);

    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("<p>Fresh</p>", { status: 200 }));

    const cleanup = initPartialTriggers(document);
    cleanup();

    button.click();
    await flushAsyncWork();

    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
