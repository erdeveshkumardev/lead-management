import React, { useCallback, useEffect, useState } from 'react';
import { api, apiMessage, isApiError } from '../../services/api';
import { ConfirmModal } from '../../components/ConfirmModal';
import { SecretInput } from '../../components/SecretInput';
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  Database,
  Eye,
  Link2,
  RefreshCw,
  Save,
  Send,
  ShieldCheck,
  X,
} from 'lucide-react';

const inputClass =
  'w-full border border-slate-200 rounded-xl px-3 py-2 text-slate-800 text-xs focus:outline-none focus:ring-1 focus:ring-indigo-500';

const DIST_BADGES: Record<string, string> = {
  pending: 'bg-amber-50 text-amber-700 border-amber-200',
  distributed: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  auto_distributed: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  duplicate: 'bg-blue-50 text-blue-700 border-blue-200',
  failed: 'bg-rose-50 text-rose-700 border-rose-200',
};

const GRAPH_BADGES: Record<string, string> = {
  fetched: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  skipped_no_token: 'bg-slate-100 text-slate-600 border-slate-200',
  not_fetched: 'bg-amber-50 text-amber-700 border-amber-200',
  failed: 'bg-rose-50 text-rose-700 border-rose-200',
  not_applicable: 'bg-slate-100 text-slate-500 border-slate-200',
};

const formatDateTime = (iso?: string | null) => {
  if (!iso) return '—';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
};

/**
 * Platform administrator:
 * 1) Configure the ONE Meta developer app + optional System Access Token.
 * 2) Inspect Super-Admin `facebook_raw_data` webhook captures and distribute them to companies by page_id.
 */
