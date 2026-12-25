// Copyright (c) 2026 Mechemsi. All rights reserved.
// Licensed under AGPLv3. See LICENSE file.
// Commercial licensing: info@mechemsi.com

import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AuthGate from "../components/shared/AuthGate";

const realFetch = window.fetch;
const backend = vi.fn();

const json = (body: unknown, status = 200, headers = {}) =>
  new Response(status === 204 ? null : JSON.stringify(body), { status, headers });

beforeEach(() => {
  backend.mockReset();
  window.fetch = backend;
});
afterEach(() => {
  window.fetch = realFetch;
});

const show = () => render(<AuthGate><p>the app</p></AuthGate>);

describe("AuthGate", () => {
  it("shows the app to someone logged in", async () => {
    backend.mockResolvedValue(json({ logged_in: true, auth_disabled: false }));
    show();
    expect(await screen.findByText("the app")).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("asks for the password, shows a refusal, then lets in", async () => {
    const user = userEvent.setup();
    backend.mockResolvedValueOnce(json({ logged_in: false, auth_disabled: false }));
    show();
    const field = await screen.findByLabelText("Admin password");
    expect(screen.queryByText("the app")).not.toBeInTheDocument();

    backend.mockResolvedValueOnce(json({ detail: "Wrong password." }, 403));
    await user.type(field, "guess");
    await user.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Wrong password.");

    backend.mockResolvedValueOnce(json(null, 204));
    backend.mockResolvedValueOnce(json({ logged_in: true, auth_disabled: false }));
    await user.click(screen.getByRole("button", { name: "Log in" }));
    expect(await screen.findByText("the app")).toBeInTheDocument();
  });

  it("goes back to the login only when the login check refuses", async () => {
    backend.mockResolvedValueOnce(json({ logged_in: true, auth_disabled: false }));
    show();
    await screen.findByText("the app");

    backend.mockResolvedValueOnce(json({ detail: "Bad git token" }, 401));
    await act(async () => { await window.fetch("/api/projects"); });
    expect(screen.getByText("the app")).toBeInTheDocument();

    backend.mockResolvedValueOnce(json({}, 401, { "WWW-Authenticate": "Bearer" }));
    await act(async () => { await window.fetch("/api/projects"); });
    expect(await screen.findByLabelText("Admin password")).toBeInTheDocument();
  });

  it("warns when the login is switched off", async () => {
    backend.mockResolvedValue(json({ logged_in: true, auth_disabled: true }));
    show();
    expect(await screen.findByRole("status")).toHaveTextContent("AUTH_DISABLED");
    expect(screen.getByText("the app")).toBeInTheDocument();
  });

  it("offers another try when the backend does not answer", async () => {
    backend.mockRejectedValueOnce(new Error("offline"));
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("offline");
    backend.mockResolvedValueOnce(json({ logged_in: true, auth_disabled: false }));
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("the app")).toBeInTheDocument();
  });
});
