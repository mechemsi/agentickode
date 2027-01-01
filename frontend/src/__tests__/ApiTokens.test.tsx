// Copyright (c) 2026 Mechemsi. All rights reserved.
// Licensed under AGPLv3. See LICENSE file.
// Commercial licensing: info@mechemsi.com

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as auth from "../api/auth";
import ApiTokens from "../components/settings/ApiTokens";
import { ConfirmProvider } from "../components/shared/ConfirmDialog";
import { ToastProvider } from "../components/shared/Toast";

vi.mock("../api/auth");

const ci = { id: 3, name: "ci", created_at: "2026-12-25T10:00:00Z" };

beforeEach(() => {
  vi.resetAllMocks();
});

const show = () =>
  render(<ConfirmProvider><ToastProvider><ApiTokens /></ToastProvider></ConfirmProvider>);

describe("ApiTokens", () => {
  it("shows a new token once", async () => {
    vi.mocked(auth.getApiTokens).mockResolvedValueOnce([]).mockResolvedValue([ci]);
    vi.mocked(auth.createApiToken).mockResolvedValue({ ...ci, token: "secret-value" });
    show();
    await userEvent.type(screen.getByLabelText("Token name"), "ci");
    await userEvent.click(screen.getByRole("button", { name: "Create token" }));
    expect(await screen.findByText("secret-value")).toBeInTheDocument();
    expect(auth.createApiToken).toHaveBeenCalledWith("ci");
    expect(await screen.findByRole("button", { name: "Delete token ci" })).toBeInTheDocument();
  });

  it("deletes a token only after a confirmation", async () => {
    vi.mocked(auth.getApiTokens).mockResolvedValue([ci]);
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Delete token ci" }));
    expect(auth.deleteApiToken).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: /confirm|delete$/i }));
    await waitFor(() => expect(auth.deleteApiToken).toHaveBeenCalledWith(3));
  });
});
