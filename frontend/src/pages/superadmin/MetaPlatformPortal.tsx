import React, { useCallback, useEffect, useState } from 'react';
import { api, apiMessage, isApiError } from '../../services/api';
import { ConfirmModal } from '../../components/ConfirmModal';
import { SecretInput } from '../../components/SecretInput';
import { AlertCircle, CheckCircle2, Copy, Link2, RefreshCw, Save, ShieldCheck } from 'lucide-react';

const inputClass = 'w-full border border-slate-200 rounded-xl px-3 py-2 text-slate-800 text-xs focus:outline-none focus:ring-1 focus:ring-indigo-500';

/**
 * Platform administrator: the ONE Meta developer app that every company connects its Facebook Pages through.
 * Companies then use "Connect with Facebook" in Settings -> Integrations; nobody has to copy tokens around.
 */
export const MetaPlatformPortal: React.FC = () => {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [appId, setAppId] = useState('');
  const [appSecret, setAppSecret] = useState('');
  const [version, setVersion] = useState('v25.0');
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [confirmRotate, setConfirmRotate] = useState(false);
  const [copied, setCopied] = useState('');
  const [notice, setNotice] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  const flash = (type: 'success' | 'error', text: string) => {
    setNotice({ type, text });
    if (type === 'success') window.setTimeout(() => setNotice((current) => (current?.text === text ? null : current)), 6000);
  };

  const apply = (res: any) => {
    setData(res);
    setAppId(res.app_id || '');
    setAppSecret(res.app_secret || '');
    setVersion(res.graph_version || 'v25.0');
  };

  const load = useCallback(async () => {
    const res = await api.getMetaPlatform();
    if (isApiError(res)) flash('error', apiMessage(res, 'The Meta settings could not be loaded.'));
    else apply(res);
    setLoading(false);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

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
    const res = await api.saveMetaPlatform({ app_id: appId.trim(), app_secret: appSecret, graph_version: version.trim() });
    setSaving(false);
    if (isApiError(res)) {
      flash('error', apiMessage(res, 'The Meta settings could not be saved.'));
      return;
    }
    apply(res);
    flash('success', 'Saved. The App Secret is stored encrypted. Now press "Test with Meta".');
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

  const readOnlyBox = (label: string, value: string, key: string, hint: string) => (
    <div>
      <label className="font-semibold text-slate-700 text-xs block mb-1">{label}</label>
      <div className="relative">
        <input type="text" readOnly value={value} className="w-full border border-blue-200 rounded-xl pl-3 pr-24 py-2 bg-blue-50/40 text-blue-950 font-mono text-[11px] select-all font-semibold" />
        <button type="button" onClick={() => copy(value, key)} className="absolute right-1.5 top-1 px-2.5 py-1 rounded-lg bg-blue-600 hover:bg-blue-700 text-white font-bold text-[10px] inline-flex items-center gap-1">
          <Copy className="h-3 w-3" />
          {copied === key ? 'Copied!' : 'Copy'}
        </button>
      </div>
      <p className="text-[10px] text-slate-500 mt-1">{hint}</p>
    </div>
  );

  if (loading) {
    return <div className="p-8 text-xs text-slate-400 flex items-center gap-2"><RefreshCw className="h-4 w-4 animate-spin" /> Loading Meta settings...</div>;
  }

  return (
    <div className="space-y-5 max-w-4xl">
      {notice && (
        <div role="alert" className={`p-3.5 rounded-2xl text-xs flex items-center gap-2 border shadow-sm ${notice.type === 'error' ? 'bg-rose-50 border-rose-200 text-rose-700' : 'bg-emerald-50 border-emerald-200 text-emerald-800'}`}>
          {notice.type === 'error' ? <AlertCircle className="h-5 w-5 flex-shrink-0" /> : <CheckCircle2 className="h-5 w-5 text-emerald-600 flex-shrink-0" />}
          <span className="font-bold flex-1">{notice.text}</span>
          <button type="button" onClick={() => setNotice(null)} className="font-bold opacity-70 hover:opacity-100">Dismiss</button>
        </div>
      )}

      <div className="bg-white rounded-3xl p-6 border border-slate-200/80 shadow-sm space-y-4">
        <div className="flex items-center justify-between gap-3 pb-3 border-b border-slate-100">
          <div className="flex items-center gap-3">
            <div className="h-9 w-9 rounded-xl bg-blue-50 text-blue-600 border border-blue-200 flex items-center justify-center">
              <Link2 className="h-5 w-5" />
            </div>
            <div>
              <h3 className="font-bold text-sm text-slate-900">Meta (Facebook / Instagram) app</h3>
              <p className="text-[11px] text-slate-400">One app for the whole platform. Every company then connects its own Page with one click.</p>
            </div>
          </div>
          <span className={`text-[10px] font-bold px-2.5 py-1 rounded-full border ${data?.configured ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-amber-50 text-amber-700 border-amber-200'}`}>
            {data?.configured ? 'Configured' : 'Not configured'}
          </span>
        </div>

        <form onSubmit={save} className="space-y-4 text-xs">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="font-semibold text-slate-700 block mb-1">App ID</label>
              <input type="text" inputMode="numeric" value={appId} onChange={(e) => setAppId(e.target.value)} placeholder="e.g. 123456789012345" className={inputClass} />
              <p className="text-[10px] text-slate-400 mt-1">Meta for Developers, your app, App settings, Basic.</p>
            </div>
            <div>
              <label className="font-semibold text-slate-700 block mb-1">App Secret</label>
              <SecretInput value={appSecret} onChange={setAppSecret} placeholder="From the same Basic screen (Show)" />
              <p className="text-[10px] text-slate-400 mt-1">Stored encrypted. It also checks the signature of every notification Meta sends.</p>
            </div>
          </div>
          <div className="sm:w-1/2">
            <label className="font-semibold text-slate-700 block mb-1">Graph API version</label>
            <input type="text" value={version} onChange={(e) => setVersion(e.target.value)} placeholder="v25.0" className={inputClass} />
            <p className="text-[10px] text-slate-400 mt-1">Meta retires old versions after about two years. Keep a current one (v25.0 is supported until 2028).</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button type="submit" disabled={saving} className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-bold disabled:opacity-50">
              <Save className="h-4 w-4" /> {saving ? 'Saving...' : 'Save'}
            </button>
            <button type="button" onClick={test} disabled={testing || !data?.configured} className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl border border-slate-200 bg-white text-slate-700 font-bold disabled:opacity-50">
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
        {readOnlyBox('1. Webhook Callback URL', data?.webhook_url || '', 'webhook', 'Meta app, Webhooks, choose "Page", Callback URL. Then subscribe to the field "leadgen".')}
        {readOnlyBox('2. Webhook Verify token', data?.verify_token || '', 'verify', 'Same Webhooks screen, "Verify token".')}
        <div className="-mt-2">
          <button type="button" onClick={() => setConfirmRotate(true)} className="text-[10px] text-rose-600 hover:text-rose-800 font-semibold">
            Regenerate verify token
          </button>
        </div>
        {readOnlyBox('3. Valid OAuth Redirect URI', data?.redirect_uri || '', 'redirect', 'Meta app, Facebook Login for Business (or Facebook Login), Settings, "Valid OAuth Redirect URIs".')}
        <div>
          <p className="font-semibold text-slate-700 text-xs mb-1">Permissions the app must have (App Review)</p>
          <div className="flex flex-wrap gap-1.5">
            {(data?.permissions || []).map((permission: string) => (
              <span key={permission} className="text-[10px] font-mono font-bold bg-slate-100 text-slate-700 px-2 py-1 rounded-lg">{permission}</span>
            ))}
          </div>
          <p className="text-[10px] text-slate-500 mt-2">
            While the app is in Development mode only people who have a role in the app (admin, developer, tester) can connect. To let any
            company connect its own Page, publish the app (Live mode) after Meta approves these permissions (Advanced access) and your business is verified.
            The full step-by-step guide is in META_SETUP_GUIDE.md.
          </p>
        </div>
      </div>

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
