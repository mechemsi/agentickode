// Copyright (c) 2026 Mechemsi. All rights reserved.
// Licensed under AGPLv3. See LICENSE file.
// Commercial licensing: info@mechemsi.com

import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { KeyRound, LogOut, Trash2 } from "lucide-react";
import { createApiToken, deleteApiToken, getApiTokens, logout } from "../../api/auth";
import type { ApiToken } from "../../api/auth";
import { useConfirm } from "../shared/ConfirmDialog";
import { useToast } from "../shared/Toast";

export default function ApiTokens() {
  const [tokens, setTokens] = useState<ApiToken[]>([]);
  const [name, setName] = useState("");
  const [created, setCreated] = useState<string | null>(null);
  const confirm = useConfirm();
  const toast = useToast();

  const showError = (e: unknown) => toast.error(e instanceof Error ? e.message : "Something went wrong");
  const load = () => getApiTokens().then(setTokens);

  useEffect(() => {
    getApiTokens().then(setTokens).catch(() => setTokens([]));
  }, []);

  const create = async (event: FormEvent) => {
    event.preventDefault();
    try {
      setCreated((await createApiToken(name)).token);
      setName("");
      await load();
    } catch (e) { showError(e); }
  };

  const remove = async (token: ApiToken) => {
    const ok = await confirm({ title: "Delete API token", message: `Programs using "${token.name}" lose access at once.` });
    if (!ok) return;
    try {
      await deleteApiToken(token.id);
      await load();
    } catch (e) { showError(e); }
  };

  const leave = async () => {
    try {
      await logout();
      window.location.assign("/");
    } catch (e) { showError(e); }
  };

  return (
    <section className="my-8 bg-gray-900 border border-gray-800 rounded-xl p-4 flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-white inline-flex items-center gap-2"><KeyRound className="w-4 h-4" />Access</h2>
        <button onClick={leave} className="px-2 py-1.5 bg-gray-700 hover:bg-gray-600 text-gray-200 rounded-lg text-sm inline-flex items-center gap-1"><LogOut className="w-4 h-4" />Log out</button>
      </div>
      <p className="text-sm text-gray-400">
        Scripts, the command line tool and MCP clients send an API token as <code>Authorization: Bearer TOKEN</code>. A token can do everything you can, except manage tokens.
      </p>
      <form onSubmit={create} className="flex gap-2">
        <input aria-label="Token name" required maxLength={100} placeholder="What it is for" value={name} onChange={(e) => setName(e.target.value)} className="flex-1 bg-gray-800/80 border border-gray-700/60 rounded-lg px-3 py-1.5 text-sm text-white" />
        <button type="submit" className="px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-sm">Create token</button>
      </form>
      {created && (
        <div role="status" className="text-sm text-green-300 bg-green-950/40 border border-green-900 rounded-lg p-3">
          Copy it now, it is not shown again: <code className="break-all select-all text-white">{created}</code>
        </div>
      )}
      <ul className="divide-y divide-gray-800">
        {tokens.map((token) => (
          <li key={token.id} className="py-2 flex items-center justify-between text-sm text-gray-200">
            <span>{token.name} <span className="text-gray-500">since {new Date(token.created_at).toLocaleDateString()}</span></span>
            <button aria-label={`Delete token ${token.name}`} onClick={() => remove(token)} className="p-1 text-gray-400 hover:text-red-400"><Trash2 className="w-4 h-4" /></button>
          </li>
        ))}
      </ul>
    </section>
  );
}
