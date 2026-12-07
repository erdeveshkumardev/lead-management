import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api, apiMessage, isApiError } from '../services/api';
import { AlertCircle, CheckCircle2, Link2, RefreshCw, Lock, Search, Plus, Unlink, ChevronDown, ShieldCheck } from 'lucide-react';

interface MetaConnectPanelProps {
  onChanged: () => void | Promise<void>;
  flash: (type: 'success' | 'error', text: string) => void;
}
type PendingPage = { id: string; name: string; availability?: 'available' | 'connected' | 'unavailable' };
type ConnectedPage = { page_id: string; page_name: string; account_id?: string; account_name?: string; connected_at?: string; status: string; health?: string; health_checked_at?: string };
type Result = { page_id: string; page_name: string; status: string; message?: string };
type MetaStatus = { platform_ready: boolean; connected_pages?: ConnectedPage[]; unfinished_pages?: {page_id: string; page_name: string; state: string}[]; pending_pages?: PendingPage[]; is_enabled: boolean };
const MAX_SELECTION = 10;

const RETURN_REASONS: Record<string, string> = {
  state: 'The sign-in could not be verified (it may have expired, or it was started in another browser). Please try again.',
  denied: 'The Facebook sign-in was cancelled or not every permission was allowed. Please try again and allow all permissions.',
  platform: 'The platform administrator has not finished setting up the Meta app.',
  tenant: 'Your account is not allowed to connect Facebook Pages.',
  meta: 'Meta did not complete the sign-in. Please try again; if it keeps failing, ask the platform administrator to check the Meta app settings.',
  nopages: 'No Facebook Page was found for that Facebook account. Sign in with the account that manages your Page and allow access to it.',
};


