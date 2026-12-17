import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, vi } from "vitest";
import { AppRoutes, createQueryClient } from "./App";
import type { ProjectOut, SessionOut } from "./api/client";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeSession(role = "owner", scopes = ["read", "write", "ingest", "admin"]): SessionOut {
  return {
    user: { id: "019a0000-0000-7000-8000-000000000001", email: "owner@example.com", display_name: "Owner" },
    workspace: { id: "019a0000-0000-7000-8000-000000000002", name: "Default workspace", slug: "default" },
    role,
    scopes,
    api_key_id: null,
  };
}

function makeProject(overrides: Partial<ProjectOut> = {}): ProjectOut {
  const now = "2026-12-16T00:00:00Z";
  return {
    id: "019a0000-0000-7000-8000-000000000010",
    workspace_id: "019a0000-0000-7000-8000-000000000002",
    name: "Safety Suite",
    slug: "safety-suite",
    description: "Refusal checks",
    content_capture_enabled: false,
    content_capture_violation: "drop",
    remote_judges_allowed: false,
    min_slice_sample_count: 30,
    observation_retention_days: null,
    content_retention_days: null,
    evaluation_output_retention_days: null,
    created_at: now,
    updated_at: now,
    ...overrides,
  };
}

function LocationEcho() {
  const location = useLocation();
  return <div data-testid="location-echo">{`${location.pathname}${location.search}${location.hash}`}</div>;
}

function renderApp(initialEntries: Array<string | { pathname: string; state?: unknown }> = ["/"]) {
  const qc = createQueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={initialEntries}>
        <AppRoutes />
        <LocationEcho />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

let mockCookie = "";

afterEach(() => {
  mockCookie = "";
  vi.restoreAllMocks();
});

test("shows disabled setup notice when bootstrap token is unconfigured", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
    jsonResponse(200, { setup_required: true, setup_enabled: false }),
  );
  renderApp();
  expect(await screen.findByRole("heading", { name: "Initial workspace setup" })).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("OPENTRACE_BOOTSTRAP_TOKEN");
  expect(screen.getByRole("button", { name: "Create owner & workspace" })).toBeDisabled();
});

test("first-run setup creates owner and transitions to empty projects page", async () => {
  const session = makeSession();
  const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const req = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(req.url, "http://localhost");
    if (url.pathname === "/api/v1/setup/status") {
      return jsonResponse(200, { setup_required: true, setup_enabled: true });
    }
    if (url.pathname === "/api/v1/setup" && req.method === "POST") {
      return jsonResponse(201, session);
    }
    if (url.pathname === "/api/v1/auth/me") {
      return jsonResponse(200, session);
    }
    if (url.pathname === "/api/v1/projects") {
      return jsonResponse(200, { items: [], next_cursor: null });
    }
    return jsonResponse(404, { error: { code: "not_found", message: "not found" } });
  });

  renderApp();
  await screen.findByRole("heading", { name: "Initial workspace setup" });

  fireEvent.change(screen.getByLabelText("Bootstrap token"), { target: { value: "secret-boot" } });
  fireEvent.change(screen.getByLabelText("Owner email"), { target: { value: "owner@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse battery" } });
  fireEvent.click(screen.getByRole("button", { name: "Create owner & workspace" }));

  expect(await screen.findByRole("heading", { name: "No projects yet" })).toBeInTheDocument();
  expect(fetchSpy).toHaveBeenCalled();
});

