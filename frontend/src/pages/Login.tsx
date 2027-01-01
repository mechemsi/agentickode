// Copyright (c) 2026 Mechemsi. All rights reserved.
// Licensed under AGPLv3. See LICENSE file.
// Commercial licensing: info@mechemsi.com

import { useState } from "react";
import type { FormEvent } from "react";
import { Cpu } from "lucide-react";
import { login } from "../api/auth";

export default function Login({ onLoggedIn }: { onLoggedIn: () => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await login(password);
      onLoggedIn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Login failed");
      setBusy(false);
    }
  };

  return (
    <main className="min-h-screen flex items-center justify-center px-4">
      <form onSubmit={submit} className="w-full max-w-sm bg-gray-900 border border-gray-800 rounded-xl p-6 flex flex-col gap-4">
        <h1 className="text-lg font-bold text-white inline-flex items-center gap-2">
          <Cpu className="w-5 h-5 text-blue-400" />AgenticKode
        </h1>
        <label className="flex flex-col gap-1">
          <span className="text-sm text-gray-300">Admin password</span>
          <input
            type="password"
            autoComplete="current-password"
            autoFocus
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="bg-gray-800/80 border border-gray-700/60 rounded-lg px-3 py-2 text-sm text-white focus:outline-hidden focus:ring-2 focus:ring-blue-500/40"
          />
        </label>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        <button type="submit" disabled={busy} className="px-3 py-2 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white rounded-lg text-sm focus:outline-hidden focus:ring-2 focus:ring-blue-500/40">
          {busy ? "Logging in…" : "Log in"}
        </button>
        <p className="text-xs text-gray-400">
          First start? The password is in the backend log. Forgotten? Set ADMIN_PASSWORD in .env and
          recreate the backend container.
        </p>
      </form>
    </main>
  );
}
