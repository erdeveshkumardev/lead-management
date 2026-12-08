import React, { useEffect, useState } from 'react';
import { Activity, AlertCircle, Bug, CheckCircle2, ChevronLeft, ChevronRight, Clock3, Headphones, Plus, RefreshCw, Search, Send, ShieldCheck, X } from 'lucide-react';
import { api, apiMessage, isApiError } from '../services/api';

type Ticket = {
  id: string; tenant_id: string; company_name?: string; actor_id?: string; actor_role?: string; actor_name?: string;
  title: string; description?: string; origin: string; module: string; category: string; severity: string;
  status: string; occurrences: number; created_at: string; last_seen_at: string; event?: string;
  route?: string; method?: string;
  samples?: {at: string; request_id?: string; http_status?: number; exception_type?: string; error_code?: string; resource_id?: string; frames?: {file: string; function: string; line: number}[]}[];
  replies?: {at: string; role: string; text: string}[];
};
const STATUS = ['open', 'investigating', 'waiting', 'resolved'];
const SEVERITY = ['low', 'medium', 'high', 'critical'];
const MODULES = ['leads', 'kanban', 'dashboard', 'invoices', 'products', 'settings', 'team', 'masters', 'meta', 'communication', 'other'];
const CATEGORIES = ['functional', 'technical', 'integration', 'performance', 'other'];
const ORIGINS = ['manual', 'backend', 'frontend', 'integration'];
const format = (value: string) => value.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
const date = (value?: string) => value ? new Date(value.endsWith('Z') || /[+-]\d\d:\d\d$/.test(value) ? value : value + 'Z').toLocaleString() : '—';
const statusStyle = (s: string) => s === 'resolved' ? 'bg-emerald-50 text-emerald-700' : s === 'investigating' ? 'bg-indigo-50 text-indigo-700' : s === 'waiting' ? 'bg-amber-50 text-amber-800' : 'bg-slate-100 text-slate-700';
const severityStyle = (s: string) => s === 'critical' || s === 'high' ? 'text-rose-700 bg-rose-50' : s === 'medium' ? 'text-amber-800 bg-amber-50' : 'text-slate-600 bg-slate-100';
const inputClass = 'w-full min-w-0 rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-xs font-medium outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100';
const buttonClass = 'inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold transition disabled:opacity-40';
const emptyForm = { title: '', description: '', category: 'functional', severity: 'medium', module: 'other' };