test("login sends CSRF, creates project, handles error/retry, and logs out", async () => {
  const session = makeSession();
  let loggedIn = false;
  let failProjectsOnce = true;
  const projects: ProjectOut[] = [];
  const csrfHeaders: Array<string | null> = [];

  vi.spyOn(document, "cookie", "get").mockImplementation(() => mockCookie);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const req = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(req.url, "http://localhost");
    if (["POST", "PUT", "PATCH", "DELETE"].includes(req.method)) {
      csrfHeaders.push(req.headers.get("X-CSRF-Token"));
    }
    if (url.pathname === "/api/v1/setup/status") {
      return jsonResponse(200, { setup_required: false, setup_enabled: true });
    }
    if (url.pathname === "/api/v1/auth/me") {
      return loggedIn
        ? jsonResponse(200, session)
        : jsonResponse(401, { error: { code: "unauthenticated", message: "Authentication required." } });
    }
    if (url.pathname === "/api/v1/auth/login" && req.method === "POST") {
      loggedIn = true;
      mockCookie = "ot_csrf=csrf-token-123";
      return jsonResponse(200, session);
    }
    if (url.pathname === "/api/v1/auth/logout" && req.method === "POST") {
      loggedIn = false;
      mockCookie = "";
      return new Response(null, { status: 204 });
    }
    if (url.pathname === "/api/v1/projects" && req.method === "GET") {
      if (failProjectsOnce) {
        failProjectsOnce = false;
        return jsonResponse(500, {
          error: { code: "internal_error", message: "Temporary DB error", request_id: "req_err" },
        });
      }
      return jsonResponse(200, { items: projects, next_cursor: null });
    }
    if (url.pathname === "/api/v1/projects" && req.method === "POST") {
      const created = makeProject({ name: "My Eval", slug: "my-eval" });
      projects.push(created);
      return jsonResponse(201, created);
    }
    return jsonResponse(404, { error: { code: "not_found", message: "not found" } });
  });

  renderApp(["/projects"]);
  expect(await screen.findByRole("heading", { name: "Sign in to OpenTrace" })).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "owner@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse battery" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

  // First load errors -> retry recovers to empty state; ErrorBanner includes request ID.
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Temporary DB error");
  expect(alert).toHaveTextContent("Request ID: req_err");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("heading", { name: "No projects yet" })).toBeInTheDocument();

  // Create a project and see it appear with count badge.
  fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "My Eval" } });
  fireEvent.click(screen.getByRole("button", { name: "Create project" }));
  expect(await screen.findByText("My Eval")).toBeInTheDocument();
  expect(screen.getByText("1 project")).toBeInTheDocument();

  // Logout sends CSRF header and redirects back to login.
  fireEvent.click(screen.getByRole("button", { name: "Log out" }));
  await waitFor(() => {
    expect(screen.getByRole("heading", { name: "Sign in to OpenTrace" })).toBeInTheDocument();
  });
  expect(csrfHeaders).toContain("csrf-token-123");
});