export const MetaConnectPanel: React.FC<MetaConnectPanelProps> = ({ onChanged, flash }) => {
  const [status, setStatus] = useState<MetaStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [chosen, setChosen] = useState<string[]>([]);
  const [search, setSearch] = useState('');
  const [connectedSearch, setConnectedSearch] = useState('');
  const [hidePicker, setHidePicker] = useState(false);
  const [confirmDisconnect, setConfirmDisconnect] = useState<string | null>(null);
  const [results, setResults] = useState<Result[]>([]);
  const [error, setError] = useState('');
  const [showHelp, setShowHelp] = useState(false);
  const active = useRef(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await api.getMetaStatus();
      if (isApiError(res)) {
        setError(apiMessage(res, 'The Facebook connection status could not be loaded.'));
        return;
      }
      setStatus(res);
      const available = (res.pending_pages || []).filter((p: PendingPage) => p.availability !== 'unavailable');
      setChosen(current => current.filter(id => available.some((p: PendingPage) => p.id === id)));
    } catch {
      setError('Could not refresh the connection. Please try again.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const result = params.get('meta');
    if (result) {
      if (result === 'error') flash('error', RETURN_REASONS[params.get('reason') || ''] || 'Facebook sign-in could not be completed.');
      params.delete('meta');
      params.delete('reason');
      const rest = params.toString();
      window.history.replaceState(null, '', window.location.pathname + (rest ? '?' + rest : '') + window.location.hash);
    }
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const start = async () => {
    if (active.current) return;
    active.current = true;
    setBusy('start');
    try {
      const res = await api.startMetaConnect();
      if (isApiError(res) || !res.url) {
        flash('error', apiMessage(res, 'The Facebook sign-in could not be started.'));
      } else {
        window.location.href = res.url;
      }
    } catch {
      flash('error', 'Could not open Facebook. Please try again.');
    } finally {
      setBusy('');
      active.current = false;
    }
  };

  const connect = async () => {
    if (active.current || !chosen.length) return;
    active.current = true;
    setBusy('connect');
    setResults([]);
    try {
      const res = await api.selectMetaPages(chosen);
      if (isApiError(res)) {
        flash('error', apiMessage(res, 'Could not connect the selected Pages.'));
      } else {
        const rows: Result[] = Array.isArray(res.results) ? res.results : [];
        setResults(rows);
        setChosen(rows.filter(row => row.status !== 'connected').map(row => row.page_id));
        flash(res.status === 'partial' ? 'error' : 'success', res.message || 'Facebook Pages updated.');
        await onChanged();
      }
      await load();
    } catch {
      flash('error', 'Could not finish connecting Pages. Refresh before retrying.');
    } finally {
      setBusy('');
      active.current = false;
    }
  };

  const disconnect = async (pageId: string) => {
    if (active.current) return;
    active.current = true;
    setBusy(pageId);
    try {
      const res = await api.disconnectMeta(pageId);
      if (isApiError(res)) {
        flash('error', apiMessage(res, 'The Page could not be disconnected.'));
      } else {
        setConfirmDisconnect(null);
        flash(res.warning ? 'error' : 'success', res.message || 'Facebook Page disconnected.');
        await onChanged();
      }
      await load();
    } catch {
      flash('error', 'Could not finish disconnecting the Page. Refresh before retrying.');
    } finally {
      setBusy('');
      active.current = false;
    }
  };

  const checkPage = async (pageId: string) => {
    setBusy('check:' + pageId);
    try {
      const res = await api.checkMetaPage(pageId);
      if (isApiError(res)) flash('error', apiMessage(res, 'Page health check failed.'));
      else {
        const health = res.health;
        flash(health === 'page_access_verified' ? 'success' : 'error', health === 'page_access_verified'
          ? 'Page access verified. Submit a test lead to verify lead retrieval.'
          : health === 'reconnect_required' ? 'Facebook access needs to be renewed. Reconnect this Page.'
          : 'Page access could not be verified. Try again later.');
        await load();
      }
    } catch {
      flash('error', 'Page health check failed. Please retry.');
    } finally {
      setBusy('');
    }
  };

  const pages = status?.pending_pages || [];
  const connected = status?.connected_pages || [];
  const unfinished: {page_id: string; page_name: string; state: string}[] = status?.unfinished_pages || [];
  const groups = new Set(connected.map(page => page.account_id).filter(Boolean));
  const query = search.trim().toLowerCase();
  const visible = pages.filter(page => (page.name + ' ' + page.id).toLowerCase().includes(query));
  const visibleConnected = connected.filter(page => (page.page_name + ' ' + page.page_id + ' ' + (page.account_name || '')).toLowerCase().includes(connectedSearch.trim().toLowerCase()));
  const selectable = visible.filter(page => page.availability !== 'unavailable');
  const toggle = (id: string) => setChosen(prev => prev.includes(id) ? prev.filter(v => v !== id) : prev.length < MAX_SELECTION ? [...prev, id] : prev);
  const disabled = loading || busy !== '';

  return (
    <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white" aria-label="Facebook Page connections" aria-busy={disabled}>
      <div className="bg-gradient-to-br from-slate-950 via-slate-900 to-blue-950 p-4 sm:p-5 text-white">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span className="rounded-2xl bg-white/10 p-2.5"><Link2 className="h-5 w-5 text-blue-200" /></span>
            <div><h3 className="text-sm font-bold sm:text-base">Connected Accounts &amp; Pages</h3><p className="mt-1 text-xs text-slate-300">Capture Facebook and Instagram enquiries in one workspace.</p></div>
          </div>
          <button type="button" onClick={() => void load()} disabled={disabled} className="rounded-xl border border-white/20 p-2 hover:bg-white/10 disabled:opacity-50" aria-label="Refresh connections"><RefreshCw className={'h-4 w-4 ' + (loading ? 'animate-spin' : '')} /></button>
        </div>
        <div className="mt-4 grid grid-cols-2 gap-2">
          <div className="rounded-xl bg-white/10 px-3 py-2"><p className="text-[10px] text-slate-300">Connected Pages</p><p className="mt-1 text-xl font-bold">{status ? connected.length : '—'}</p></div>
          <div className="rounded-xl bg-white/10 px-3 py-2"><p className="text-[10px] text-slate-300">Identified accounts</p><p className="mt-1 text-xl font-bold">{status ? groups.size : '—'}</p></div>
        </div>
      </div>

      <div className="space-y-4 p-4 sm:p-5">
        {error && <div role="alert" className="flex items-center justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800"><span>{error}</span><button type="button" onClick={() => void load()} className="font-bold underline">Retry</button></div>}
        {loading && !status && <p className="text-xs text-slate-500">Loading Facebook connections…</p>}
        {status && !status.is_enabled && connected.length > 0 && <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">Lead imports are paused for this workspace. Enable Meta / Facebook Lead Ads in settings to resume.</div>}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div><h4 className="font-bold text-slate-900">Your Facebook Pages</h4><p className="mt-0.5 text-xs text-slate-500">Manage each Page independently.</p></div>
          <button type="button" onClick={start} disabled={disabled || !status?.platform_ready} className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-3 py-2 font-semibold text-white hover:bg-blue-700 disabled:opacity-50"><Plus className="h-4 w-4" />{busy === 'start' ? 'Opening Facebook…' : connected.length ? 'Add account or Page' : 'Connect with Facebook'}</button>
        </div>
        {status && !status.platform_ready && <p className="rounded-xl bg-amber-50 p-3 text-xs text-amber-900">Facebook sign-in is not available until the platform administrator configures the Meta app. Manual setup is still available below.</p>}
        <button type="button" onClick={() => setShowHelp(!showHelp)} className="flex items-center gap-1 text-xs font-medium text-blue-700"><ChevronDown className={'h-3 w-3 transition-transform ' + (showHelp ? 'rotate-180' : '')} />Connect using another Facebook account</button>
        {showHelp && <p className="rounded-xl bg-slate-50 p-3 text-xs leading-relaxed text-slate-600">Switch to the intended account in Facebook in this same browser, then click Add account or Page. Only Pages that account authorizes will appear. Reconnecting a Page refreshes its authorization; other connected Pages remain unchanged.</p>}

        {connected.length > 0 && <>
          <label className="flex items-center gap-2 rounded-xl border border-slate-200 px-3 py-2"><Search className="h-4 w-4 text-slate-400" /><input aria-label="Search connected Pages" value={connectedSearch} onChange={e => setConnectedSearch(e.target.value)} placeholder="Search connected Pages or accounts" className="min-w-0 flex-1 bg-transparent text-xs outline-none" /></label>
          <div className="grid gap-2">
            {visibleConnected.map(page => <article key={page.page_id} className="rounded-xl border border-slate-200 p-3">
              <div className="flex flex-wrap items-center gap-3">
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-blue-50 font-bold text-blue-700">{page.page_name.slice(0, 1).toUpperCase()}</div>
                <div className="min-w-0 flex-1"><h5 className="break-words font-bold text-slate-900">{page.page_name}</h5><p className="mt-1 break-words text-[11px] text-slate-500">{page.account_name || 'Account identity unavailable'} · ID {page.page_id}</p></div>
                <span title={page.health_checked_at ? `Last health check: ${new Date(page.health_checked_at).toLocaleString()}` : "Access has not been checked yet"} className={'flex items-center gap-1 rounded-full px-2 py-1 text-[10px] font-semibold ' + (page.status === 'reconnect_required' ? 'bg-rose-50 text-rose-700' : page.status === 'paused' || page.health === 'temporary_error' ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-700')}><CheckCircle2 className="h-3 w-3" />{page.status === 'reconnect_required' ? 'Reconnect required' : page.status === 'paused' ? 'Paused' : page.health === 'temporary_error' ? 'Temporary error' : 'Connected'}</span>
              </div>
              <div className="mt-3 flex flex-wrap items-center justify-end gap-2 border-t border-slate-100 pt-3">
                <button type="button" disabled={disabled || page.status === 'paused'} onClick={() => void checkPage(page.page_id)} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"><ShieldCheck className="h-3.5 w-3.5" />{busy === 'check:' + page.page_id ? 'Checking…' : 'Check access'}</button>
                {confirmDisconnect === page.page_id ? <><span className="mr-auto text-xs text-slate-600">Stop future leads from this Page only?</span><button type="button" disabled={disabled} onClick={() => void disconnect(page.page_id)} className="rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-bold text-white disabled:opacity-50">{busy === page.page_id ? 'Disconnecting…' : 'Confirm disconnect'}</button><button type="button" disabled={disabled} onClick={() => setConfirmDisconnect(null)} className="rounded-lg border px-3 py-1.5 text-xs">Cancel</button></> : <><button type="button" disabled={disabled || !status?.platform_ready} onClick={start} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"><RefreshCw className="h-3 w-3" />Reconnect</button><button type="button" disabled={disabled} onClick={() => setConfirmDisconnect(page.page_id)} className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"><Unlink className="h-3 w-3" />Disconnect</button></>}
              </div>
            </article>)}
            {!visibleConnected.length && <p className="py-4 text-center text-xs text-slate-500">No matching connected Pages.</p>}
          </div>
        </>}
        {unfinished.length > 0 && <div className="space-y-2 rounded-xl border border-amber-200 bg-amber-50 p-3"><p className="text-xs font-bold text-amber-900">Interrupted connection operations</p><p className="text-xs text-amber-800">After a temporary interruption, sign in again and select the same Page to recover access. The Page stays reserved to your workspace.</p>{unfinished.map(page => <div key={page.page_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-white p-2"><span className="text-xs font-semibold text-slate-700">{page.page_name}</span><div className="flex gap-2"><button type="button" disabled={disabled || !status?.platform_ready} onClick={start} className="rounded-lg border px-2 py-1 text-xs font-semibold">Recover access</button>{page.state === 'disconnecting' && <button type="button" disabled={disabled} onClick={() => void disconnect(page.page_id)} className="rounded-lg border px-2 py-1 text-xs font-semibold text-rose-700">Retry disconnect</button>}</div></div>)}</div>}
        {status && !connected.length && !pages.length && !unfinished.length && <div className="rounded-xl border border-dashed border-slate-300 p-5 text-center text-xs text-slate-500">No Facebook Pages connected. Connect an account to get started.</div>}

        {pages.length > 0 && !hidePicker && <div className="space-y-3 rounded-2xl border border-blue-200 bg-blue-50/40 p-3 sm:p-4">
          <div className="flex items-start justify-between gap-2"><div><h4 className="font-bold text-slate-900">Choose authorized Pages</h4><p className="mt-1 text-xs text-slate-600">Select up to {MAX_SELECTION} Pages per connection request. Existing connected Pages can be selected to refresh access.</p></div><button type="button" disabled={disabled} onClick={() => { setHidePicker(true); setChosen([]); }} className="text-xs font-semibold text-slate-600">Close</button></div>
          <label className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2"><Search className="h-4 w-4 text-slate-400" /><input aria-label="Search authorized Pages" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search authorized Pages" className="min-w-0 flex-1 bg-transparent text-xs outline-none" /></label>
          <div className="flex justify-between gap-2 text-xs"><button type="button" disabled={disabled || !selectable.length} className="font-semibold text-blue-700 disabled:opacity-50" onClick={() => setChosen(prev => Array.from(new Set([...prev, ...selectable.map(p => p.id)])).slice(0, MAX_SELECTION))}>Select available</button><button type="button" disabled={disabled} className="text-slate-600" onClick={() => setChosen([])}>Clear selection</button></div>
          <div className="max-h-80 space-y-2 overflow-y-auto pr-1">
            {visible.map(page => {
              const locked = page.availability === 'unavailable';
              return <label key={page.id} className={'flex items-center gap-2 rounded-xl border p-3 ' + (locked ? 'cursor-not-allowed bg-slate-100 border-slate-200' : chosen.includes(page.id) ? 'cursor-pointer border-blue-500 bg-white' : 'cursor-pointer border-slate-200 bg-white')}>
                <input type="checkbox" checked={chosen.includes(page.id)} disabled={disabled || locked || (!chosen.includes(page.id) && chosen.length >= MAX_SELECTION)} onChange={() => toggle(page.id)} className="h-4 w-4 shrink-0 accent-blue-600" />
                <span className="min-w-0 flex-1"><span className="block break-words font-bold text-slate-800">{page.name}</span><span className="block text-[10px] text-slate-500">ID {page.id}</span>{locked ? <span className="block text-xs text-rose-700">Connected to another workspace. Disconnect it there first.</span> : page.availability === 'connected' ? <span className="block text-xs text-emerald-700">Already connected — select to refresh access</span> : <span className="block text-xs text-slate-600">Available to connect</span>}</span>
                {locked && <Lock className="h-4 w-4 shrink-0 text-slate-400" />}
              </label>;
            })}
            {!visible.length && <p className="py-3 text-center text-xs text-slate-500">No matching authorized Pages.</p>}
          </div>
          <button type="button" disabled={disabled || !chosen.length} onClick={() => void connect()} className="w-full rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-bold text-white hover:bg-blue-700 disabled:opacity-50">{busy === 'connect' ? 'Connecting Pages…' : 'Connect ' + chosen.length + ' selected Page(s)'}</button>
        </div>}
        {pages.length > 0 && hidePicker && <button type="button" disabled={disabled} onClick={() => setHidePicker(false)} className="rounded-xl border border-blue-200 px-3 py-2 font-semibold text-blue-700">Resume Page selection</button>}
        {results.length > 0 && <div aria-live="polite" className="space-y-1">{results.map(row => <p key={row.page_id} className={'rounded-lg px-3 py-2 text-xs ' + (row.status === 'connected' ? 'bg-emerald-50 text-emerald-800' : 'bg-rose-50 text-rose-800')}><strong>{row.page_name}: </strong>{row.message || 'Connected successfully'}</p>)}</div>}
        <div className="flex items-start gap-2 text-[11px] text-slate-500"><ShieldCheck className="h-4 w-4 shrink-0 text-slate-500" /><span>Page ownership is checked on the server. A Page can belong to only one workspace at a time. Disconnecting a Page does not delete imported leads.</span></div>
      </div>
    </section>
  );
};
