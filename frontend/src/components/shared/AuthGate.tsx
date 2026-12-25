// Copyright (c) 2026 Mechemsi. All rights reserved.
// Licensed under AGPLv3. See LICENSE file.
// Commercial licensing: info@mechemsi.com

import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { getAuthStatus } from "../../api/auth";
import type { AuthStatus } from "../../api/auth";
import Login from "../../pages/Login";
import { watchLogin } from "../../utils/watchLogin";

/** Shows the login page until the backend accepts this browser. */
export default function AuthGate({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const [error, setError] = useState("");

  const refresh = useCallback(() => {
    getAuthStatus()
      .then((s) => { setStatus(s); setError(""); })
      .catch((e) => setError(e instanceof Error ? e.message : "The backend does not answer"));
  }, []);

  useEffect(() => {
    refresh();
    return watchLogin(() => setStatus({ logged_in: false, auth_disabled: false }));
  }, [refresh]);

  if (!status) {
    if (!error) return null;
    return (
      <main className="min-h-screen flex flex-col items-center justify-center gap-3 text-gray-300">
        <p role="alert">Cannot reach the backend ({error}).</p>
        <button onClick={refresh} className="px-3 py-1.5 bg-gray-700 hover:bg-gray-600 rounded-lg text-sm">Try again</button>
      </main>
    );
  }
  if (!status.logged_in) return <Login onLoggedIn={refresh} />;
  return (
    <>
      {status.auth_disabled && (
        <p role="status" className="bg-yellow-900/60 text-yellow-100 text-sm text-center px-4 py-1.5">
          The login is switched off (AUTH_DISABLED). Anyone who can open this page can run commands on your servers.
        </p>
      )}
      {children}
    </>
  );
}