test("viewer role hides project creation form and paginates with page-2 error recovery", async () => {
  const viewerSession = makeSession("viewer", ["read"]);
  const p1 = makeProject({
    id: "019a0000-0000-7000-8000-000000000011",
    name: "مشروع التقييم",
    slug: "rtl-eval",
  });
  const p2 = makeProject({
    id: "019a0000-0000-7000-8000-000000000012",
    name: "Page Two Eval",
    slug: "page-two-eval",
  });
  let failPage2Once = true;

  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const req = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(req.url, "http://localhost");
    if (url.pathname === "/api/v1/setup/status") {
      return jsonResponse(200, { setup_required: false, setup_enabled: true });
    }
    if (url.pathname === "/api/v1/auth/me") {
      return jsonResponse(200, viewerSession);
    }
    if (url.pathname === "/api/v1/projects") {
      const cursor = url.searchParams.get("cursor");
      if (!cursor) {
        return jsonResponse(200, { items: [p1], next_cursor: "cur-2" });
      }
      if (cursor === "cur-2" && failPage2Once) {
        failPage2Once = false;
        return jsonResponse(503, {
          error: { code: "unavailable", message: "Page 2 failed", request_id: "req_p2" },
        });
      }
      return jsonResponse(200, { items: [p2], next_cursor: null });
    }
    return jsonResponse(404, { error: { code: "not_found", message: "not found" } });
  });

  renderApp(["/projects"]);
  const rtlItem = await screen.findByText("مشروع التقييم");
  expect(rtlItem).toHaveAttribute("dir", "auto");
  expect(screen.getByText("1 project loaded (more available)")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Create project" })).not.toBeInTheDocument();
  expect(screen.getByRole("navigation", { name: "Primary navigation" })).toBeInTheDocument();

  // Trigger page-2 failure: page 1 stays visible and Retry fetches page 2 cleanly.
  fireEvent.click(screen.getByRole("button", { name: "Load more" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Page 2 failed");
  expect(screen.getByText("مشروع التقييم")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Page Two Eval")).toBeInTheDocument();
  expect(screen.getByText("2 projects")).toBeInTheDocument();
});

test("displays 422 validation details and clears cached project list on 401 logout + account switch", async () => {
  const userA = makeSession("owner", ["read", "write"]);
  const userB: SessionOut = {
    ...makeSession("owner", ["read"]),
    user: { id: "019a0000-0000-7000-8000-000000000099", email: "userb@example.com", display_name: "B" },
    workspace: { id: "019a0000-0000-7000-8000-000000000098", name: "Workspace B", slug: "ws-b" },
  };
  let activeUser: SessionOut | null = userA;

  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const req = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(req.url, "http://localhost");
    if (url.pathname === "/api/v1/setup/status") {
      return jsonResponse(200, { setup_required: false, setup_enabled: true });
    }
    if (url.pathname === "/api/v1/auth/me") {
      return activeUser
        ? jsonResponse(200, activeUser)
        : jsonResponse(401, { error: { code: "unauthenticated", message: "expired" } });
    }
    if (url.pathname === "/api/v1/projects" && req.method === "GET") {
      if (activeUser?.workspace.slug === "ws-b") {
        return jsonResponse(200, { items: [], next_cursor: null });
      }
      return jsonResponse(200, { items: [makeProject({ name: "Tenant A Secret" })], next_cursor: null });
    }
    if (url.pathname === "/api/v1/projects" && req.method === "POST") {
      return jsonResponse(422, {
        error: {
          code: "validation_error",
          message: "The request is invalid.",
          request_id: "req_422",
          details: { errors: [{ loc: ["body", "slug"], msg: "Invalid slug format", type: "value_error" }] },
        },
      });
    }
    if (url.pathname === "/api/v1/auth/logout" && req.method === "POST") {
      activeUser = null;
      return jsonResponse(401, { error: { code: "unauthenticated", message: "Session already expired" } });
    }
    if (url.pathname === "/api/v1/auth/login" && req.method === "POST") {
      activeUser = userB;
      return jsonResponse(200, userB);
    }
    return jsonResponse(404, { error: { code: "not_found", message: "not found" } });
  });

  renderApp(["/projects"]);
  expect(await screen.findByText("Tenant A Secret")).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Project name"), { target: { value: "Bad Slug" } });
  fireEvent.click(screen.getByRole("button", { name: "Create project" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("slug: Invalid slug format");
  expect(alert).toHaveTextContent("Request ID: req_422");

  // Even if logout returns 401, user returns to login and cached Tenant A items do not leak to User B.
  fireEvent.click(screen.getByRole("button", { name: "Log out" }));
  expect(await screen.findByRole("heading", { name: "Sign in to OpenTrace" })).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "userb@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse battery" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

  expect(await screen.findByRole("heading", { name: "No projects yet" })).toBeInTheDocument();
  expect(screen.queryByText("Tenant A Secret")).not.toBeInTheDocument();
});

test("setup 409 offers recovery to login and login preserves deep link while blocking protocol-relative redirects", async () => {
  const session = makeSession();
  let setupRequired = true;

  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const req = input instanceof Request ? input : new Request(String(input), init);
    const url = new URL(req.url, "http://localhost");
    if (url.pathname === "/api/v1/setup/status") {
      return jsonResponse(200, { setup_required: setupRequired, setup_enabled: true });
    }
    if (url.pathname === "/api/v1/setup" && req.method === "POST") {
      setupRequired = false;
      return jsonResponse(409, {
        error: { code: "setup_already_completed", message: "Workspace already exists." },
      });
    }
    if (url.pathname === "/api/v1/auth/me") {
      return jsonResponse(401, { error: { code: "unauthenticated", message: "Auth required" } });
    }
    if (url.pathname === "/api/v1/auth/login" && req.method === "POST") {
      return jsonResponse(200, session);
    }
    if (url.pathname === "/api/v1/projects") {
      return jsonResponse(200, { items: [], next_cursor: null });
    }
    return jsonResponse(404, { error: { code: "not_found", message: "not found" } });
  });

  const setupView = renderApp(["/"]);
  await screen.findByRole("heading", { name: "Initial workspace setup" });
  fireEvent.change(screen.getByLabelText("Bootstrap token"), { target: { value: "boot-token" } });
  fireEvent.change(screen.getByLabelText("Owner email"), { target: { value: "owner@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse battery" } });
  fireEvent.click(screen.getByRole("button", { name: "Create owner & workspace" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Workspace already exists.");
  fireEvent.click(screen.getByRole("button", { name: "Go to sign in" }));
  expect(await screen.findByRole("heading", { name: "Sign in to OpenTrace" })).toBeInTheDocument();
  setupView.unmount();

  // Deep link with query + hash is preserved across login redirect.
  const firstView = renderApp(["/projects?view=all#top"]);
  expect(await screen.findByRole("heading", { name: "Sign in to OpenTrace" })).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "owner@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse battery" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await waitFor(() => {
    expect(screen.getByTestId("location-echo")).toHaveTextContent("/projects?view=all#top");
  });
  firstView.unmount();

  // Protocol-relative //evil.com target is rejected back to /projects.
  renderApp([{ pathname: "/login", state: { from: "//evil.com" } }]);
  expect(await screen.findByRole("heading", { name: "Sign in to OpenTrace" })).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "owner@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse battery" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await waitFor(() => {
    expect(screen.getByTestId("location-echo")).toHaveTextContent("/projects");
  });
});