export const MetaPlatformPortal: React.FC = () => {
  const [tab, setTab] = useState<'setup' | 'raw'>('setup');
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [appId, setAppId] = useState('');
  const [appSecret, setAppSecret] = useState('');
  const [systemToken, setSystemToken] = useState('');
  const [loginConfigId, setLoginConfigId] = useState('');
  const [version, setVersion] = useState('v25.0');
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [confirmRotate, setConfirmRotate] = useState(false);
  const [copied, setCopied] = useState('');
  const [notice, setNotice] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  // Raw webhook data state
  const [rawLoading, setRawLoading] = useState(false);
  const [rawData, setRawData] = useState<{ total: number; items: any[]; summary: Record<string, number>; pages: any[] }>({
    total: 0,
    items: [],
    summary: { total: 0, pending: 0, distributed: 0, failed: 0, fetched: 0 },
    pages: [],
  });
  const [companies, setCompanies] = useState<any[]>([]);
  const [statusFilter, setStatusFilter] = useState('');
  const [pageFilter, setPageFilter] = useState('');
  const [searchFilter, setSearchFilter] = useState('');
  const [distPageId, setDistPageId] = useState('');
  const [distTenantId, setDistTenantId] = useState('');
  const [distAutoAssign, setDistAutoAssign] = useState(false);
  const [distributing, setDistributing] = useState(false);
  const [fetchingId, setFetchingId] = useState<string | null>(null);
  const [inspectRecord, setInspectRecord] = useState<any | null>(null);

  const flash = (type: 'success' | 'error', text: string) => {
    setNotice({ type, text });
    if (type === 'success') window.setTimeout(() => setNotice((current) => (current?.text === text ? null : current)), 6000);
  };

  const apply = (res: any) => {
    setData(res);
    setAppId(res.app_id || '');
    setAppSecret(res.app_secret || '');
    setSystemToken(res.system_access_token || '');
    setLoginConfigId(res.login_config_id || '');
    setVersion(res.graph_version || 'v25.0');
  };

  const loadRaw = useCallback(async (opts?: { status?: string; pageId?: string; search?: string }) => {
    setRawLoading(true);
    const res = await api.getFacebookRawData({
      status: (opts?.status ?? statusFilter) || undefined,
      page_id: (opts?.pageId ?? pageFilter) || undefined,
      search: (opts?.search ?? searchFilter).trim() || undefined,
      limit: 50,
    });
    setRawLoading(false);
    setRawData(res);
    setDistPageId((prev) => {
      if (prev) return prev;
      const firstPending = (res.pages || []).find((p: any) => (p.pending || 0) > 0 || (p.failed || 0) > 0);
      return firstPending?.page_id || res.pages?.[0]?.page_id || '';
    });
  }, [statusFilter, pageFilter, searchFilter]);

  const load = useCallback(async () => {
    const [metaRes, compRes] = await Promise.all([api.getMetaPlatform(), api.getSuperAdminCompanies()]);
    if (isApiError(metaRes)) flash('error', apiMessage(metaRes, 'The Meta settings could not be loaded.'));
    else apply(metaRes);
    setCompanies(Array.isArray(compRes) ? compRes : []);
    setLoading(false);
  }, []);

  useEffect(() => {
    load();
    loadRaw();
  }, [load, loadRaw]);

  const copy = async (text: string, key: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(key);
      window.setTimeout(() => setCopied(''), 2000);
    } catch {
      flash('error', 'Copy is not available in this browser. Select the text and copy it by hand.');
    }
  };

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    const res = await api.saveMetaPlatform({
      app_id: appId.trim(),
      app_secret: appSecret,
      system_access_token: systemToken,
      login_config_id: loginConfigId.trim(),
      graph_version: version.trim(),
    });
    setSaving(false);
    if (isApiError(res)) {
      flash('error', apiMessage(res, 'The Meta settings could not be saved.'));
      return;
    }
    apply(res);
    flash('success', 'Saved. Secrets are stored encrypted. Now press "Test with Meta".');
  };

  const test = async () => {
    setTesting(true);
    const res = await api.testMetaPlatform();
    setTesting(false);
    if (isApiError(res)) flash('error', apiMessage(res, 'Meta did not accept these details.'));
    else flash('success', res.message || 'Meta accepted the App ID and App Secret.');
  };

  const rotate = async () => {
    setRotating(true);
    const res = await api.regenerateMetaVerifyToken();
    setRotating(false);
    setConfirmRotate(false);
    if (isApiError(res)) {
      flash('error', apiMessage(res, 'The verify token could not be regenerated.'));
      return;
    }
    apply(res);
    flash('success', 'New verify token created. Paste it into the Webhooks screen of your Meta app and save it there.');
  };

  const handleFetchGraph = async (rawId: string) => {
    setFetchingId(rawId);
    const res = await api.fetchFacebookRawGraph(rawId);
    setFetchingId(null);
    if (isApiError(res)) {
      flash('error', apiMessage(res, 'Graph API fetch failed.'));
      return;
    }
    flash(res.fetched ? 'success' : 'error', res.message || 'Graph API fetch completed.');
    await loadRaw();
    if (inspectRecord?.id === rawId && res.item) setInspectRecord(res.item);
  };

  const handleDistribute = async (opts: { pageId?: string; rawIds?: string[] }) => {
    if (!distTenantId) {
      flash('error', 'Please select a target Company first before distributing.');
      return;
    }
    setDistributing(true);
    const res = await api.distributeFacebookRaw({
      tenant_id: distTenantId,
      page_id: opts.pageId,
      raw_ids: opts.rawIds,
      auto_assign: distAutoAssign,
      include_failed: true,
    });
    setDistributing(false);
    if (isApiError(res)) {
      flash('error', apiMessage(res, 'Distribution failed.'));
      return;
    }
    flash(res.failed > 0 && res.created === 0 && res.duplicates === 0 ? 'error' : 'success', res.message || 'Distributed.');
    await loadRaw();
  };

  const readOnlyBox = (label: string, value: string, key: string, hint: string) => (
    <div>
      <label className="font-semibold text-slate-700 text-xs block mb-1">{label}</label>
      <div className="relative">
        <input
          type="text"
          readOnly
          value={value}
          className="w-full border border-blue-200 rounded-xl pl-3 pr-24 py-2 bg-blue-50/40 text-blue-950 font-mono text-[11px] select-all font-semibold"
        />
        <button
          type="button"
          onClick={() => copy(value, key)}
          className="absolute right-1.5 top-1 px-2.5 py-1 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-bold text-[10px] inline-flex items-center gap-1"
        >
          <Copy className="h-3 w-3" />
          {copied === key ? 'Copied!' : 'Copy'}
        </button>
      </div>
      <p className="text-[10px] text-slate-500 mt-1">{hint}</p>
    </div>
  );

  if (loading) {
    return (
      <div className="p-8 text-xs text-slate-400 flex items-center gap-2">
        <RefreshCw className="h-4 w-4 animate-spin" /> Loading Meta settings...
      </div>
    );
  }

  return (
    <div className="space-y-5 max-w-6xl">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => setTab('setup')}
          className={`px-4 py-2 rounded-xl text-xs font-bold inline-flex items-center gap-2 border transition ${
            tab === 'setup'
              ? 'bg-indigo-600 text-white border-indigo-600 shadow-sm'
              : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
          }`}
        >
          <Link2 className="h-4 w-4" /> App Settings &amp; Webhook URLs
        </button>
        <button
          type="button"
          onClick={() => {
            setTab('raw');
            loadRaw();
          }}
          className={`px-4 py-2 rounded-xl text-xs font-bold inline-flex items-center gap-2 border transition ${
            tab === 'raw'
              ? 'bg-indigo-600 text-white border-indigo-600 shadow-sm'
              : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
          }`}
        >
          <Database className="h-4 w-4" /> Facebook Raw Data (`facebook_raw_data`)
          <span
            className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
              tab === 'raw' ? 'bg-white/20 text-white' : 'bg-amber-100 text-amber-800'
            }`}
          >
            {rawData.summary?.pending ?? 0} pending
          </span>
        </button>
      </div>

      {notice && (
        <div
          role="alert"
          className={`p-3.5 rounded-2xl text-xs flex items-center gap-2 border shadow-sm ${
            notice.type === 'error'
              ? 'bg-rose-50 border-rose-200 text-rose-700'
              : 'bg-emerald-50 border-emerald-200 text-emerald-800'
          }`}
        >
          {notice.type === 'error' ? (
            <AlertCircle className="h-5 w-5 flex-shrink-0" />
          ) : (
            <CheckCircle2 className="h-5 w-5 text-emerald-600 flex-shrink-0" />
          )}
          <span className="font-bold flex-1">{notice.text}</span>
          <button type="button" onClick={() => setNotice(null)} className="font-bold opacity-70 hover:opacity-100">
            Dismiss
          </button>
        </div>
      )}

      {tab === 'setup' && (
        <div className="space-y-5 max-w-4xl">
          <div className="bg-white rounded-3xl p-6 border border-slate-200/80 shadow-sm space-y-4">
            <div className="flex items-center justify-between gap-3 pb-3 border-b border-slate-100">
              <div className="flex items-center gap-3">
                <div className="h-9 w-9 rounded-xl bg-blue-50 text-blue-600 border border-blue-200 flex items-center justify-center">
                  <Link2 className="h-5 w-5" />
                </div>
                <div>
                  <h3 className="font-bold text-sm text-slate-900">Meta (Facebook / Instagram) app</h3>
                  <p className="text-[11px] text-slate-400">
                    One app for the whole platform. All webhook payloads are also logged into `facebook_raw_data`.
                  </p>
                </div>
              </div>
              <span
                className={`text-[10px] font-bold px-2.5 py-1 rounded-full border ${
                  data?.configured
                    ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                    : 'bg-amber-50 text-amber-700 border-amber-200'
                }`}
              >
                {data?.configured ? 'Configured' : 'Not configured'}
              </span>
            </div>

            <form onSubmit={save} className="space-y-4 text-xs">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="font-semibold text-slate-700 block mb-1">App ID</label>
                  <input
                    type="text"
                    inputMode="numeric"
                    value={appId}
                    onChange={(e) => setAppId(e.target.value)}
                    placeholder="e.g. 123456789012345"
                    className={inputClass}
                  />
                  <p className="text-[10px] text-slate-400 mt-1">Meta for Developers, your app, App settings, Basic.</p>
                </div>
                <div>
                  <label className="font-semibold text-slate-700 block mb-1">App Secret</label>
                  <SecretInput value={appSecret} onChange={setAppSecret} placeholder="From the same Basic screen (Show)" />
                  <p className="text-[10px] text-slate-400 mt-1">
                    Stored encrypted. It also checks the signature of every notification Meta sends.
                  </p>
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="font-semibold text-slate-700 block mb-1">Graph API version</label>
                  <input type="text" value={version} onChange={(e) => setVersion(e.target.value)} placeholder="v25.0" className={inputClass} />
                  <p className="text-[10px] text-slate-400 mt-1">Meta retires old versions after about two years (v25.0 works until 2028).</p>
                </div>
                <div>
                  <label className="font-semibold text-slate-700 block mb-1">
                    System / Page Access Token <span className="text-slate-400 font-normal">(optional, Super Admin)</span>
                  </label>
                  <SecretInput
                    value={systemToken}
                    onChange={setSystemToken}
                    placeholder="EAAB... (to auto-fetch lead details without a company connected)"
                  />
                  <p className="text-[10px] text-slate-400 mt-1">
                    Stored encrypted. Lets Super Admin fetch name/phone/email from Graph API into `facebook_raw_data` before distributing.
                  </p>
                </div>
              </div>
              <div className="sm:w-1/2">
                <label className="font-semibold text-slate-700 block mb-1">
                  Facebook Login Configuration ID <span className="text-slate-400 font-normal">(config_id)</span>
                </label>
                <input
                  type="text"
                  inputMode="numeric"
                  value={loginConfigId}
                  onChange={(e) => setLoginConfigId(e.target.value)}
                  placeholder="e.g. 2718411095276150 (from Facebook Login for Business)"
                  className={inputClass}
                />
                <p className="text-[10px] text-slate-400 mt-1">
                  When set, "Connect with Facebook" sends `config_id` + `override_default_response_type=true` instead of inline scopes.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  disabled={saving}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-bold disabled:opacity-50"
                >
                  <Save className="h-4 w-4" /> {saving ? 'Saving...' : 'Save'}
                </button>
                <button
                  type="button"
                  onClick={test}
                  disabled={testing || !data?.configured}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl border border-slate-200 bg-white text-slate-700 font-bold disabled:opacity-50"
                >
                  <ShieldCheck className="h-4 w-4" /> {testing ? 'Testing...' : 'Test with Meta'}
                </button>
              </div>
            </form>
          </div>

          <div className="bg-white rounded-3xl p-6 border border-slate-200/80 shadow-sm space-y-4">
            <div>
              <h3 className="font-bold text-sm text-slate-900">Addresses to enter in your Meta app</h3>
              <p className="text-[11px] text-slate-400">These are fixed for the whole platform. Copy each one into the place named under it.</p>
            </div>
            {readOnlyBox(
              '1. Webhook Callback URL',
              data?.webhook_url || '',
              'webhook',
              'Meta app, Webhooks, choose "Page", Callback URL. Then subscribe to the field "leadgen".',
            )}
            {readOnlyBox('2. Webhook Verify token', data?.verify_token || '', 'verify', 'Same Webhooks screen, "Verify token".')}
            <div className="-mt-2">
              <button
                type="button"
                onClick={() => setConfirmRotate(true)}
                className="text-[10px] text-rose-600 hover:text-rose-800 font-semibold"
              >
                Regenerate verify token
              </button>
            </div>
            {readOnlyBox(
              '3. Valid OAuth Redirect URI',
              data?.redirect_uri || '',
              'redirect',
              'Meta app, Facebook Login for Business (or Facebook Login), Settings, "Valid OAuth Redirect URIs".',
            )}
            <div>
              <p className="font-semibold text-slate-700 text-xs mb-1">Permissions the app must have (App Review)</p>
              <div className="flex flex-wrap gap-1.5">
                {(data?.permissions || []).map((permission: string) => (
                  <span key={permission} className="text-[10px] font-mono font-bold bg-slate-100 text-slate-700 px-2 py-1 rounded-lg">
                    {permission}
                  </span>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {tab === 'raw' && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
            {[
              { label: 'Total Raw Events', value: rawData.summary?.total ?? 0, tone: 'text-slate-900' },
              { label: 'Pending Distribution', value: rawData.summary?.pending ?? 0, tone: 'text-amber-700' },
              { label: 'Distributed', value: rawData.summary?.distributed ?? 0, tone: 'text-emerald-700' },
              { label: 'Graph Fetched', value: rawData.summary?.fetched ?? 0, tone: 'text-indigo-700' },
              { label: 'Failed', value: rawData.summary?.failed ?? 0, tone: 'text-rose-700' },
            ].map((card) => (
              <div key={card.label} className="bg-white rounded-2xl p-4 border border-slate-200/80 shadow-sm">
                <p className="text-[10px] font-semibold text-slate-500 uppercase tracking-wide">{card.label}</p>
                <p className={`text-xl font-extrabold mt-1 ${card.tone}`}>{card.value}</p>
              </div>
            ))}
          </div>

          <div className="bg-white rounded-3xl p-5 border border-slate-200/80 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="font-bold text-sm text-slate-900">Page-Wise Distribution to Company</h3>
                <p className="text-[11px] text-slate-400">
                  Pick a Facebook Page ID captured in `facebook_raw_data` and distribute its pending leads into any Company.
                </p>
              </div>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-end text-xs">
              <div>
                <label className="font-semibold text-slate-700 block mb-1">Facebook Page ID</label>
                <select value={distPageId} onChange={(e) => setDistPageId(e.target.value)} className={inputClass}>
                  <option value="">-- Select Page ID --</option>
                  {(rawData.pages || []).map((p: any) => (
                    <option key={p.page_id} value={p.page_id}>
                      {p.page_id} ({p.pending} pending / {p.total} total)
                      {p.connected_company_name ? ` — ${p.connected_company_name}` : ''}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="font-semibold text-slate-700 block mb-1">Target Company</label>
                <select value={distTenantId} onChange={(e) => setDistTenantId(e.target.value)} className={inputClass}>
                  <option value="">-- Select Company --</option>
                  {companies
                    .filter((c) => (c.status || '').toUpperCase() !== 'SUSPENDED')
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.company_name} ({c.status})
                      </option>
                    ))}
                </select>
              </div>
              <label className="flex items-center gap-2 text-xs text-slate-700 font-medium pb-2">
                <input
                  type="checkbox"
                  checked={distAutoAssign}
                  onChange={(e) => setDistAutoAssign(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
                Auto-assign via Round-Robin
              </label>
              <button
                type="button"
                disabled={distributing || !distPageId || !distTenantId}
                onClick={() => handleDistribute({ pageId: distPageId })}
                className="inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-bold disabled:opacity-50"
              >
                <Send className="h-4 w-4" /> {distributing ? 'Distributing...' : 'Distribute by Page ID'}
              </button>
            </div>
          </div>

          <div className="bg-white rounded-3xl p-5 border border-slate-200/80 shadow-sm space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2 flex-1">
                <input
                  type="text"
                  value={searchFilter}
                  onChange={(e) => setSearchFilter(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && loadRaw()}
                  placeholder="Search page_id, leadgen_id, name, phone, email..."
                  className={`${inputClass} max-w-xs`}
                />
                <select
                  value={pageFilter}
                  onChange={(e) => {
                    setPageFilter(e.target.value);
                    loadRaw({ pageId: e.target.value });
                  }}
                  className={`${inputClass} max-w-[200px]`}
                >
                  <option value="">All Page IDs</option>
                  {(rawData.pages || []).map((p: any) => (
                    <option key={p.page_id} value={p.page_id}>
                      {p.page_id} ({p.total})
                    </option>
                  ))}
                </select>
                <select
                  value={statusFilter}
                  onChange={(e) => {
                    setStatusFilter(e.target.value);
                    loadRaw({ status: e.target.value });
                  }}
                  className={`${inputClass} max-w-[180px]`}
                >
                  <option value="">All Statuses</option>
                  <option value="pending">Pending</option>
                  <option value="distributed">Distributed</option>
                  <option value="auto_distributed">Auto-Distributed</option>
                  <option value="duplicate">Duplicate</option>
                  <option value="failed">Failed</option>
                </select>
              </div>
              <button
                type="button"
                onClick={() => loadRaw()}
                disabled={rawLoading}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white text-slate-700 font-bold text-xs hover:bg-slate-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${rawLoading ? 'animate-spin' : ''}`} /> Refresh
              </button>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-slate-100 text-[10px] uppercase tracking-wider text-slate-400">
                    <th className="py-2.5 pr-3">Received</th>
                    <th className="py-2.5 pr-3">Meta IDs</th>
                    <th className="py-2.5 pr-3">Lead / Graph Details</th>
                    <th className="py-2.5 pr-3">Graph Status</th>
                    <th className="py-2.5 pr-3">Distribution</th>
                    <th className="py-2.5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rawData.items.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-8 text-center text-slate-400">
                        No records in `facebook_raw_data` yet. Send a test webhook from Meta Dashboard or Postman.
                      </td>
                    </tr>
                  ) : (
                    rawData.items.map((item) => (
                      <tr key={item.id} className="hover:bg-slate-50/70 align-top">
                        <td className="py-3 pr-3 whitespace-nowrap text-slate-500 text-[11px]">
                          <div>{formatDateTime(item.received_at)}</div>
                          <div className="text-[10px] text-slate-400">field: {item.field}</div>
                        </td>
                        <td className="py-3 pr-3 font-mono text-[11px]">
                          <div>
                            <span className="text-slate-400">page:</span> {item.page_id || '—'}
                          </div>
                          <div>
                            <span className="text-slate-400">leadgen:</span> {item.leadgen_id || '—'}
                          </div>
                          {item.form_id && (
                            <div className="text-[10px] text-slate-500">form: {item.form_id}</div>
                          )}
                        </td>
                        <td className="py-3 pr-3">
                          <div className="font-semibold text-slate-800">{item.full_name || '—'}</div>
                          <div className="text-[11px] text-slate-600">{item.phone || item.email || 'No contact fetched yet'}</div>
                          {item.campaign_name && (
                            <div className="text-[10px] text-indigo-600 mt-0.5">Campaign: {item.campaign_name}</div>
                          )}
                        </td>
                        <td className="py-3 pr-3">
                          <span
                            className={`inline-block text-[10px] font-bold px-2 py-0.5 rounded-full border ${
                              GRAPH_BADGES[item.graph_fetch_status] || 'bg-slate-100 text-slate-600 border-slate-200'
                            }`}
                          >
                            {item.graph_fetch_status}
                          </span>
                          {item.graph_fetch_error && (
                            <p className="text-[10px] text-rose-600 mt-1 max-w-[200px] truncate" title={item.graph_fetch_error}>
                              {item.graph_fetch_error}
                            </p>
                          )}
                        </td>
                        <td className="py-3 pr-3">
                          <span
                            className={`inline-block text-[10px] font-bold px-2 py-0.5 rounded-full border ${
                              DIST_BADGES[item.distribution_status] || 'bg-slate-100 text-slate-600 border-slate-200'
                            }`}
                          >
                            {item.distribution_status}
                          </span>
                          {item.distributed_company_name && (
                            <div className="text-[11px] font-semibold text-slate-700 mt-0.5">{item.distributed_company_name}</div>
                          )}
                          {item.distribution_note && (
                            <div className="text-[10px] text-slate-400 max-w-[200px] truncate" title={item.distribution_note}>
                              {item.distribution_note}
                            </div>
                          )}
                        </td>
                        <td className="py-3 text-right whitespace-nowrap space-x-1.5">
                          <button
                            type="button"
                            onClick={() => setInspectRecord(item)}
                            className="px-2.5 py-1 rounded-lg border border-slate-200 bg-white text-slate-700 font-semibold text-[11px] hover:bg-slate-50 inline-flex items-center gap-1"
                          >
                            <Eye className="h-3 w-3" /> Raw JSON
                          </button>
                          {item.leadgen_id && (
                            <button
                              type="button"
                              disabled={fetchingId === item.id}
                              onClick={() => handleFetchGraph(item.id)}
                              className="px-2.5 py-1 rounded-lg border border-blue-200 bg-blue-50 text-blue-700 font-semibold text-[11px] hover:bg-blue-100 disabled:opacity-50"
                            >
                              {fetchingId === item.id ? 'Fetching...' : 'Fetch Graph'}
                            </button>
                          )}
                          {(item.distribution_status === 'pending' || item.distribution_status === 'failed') && (
                            <button
                              type="button"
                              disabled={distributing || !distTenantId}
                              title={distTenantId ? 'Distribute to selected Target Company above' : 'Select a Target Company above first'}
                              onClick={() => handleDistribute({ rawIds: [item.id] })}
                              className="px-2.5 py-1 rounded-lg bg-indigo-600 text-white font-semibold text-[11px] hover:bg-indigo-700 disabled:opacity-40"
                            >
                              Distribute
                            </button>
                          )}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {inspectRecord && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl max-w-3xl w-full max-h-[85vh] flex flex-col border border-slate-200 shadow-2xl overflow-hidden">
            <div className="flex items-center justify-between px-6 py-4 border-b border-slate-100">
              <div>
                <h4 className="font-bold text-sm text-slate-900">Meta Raw Payload Details (`facebook_raw_data`)</h4>
                <p className="text-[11px] text-slate-400 font-mono">
                  ID: {inspectRecord.id} | Page: {inspectRecord.page_id || '—'} | Leadgen: {inspectRecord.leadgen_id || '—'}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setInspectRecord(null)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="p-6 overflow-y-auto space-y-4 text-xs">
              <div>
                <p className="font-bold text-slate-700 mb-1">1. Webhook Payload (`raw_webhook_payload`)</p>
                <pre className="bg-slate-950 text-emerald-300 rounded-2xl p-3.5 text-[11px] overflow-x-auto">
                  {JSON.stringify(inspectRecord.raw_webhook_payload, null, 2)}
                </pre>
              </div>
              <div>
                <p className="font-bold text-slate-700 mb-1">2. Graph API Lead Payload (`raw_graph_payload`)</p>
                <pre className="bg-slate-950 text-sky-300 rounded-2xl p-3.5 text-[11px] overflow-x-auto">
                  {inspectRecord.raw_graph_payload
                    ? JSON.stringify(inspectRecord.raw_graph_payload, null, 2)
                    : 'Not fetched from Meta Graph API yet.'}
                </pre>
              </div>
              <div>
                <p className="font-bold text-slate-700 mb-1">3. Webhook Headers &amp; Metadata</p>
                <pre className="bg-slate-100 text-slate-800 rounded-2xl p-3.5 text-[11px] overflow-x-auto">
                  {JSON.stringify(
                    {
                      signature_verified: inspectRecord.signature_verified,
                      source_ip: inspectRecord.source_ip,
                      webhook_headers: inspectRecord.webhook_headers,
                      distribution_status: inspectRecord.distribution_status,
                      distributed_company_name: inspectRecord.distributed_company_name,
                      distributed_lead_id: inspectRecord.distributed_lead_id,
                    },
                    null,
                    2,
                  )}
                </pre>
              </div>
            </div>
          </div>
        </div>
      )}

      <ConfirmModal
        isOpen={confirmRotate}
        title="Regenerate the verify token?"
        message="Meta checks this token only when you save the webhook. Existing connections keep working, but you must paste the new token into the Webhooks screen of your Meta app the next time you edit it there."
        confirmText="Regenerate"
        variant="warning"
        isLoading={rotating}
        onConfirm={rotate}
        onCancel={() => setConfirmRotate(false)}
      />
    </div>
  );
};
