// Copyright (c) 2026 Mechemsi. All rights reserved.
// Licensed under AGPLv3. See LICENSE file.
// Commercial licensing: info@mechemsi.com

import { get, httpDelete, post, postEmpty } from "./client";

export interface AuthStatus {
  logged_in: boolean;
  auth_disabled: boolean;
}

export interface ApiToken {
  id: number;
  name: string;
  created_at: string;
}

export const getAuthStatus = (): Promise<AuthStatus> => get("/auth/status");
export const login = (password: string): Promise<void> => postEmpty("/auth/login", { password });
export const logout = (): Promise<void> => postEmpty("/auth/logout");

export const getApiTokens = (): Promise<ApiToken[]> => get("/auth/tokens");
export const createApiToken = (name: string): Promise<ApiToken & { token: string }> =>
  post("/auth/tokens", { name });
export const deleteApiToken = (id: number): Promise<void> => httpDelete(`/auth/tokens/${id}`);
