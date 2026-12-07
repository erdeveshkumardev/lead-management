import React, { useCallback, useEffect, useState } from 'react';
import { api, apiMessage, isApiError } from '../services/api';
import { AlertCircle, CheckCircle2, Link2, RefreshCw, Lock, Search } from 'lucide-react';

interface MetaConnectPanelProps {
  /** Called after a Page was connected or disconnected, so the settings screen can show the new state. */
  onChanged: () => void | Promise<void>;
  flash: (type: 'success' | 'error', text: string) => void;
}

// Facebook sends the person back to the application with "?meta=...&reason=..." (fixed codes, never free text).
const RETURN_REASONS: Record<string, string> = {
  state: 'The sign-in could not be verified (it may have expired, or it was started in another browser). Please try again.',
  denied: 'The Facebook sign-in was cancelled or not every permission was allowed. Please try again and allow all permissions.',
  platform: 'The platform administrator has not finished setting up the Meta app.',
  tenant: 'Your account is not allowed to connect Facebook Pages.',
  meta: 'Meta did not complete the sign-in. Please try again; if it keeps failing, ask the platform administrator to check the Meta app settings.',
  nopages: 'No Facebook Page was found for that Facebook account. Sign in with the account that manages your Page and allow access to it.',
};

export const MetaConnectPanel: React.FC<MetaConnectPanelProps> = ({ onChanged, flash }) => {
  const [status, setStatus] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<'' | 'start' | 'select' | 'disconnect'>('');
  const [chosen, setChosen] = useState('');
  const [search, setSearch] = useState('');
  const [hidePicker, setHidePicker] = useState(false);
  const [confirmDisconnect, setConfirmDisconnect] = useState(false);

  const load = useCallback(async () => {
    const res = await api.getMetaStatus();
    if (isApiError(res)) {
      flash('error', apiMessage(res, 'The Facebook connection status could not be loaded.'));
    } else {
      setStatus(res);
      const available = Array.isArray(res.pending_pages) ? res.pending_pages.filter((p: any) => p.availability !== 'unavailable') : [];
      setChosen((current) => available.some((p: any) => String(p.id) === current) ? current : String(available[0]?.id || ''));
    }
    setLoading(false);
  }, [flash]);

  useEffect(() => {
    // back from Facebook: tell the person how it went, then remove the codes from the address bar
    const params = new URLSearchParams(window.location.search);
    const result = params.get('meta');
    if (result) {
      if (result === 'error') flash('error', RETURN_REASONS[params.get('reason') || ''] || 'The Facebook sign-in could not be completed. Please try again.');
      params.delete('meta');
      params.delete('reason');
      const rest = params.toString();
      window.history.replaceState(null, '', window.location.pathname + (rest ? `?${rest}` : '') + window.location.hash);
    }
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const start = async () => {
    setBusy('start');
    const res = await api.startMetaConnect();
    if (isApiError(res) || !res.url) {
      setBusy('');
      flash('error', apiMessage(res, 'The Facebook sign-in could not be started.'));
      return;
    }
    window.location.href = res.url; // leaves the application for Facebook; Facebook sends the person back afterwards
  };

  const select = async () => {
    if (!chosen) return;
    setBusy('select');
    const res = await api.selectMetaPage(chosen);
    setBusy('');
    if (isApiError(res)) {
      flash('error', apiMessage(res, 'The Page could not be connected.'));
      await load();
      return;
    }
    flash('success', res.message || 'Facebook Page connected.');
    setHidePicker(false);
    await load();
    await onChanged();
  };

  const disconnect = async () => {
    setBusy('disconnect');
    const res = await api.disconnectMeta();
    setBusy('');
    setConfirmDisconnect(false);
    if (isApiError(res)) {
      flash('error', apiMessage(res, 'The Page could not be disconnected.'));
      return;
    }
    flash('success', res.message || 'Facebook Page disconnected.');
    await load();
    await onChanged();
  };

  const pages: Array<{ id: string; name: string; availability?: 'available' | 'connected' | 'unavailable' }> = Array.isArray(status?.pending_pages) ? status.pending_pages : [];
  const showPicker = pages.length > 0 && !hidePicker;

  return (
    <div className="rounded-2xl border border-blue-200 bg-blue-50/40 p-4 space-y-3">
      <div>
        <p className="font-bold text-sm text-blue-950">Connect with Facebook (recommended)</p>
        <p className="text-[11px] text-slate-500">
          Sign in with the Facebook account that manages your Page. Leads from your Facebook and Instagram lead forms then arrive here
          automatically. There is nothing to copy or paste.
        </p>
      </div>

      {loading && (
        <p className="text-[11px] text-slate-400 flex items-center gap-1.5">
          <RefreshCw className="h-3 w-3 animate-spin" /> Checking the connection...
        </p>
      )}

      {!loading && status && showPicker && (
        <div className="space-y-2">
          <p className="text-[11px] font-bold text-slate-700">Choose the Page whose leads should come to this company:</p>
          <label className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2">
            <Search className="h-4 w-4 text-slate-400" />
            <input aria-label="Search Facebook Pages" placeholder="Search Pages..." value={search} onChange={e => setSearch(e.target.value)} className="min-w-0 flex-1 bg-transparent text-sm outline-none" />
          </label>
          <div className="space-y-1.5 max-h-72 overflow-y-auto">
            {pages.filter(page => `${page.name} ${page.id}`.toLowerCase().includes(search.toLowerCase())).map((page) => (
              <label key={page.id} className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs ${page.availability === 'unavailable' ? 'cursor-not-allowed border-slate-200 bg-slate-100' : chosen === page.id ? 'cursor-pointer border-blue-500 bg-white' : 'cursor-pointer border-slate-200 bg-white/60'}`}>
                <input type="radio" name="meta-page" disabled={page.availability === 'unavailable' || busy !== ''} checked={chosen === page.id} onChange={() => setChosen(page.id)} />
                <span className="min-w-0 flex-1">
                  <span className="block font-semibold text-slate-800 break-words">{page.name}</span>
                  <span className="block text-[10px] text-slate-500 font-mono">ID {page.id}</span>
                  {page.availability === 'unavailable' && <span className="block text-rose-700">Connected to another workspace. Disconnect it there first.</span>}
                  {page.availability === 'connected' && <span className="block text-emerald-700">Connected to your workspace</span>}
                </span>
                {page.availability === 'unavailable' && <Lock className="h-4 w-4 shrink-0 text-slate-400" />}
              </label>
            ))}
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={select} disabled={!chosen || busy !== ''} className="px-3 py-1.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white font-bold text-xs disabled:opacity-50">
              {busy === 'select' ? 'Connecting...' : 'Use this Page'}
            </button>
            <button type="button" onClick={() => setHidePicker(true)} disabled={busy !== ''} className="px-3 py-1.5 rounded-xl border border-slate-200 bg-white text-slate-600 font-bold text-xs">
              Cancel
            </button>
          </div>
        </div>
      )}

      {!loading && status && !showPicker && status.connected && (
        <div className="space-y-2">
          <div className="flex items-start gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-2.5 text-xs text-emerald-900">
            <CheckCircle2 className="h-4 w-4 text-emerald-600 flex-shrink-0 mt-0.5" />
            <div>
              <p className="font-bold">Connected: {status.page_name || 'Facebook Page'}</p>
              <p className="text-[10px] text-emerald-800/80 font-mono">Page ID {status.page_id}</p>
            </div>
          </div>
          {confirmDisconnect ? (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-slate-600">Stop receiving leads from this Page?</span>
              <button type="button" onClick={disconnect} disabled={busy !== ''} className="px-3 py-1.5 rounded-xl bg-rose-600 hover:bg-rose-700 text-white font-bold disabled:opacity-50">
                {busy === 'disconnect' ? 'Disconnecting...' : 'Yes, disconnect'}
              </button>
              <button type="button" onClick={() => setConfirmDisconnect(false)} className="px-3 py-1.5 rounded-xl border border-slate-200 bg-white text-slate-600 font-bold">
                Keep it
              </button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" onClick={start} disabled={busy !== '' || !status.platform_ready} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-blue-300 bg-white text-blue-700 font-bold text-xs disabled:opacity-50">
                <Link2 className="h-3.5 w-3.5" />
                {busy === 'start' ? 'Opening Facebook...' : 'Connect a different Page'}
              </button>
              <button type="button" onClick={() => setConfirmDisconnect(true)} className="px-3 py-1.5 rounded-xl text-rose-600 hover:text-rose-800 font-bold text-xs">
                Disconnect
              </button>
            </div>
          )}
        </div>
      )}

      {!loading && status && !showPicker && !status.connected && (
        status.platform_ready ? (
          <div className="space-y-2">
            <button type="button" onClick={start} disabled={busy !== ''} className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white font-bold text-xs shadow-sm disabled:opacity-50">
              <Link2 className="h-4 w-4" />
              {busy === 'start' ? 'Opening Facebook...' : 'Connect with Facebook'}
            </button>
            <p className="text-[10px] text-slate-500">
              Facebook will ask you to allow: {Array.isArray(status.permissions) ? status.permissions.join(', ') : 'access to your Pages and leads'}.
              Allow all of them, otherwise leads cannot be read.
            </p>
          </div>
        ) : (
          <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-2.5 text-[11px] text-amber-900">
            <AlertCircle className="h-4 w-4 text-amber-600 flex-shrink-0 mt-0.5" />
            <span>
              Facebook sign-in is not available yet: the platform administrator must first enter the Meta app details (Meta App in the
              platform menu). Until then you can use the manual set-up below with your own Meta app.
            </span>
          </div>
        )
      )}
    </div>
  );
};
