// Copyright (c) 2026 Mechemsi. All rights reserved.
// Licensed under AGPLv3. See LICENSE file.
// Commercial licensing: info@mechemsi.com

/**
 * Call `onLoggedOut` whenever the login check refuses a request.
 *
 * It marks its 401 with WWW-Authenticate; a 401 that a git provider caused has no such header.
 *
 * Wraps `window.fetch`, because many components call it directly and not through
 * `api/client.ts`. Returns a function that puts the original back.
 */
export function watchLogin(onLoggedOut: () => void): () => void {
  const originalFetch = window.fetch;
  window.fetch = async (...args) => {
    const response = await originalFetch(...args);
    if (response.status === 401 && response.headers.has("WWW-Authenticate")) onLoggedOut();
    return response;
  };
  return () => {
    window.fetch = originalFetch;
  };
}