export function SupportCenter({ platform }: { platform: boolean }) {
  const [items, setItems] = useState<Ticket[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [search, setSearch] = useState('');
  const [company, setCompany] = useState('');
  const [status, setStatus] = useState('');
  const [origin, setOrigin] = useState('');
  const [severity, setSeverity] = useState('');
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [selected, setSelected] = useState<Ticket | null>(null);
  const [selectedId, setSelectedId] = useState('');
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [showReport, setShowReport] = useState(false);
  const [form, setForm] = useState(emptyForm);
  const [reportError, setReportError] = useState('');
  const [busy, setBusy] = useState(false);
  const [reply, setReply] = useState('');
  const [nextStatus, setNextStatus] = useState('');
  const size = 25;

  useEffect(() => {
    let cancelled = false;
    setLoading(true); setError('');
    const timer = window.setTimeout(async () => {
      const res = await api.listSupportTickets({ skip: page * size, limit: size, search, company: platform ? company : undefined, status, origin, severity });
      if (cancelled) return;
      if (isApiError(res)) setError(apiMessage(res, 'Could not load support issues.'));
      else {
        setItems(Array.isArray(res.items) ? res.items : []);
        setTotal(Number(res.total) || 0);
        const last = Math.max(0, Math.ceil((Number(res.total) || 0) / size) - 1);
        if (page > last) setPage(last);
      }
      setLoading(false);
    }, 250);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [platform, search, company, status, origin, severity, page, revision]);

  useEffect(() => {
    let cancelled = false;
    setSelected(null); setDetailError(''); setReply('');
    if (!selectedId) { setDetailLoading(false); return; }
    setDetailLoading(true);
    void api.getSupportTicket(selectedId).then(res => {
      if (cancelled) return;
      if (isApiError(res)) setDetailError(apiMessage(res, 'Could not open the issue.'));
      else { setSelected(res); setNextStatus(res.status); }
      setDetailLoading(false);
    });
    return () => { cancelled = true; };
  }, [selectedId]);

  const submitReport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true); setReportError('');
    try {
      const res = await api.createSupportTicket(form);
      if (isApiError(res)) { setReportError(apiMessage(res, 'Could not submit the report.')); return; }
      setForm(emptyForm); setShowReport(false); setNotice('Your issue was submitted to platform support.');
      setSelectedId(res.id); setPage(0); setRevision(n => n + 1);
    } finally { setBusy(false); }
  };

  const save = async () => {
    if (!selected || busy || (!reply.trim() && (!platform || nextStatus === selected.status))) return;
    setBusy(true); setDetailError('');
    try {
      const res = await api.updateSupportTicket(selected.id, { ...(platform ? { status: nextStatus } : {}), ...(reply.trim() ? { reply: reply.trim() } : {}) });
      if (isApiError(res)) { setDetailError(apiMessage(res, 'Could not update the issue.')); return; }
      setSelected(res); setNextStatus(res.status); setReply(''); setRevision(n => n + 1);
      setNotice('Issue updated.');
    } finally { setBusy(false); }
  };
  const filtered = !!(search || company || status || origin || severity);
  return <section className="space-y-5 text-slate-900">
    <div className="overflow-hidden rounded-3xl bg-gradient-to-br from-slate-950 via-indigo-950 to-blue-950 p-5 sm:p-7 text-white shadow-lg">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex items-start gap-3"><span className="rounded-2xl bg-white/10 p-3"><Headphones className="h-6 w-6 text-indigo-200" /></span><div><p className="text-[10px] font-bold uppercase tracking-[0.2em] text-indigo-200">WagOrbit • Support operations</p><h2 className="mt-1 text-xl font-extrabold sm:text-2xl">{platform ? 'Platform Support Centre' : 'Your Support Centre'}</h2><p className="mt-2 max-w-xl text-xs leading-relaxed text-slate-300">{platform ? 'Investigate company-wise incidents, grouped telemetry and manual reports.' : 'Report issues, follow their progress and get help. Selected application failures are captured privately for platform support.'}</p></div></div>
        <div className="flex gap-2"><button onClick={() => setRevision(n => n + 1)} className={buttonClass + ' border border-white/20 hover:bg-white/10'}><RefreshCw className="h-4 w-4" /> Refresh</button>{!platform && <button onClick={() => {setShowReport(true);setReportError('');}} className={buttonClass + ' bg-white text-indigo-950 hover:bg-indigo-50'}><Plus className="h-4 w-4" /> Report an issue</button>}</div>
      </div>
      <div className="mt-5 grid grid-cols-2 gap-2 sm:grid-cols-3">
        <div className="rounded-2xl bg-white/10 p-3"><p className="text-[11px] text-indigo-200">{filtered ? 'Matching issues' : 'Recorded issues'}</p><p className="mt-1 text-2xl font-bold">{total.toLocaleString()}</p></div>
        <div className="rounded-2xl bg-white/10 p-3"><p className="text-[11px] text-indigo-200">Open on this page</p><p className="mt-1 text-2xl font-bold">{items.filter(x => x.status === 'open').length}</p></div>
        <div className="hidden rounded-2xl bg-white/10 p-3 sm:block"><p className="text-[11px] text-indigo-200">Occurrences on this page</p><p className="mt-1 text-2xl font-bold">{items.reduce((n,x) => n + (x.occurrences || 0),0).toLocaleString()}</p></div>
      </div>
    </div>
    <div className="flex items-start gap-2 rounded-xl border border-indigo-100 bg-indigo-50 p-3 text-xs text-indigo-900"><ShieldCheck className="h-4 w-4 shrink-0" /><p>Automatic diagnostics store selected error metadata, not request bodies, passwords, tokens or customer records. Do not include confidential information in manual reports.</p></div>
    {notice && <div role="status" className="flex justify-between rounded-xl bg-emerald-50 p-3 text-xs text-emerald-800">{notice}<button aria-label="Dismiss" onClick={() => setNotice('')}><X className="h-4 w-4"/></button></div>}
    <div className="rounded-2xl border border-slate-200 bg-white p-3 sm:p-4">
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
        <label className="relative"><Search className="absolute left-3 top-3 h-4 w-4 text-slate-400"/><input aria-label="Search issues" className={inputClass + ' pl-9'} placeholder="Search issue title" value={search} onChange={e => {setSearch(e.target.value);setPage(0);}} /></label>
        {platform && <input aria-label="Company name" placeholder="Filter by company" className={inputClass} value={company} onChange={e => {setCompany(e.target.value);setPage(0);}}/>}
        <select aria-label="Status" className={inputClass} value={status} onChange={e => {setStatus(e.target.value);setPage(0);}}><option value="">All statuses</option>{STATUS.map(x => <option key={x} value={x}>{format(x)}</option>)}</select>
        {platform && <select aria-label="Origin" className={inputClass} value={origin} onChange={e => {setOrigin(e.target.value);setPage(0);}}><option value="">All origins</option>{ORIGINS.map(x => <option key={x} value={x}>{format(x)}</option>)}</select>}
        <select aria-label="Severity" className={inputClass} value={severity} onChange={e => {setSeverity(e.target.value);setPage(0);}}><option value="">All severities</option>{SEVERITY.map(x => <option key={x} value={x}>{format(x)}</option>)}</select>
      </div>
      {filtered && <button className="mt-2 text-xs font-semibold text-indigo-700" onClick={() => {setSearch('');setCompany('');setStatus('');setOrigin('');setSeverity('');setPage(0);}}>Clear filters</button>}
    </div>
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white">
        <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3"><h3 className="flex items-center gap-2 text-sm font-bold"><Activity className="h-4 w-4 text-indigo-600" /> Issue inbox</h3><span className="text-xs text-slate-500">{total.toLocaleString()} issues</span></div>
        {error ? <p role="alert" className="p-5 text-xs text-rose-700">{error} <button className="font-bold underline" onClick={() => setRevision(n => n + 1)}>Retry</button></p> : loading ? <p className="p-8 text-center text-xs text-slate-500">Loading support issues…</p> : !items.length ? <div className="p-10 text-center"><CheckCircle2 className="mx-auto h-8 w-8 text-emerald-500"/><p className="mt-3 font-bold">No matching issues</p><p className="mt-1 text-xs text-slate-500">New reports and captured incidents appear here.</p></div> : <div className="divide-y divide-slate-100">
          {items.map(ticket => <button key={ticket.id} onClick={() => setSelectedId(ticket.id)} className={'w-full p-4 text-left hover:bg-slate-50 ' + (selectedId === ticket.id ? 'bg-indigo-50/70 ring-1 ring-inset ring-indigo-200' : '')}>
            <div className="flex items-start justify-between gap-2"><div className="min-w-0"><p className="truncate text-sm font-bold">{ticket.title}</p><p className="mt-1 text-[11px] text-slate-500">{platform ? (ticket.company_name || ticket.tenant_id) + ' · ' : ''}{format(ticket.module)} · {format(ticket.origin)}{ticket.actor_name ? ' · ' + ticket.actor_name : ''}</p></div><span className={'shrink-0 rounded-full px-2 py-1 text-[10px] font-bold ' + severityStyle(ticket.severity)}>{format(ticket.severity)}</span></div>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[10px]"><span className={'rounded-full px-2 py-1 font-bold ' + statusStyle(ticket.status)}>{format(ticket.status)}</span><span className="text-slate-500">{ticket.occurrences || 1} occurrence(s) · {date(ticket.last_seen_at)}</span></div>
          </button>)}
        </div>}
        <div className="flex items-center justify-between border-t border-slate-100 p-3 text-xs text-slate-500"><span>{total ? page * size + 1 : 0}–{Math.min((page+1)*size,total)} of {total}</span><div className="flex gap-1"><button aria-label="Previous page" className={buttonClass + ' border'} disabled={loading || page===0} onClick={() => setPage(n=>n-1)}><ChevronLeft className="h-4 w-4"/></button><button aria-label="Next page" className={buttonClass + ' border'} disabled={loading || (page+1)*size>=total} onClick={()=>setPage(n=>n+1)}><ChevronRight className="h-4 w-4"/></button></div></div>
      </div>
      <div className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 sm:p-5">
        {!selectedId ? <div className="py-16 text-center text-slate-500"><Bug className="mx-auto h-9 w-9 text-slate-300"/><p className="mt-3 text-sm font-bold">Select an issue</p><p className="mt-1 text-xs">Review its history and support conversation.</p></div> : detailLoading ? <p className="p-6 text-xs text-slate-500">Loading issue details…</p> : <>
          {detailError && <p role="alert" className="mb-3 rounded-xl bg-rose-50 p-3 text-xs text-rose-700">{detailError}</p>}
          {selected && <div className="space-y-4">
            <div className="flex items-start justify-between gap-2"><div><p className="text-[10px] font-bold uppercase tracking-wider text-indigo-600">Issue details</p><h3 className="mt-1 break-words text-lg font-extrabold">{selected.title}</h3><p className="mt-1 break-all font-mono text-[10px] text-slate-400">Reference: {selected.id}</p></div><button aria-label="Close issue" disabled={busy} onClick={() => setSelectedId('')} className="rounded-lg border p-1.5"><X className="h-4 w-4"/></button></div>
            <div className="grid grid-cols-2 gap-2 text-xs">{[['Status',format(selected.status)],['Severity',format(selected.severity)],['Module',format(selected.module)],['Origin',format(selected.origin)],['Category',format(selected.category)],['Occurrences',String(selected.occurrences)],['Created',date(selected.created_at)],['Last seen',date(selected.last_seen_at)]].map(([label,value])=><div key={label} className="rounded-xl bg-slate-50 p-2.5"><p className="text-[10px] text-slate-500">{label}</p><p className="mt-1 break-words font-semibold">{value}</p></div>)}</div>
            {platform && <div className="space-y-1 break-all rounded-xl bg-slate-50 p-3 text-xs"><p><strong>Company ID:</strong> {selected.tenant_id}</p><p><strong>Reporter:</strong> {selected.actor_name || selected.actor_role || 'System'} {selected.actor_id || ''}</p>{selected.route && <p><strong>Endpoint:</strong> {selected.method} {selected.route}</p>}</div>}
            {selected.description && <div><h4 className="mb-2 text-xs font-bold">Reported problem</h4><p className="whitespace-pre-wrap break-words rounded-xl bg-slate-50 p-3 text-xs leading-relaxed">{selected.description}</p></div>}
            {platform && !!selected.samples?.length && <div><h4 className="mb-2 flex items-center gap-2 text-xs font-bold"><Bug className="h-4 w-4"/> Recent diagnostic samples</h4><div className="space-y-2">{[...selected.samples].reverse().map((sample,i)=><details key={i} className="rounded-xl border border-slate-200 p-3 text-xs" open={i===0}><summary className="cursor-pointer font-semibold">{date(sample.at)} · {sample.exception_type || 'Event'} {sample.http_status || ''}</summary><div className="mt-2 space-y-1 break-all font-mono text-[10px] text-slate-600">{sample.request_id && <p>Request ID: {sample.request_id}</p>}{sample.resource_id && <p>Resource: {sample.resource_id}</p>}{sample.error_code && <p>Error code: {sample.error_code}</p>}{sample.frames?.map((frame,j)=><p key={j}>{frame.file}:{frame.line} — {frame.function}</p>)}</div></details>)}</div></div>}
            <div><h4 className="mb-2 flex items-center gap-1.5 text-xs font-bold"><Clock3 className="h-4 w-4"/> Support conversation</h4><div className="space-y-2">{selected.replies?.length ? selected.replies.map((m,i)=><div key={i} className="rounded-xl bg-slate-50 p-3 text-xs"><p className="font-bold text-indigo-700">{format(m.role)} <span className="font-normal text-slate-500">· {date(m.at)}</span></p><p className="mt-2 whitespace-pre-wrap break-words">{m.text}</p></div>) : <p className="text-xs text-slate-500">No replies yet.</p>}</div></div>
            {platform && <label className="block text-xs font-bold">Update status<select className={inputClass+' mt-1'} value={nextStatus} onChange={e=>setNextStatus(e.target.value)}>{STATUS.map(x=><option key={x} value={x}>{format(x)}</option>)}</select></label>}
            <textarea className={inputClass+' min-h-24 resize-y'} aria-label="Reply" maxLength={1500} value={reply} onChange={e=>setReply(e.target.value)} placeholder="Add a reply visible to the company and platform support…" />
            <button disabled={busy || (!reply.trim() && (!platform || nextStatus===selected.status))} className={buttonClass+' w-full bg-indigo-600 text-white hover:bg-indigo-700'} onClick={()=>void save()}><Send className="h-4 w-4"/>{busy?'Saving…':'Save update'}</button>
          </div>}
        </>}
      </div>
    </div>
    {showReport && <div role="dialog" aria-modal="true" aria-label="Report an issue" className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/65 p-3 backdrop-blur-sm"><form onSubmit={submitReport} className="max-h-[95vh] w-full max-w-lg space-y-4 overflow-y-auto rounded-3xl bg-white p-5 shadow-2xl sm:p-6">
      <div className="flex items-center justify-between"><h3 className="text-lg font-extrabold">Report an issue</h3><button type="button" disabled={busy} onClick={()=>setShowReport(false)} className="rounded-lg border p-1.5" aria-label="Close report"><X className="h-4 w-4"/></button></div>
      <p className="text-xs text-slate-500">Describe what happened, what you expected and the steps to reproduce it. Do not paste credentials or customer data.</p>
      {reportError && <div role="alert" className="flex gap-2 rounded-xl bg-rose-50 p-3 text-xs text-rose-700"><AlertCircle className="h-4 w-4 shrink-0"/>{reportError}</div>}
      <label className="block text-xs font-bold">Title<input required minLength={4} maxLength={160} className={inputClass+' mt-1'} value={form.title} onChange={e=>setForm({...form,title:e.target.value})}/></label>
      <div className="grid grid-cols-2 gap-2">{([['category',CATEGORIES],['severity',SEVERITY],['module',MODULES]] as const).map(([key,options])=><label key={key} className="text-xs font-bold">{format(key)}<select className={inputClass+' mt-1'} value={form[key]} onChange={e=>setForm({...form,[key]:e.target.value})}>{options.map(x=><option key={x} value={x}>{format(x)}</option>)}</select></label>)}</div>
      <label className="block text-xs font-bold">Description<textarea required minLength={10} maxLength={3000} className={inputClass+' mt-1 min-h-32 resize-y'} value={form.description} onChange={e=>setForm({...form,description:e.target.value})}/></label>
      <button type="submit" disabled={busy} className={buttonClass+' w-full bg-indigo-600 text-white hover:bg-indigo-700'}><Send className="h-4 w-4"/>{busy?'Submitting…':'Submit issue'}</button>
    </form></div>}
  </section>;
}
