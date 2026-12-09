import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, Check, CheckCircle2, Clock3, Download, FileText, History, RefreshCw, Search, ShieldCheck, X } from 'lucide-react';
import { api, apiMessage, isApiError } from '../services/api';
import { FacebookMark } from './FacebookBrand';

type Form = { id: string; name: string; status: string };
type Job = { id: string; status: string; period: string; kind: string; created_at: string; updated_at: string; finished_at?: string; imported: number; duplicates: number; failed: number; skipped: number; form_index: number; forms_total: number; error?: string };
const ranges = [['0','Only future leads'],['7','Last 7 days'],['30','Last 30 days'],['60','Last 60 days'],['90','Last 90 days'],['all','All available historical leads']];
const active = (j: Job) => j.status === 'queued' || j.status === 'running';
const date = (s: string) => new Date(s.endsWith('Z') || /[+-]\d\d:\d\d$/.test(s) ? s : s+'Z').toLocaleString();
const btn = 'inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold transition disabled:opacity-40';

export function MetaFormManager({ pageId, pageName, onClose, onChanged }: {pageId:string;pageName:string;onClose:()=>void;onChanged:()=>void|Promise<void>}) {
  const [forms,setForms] = useState<Form[]>([]);
  const [selected,setSelected] = useState<string[]>([]);
  const [saved,setSaved] = useState<string[]>([]);
  const [jobs,setJobs] = useState<Job[]>([]);
  const [mode,setMode] = useState('');
  const [period,setPeriod] = useState('all');
  const [auto,setAuto] = useState(true);
  const [search,setSearch] = useState('');
  const [loading,setLoading] = useState(true);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const [page,setPage] = useState(0);
  const alive = useRef(true);
  const locked = useRef(false);
  const load = async () => {
    setLoading(true);setError('');
    try {
      const res = await api.getMetaForms(pageId);
      if (!alive.current) return;
      if (isApiError(res)) {setError(apiMessage(res,'Unable to load Facebook Forms.'));return;}
      const catalog: Form[] = Array.isArray(res.forms) ? res.forms : [];
      const ids: string[] = (res.selected_ids || []).filter((id:string)=>catalog.some(f=>f.id===id));
      setForms(catalog);setMode(res.form_mode);setSaved(ids);setSelected(ids);
      setAuto(res.form_mode==='selected' ? !!res.auto_reconcile : true);
      setJobs(res.jobs || []);setPage(0);
      setPeriod(res.form_mode==='selected' ? '0' : 'all');
    } catch { if(alive.current)setError('Unable to load Forms. Please retry.'); }
    finally {if(alive.current)setLoading(false);}
  };
  const refreshJobs = async () => {
    const res = await api.getMetaHistory(pageId);
    if (alive.current && !isApiError(res)) setJobs(res.jobs || []);
  };
  useEffect(()=>{
    alive.current=true;
    void load();
    return ()=>{alive.current=false;};
  },[pageId]);
  const running = jobs.find(active);
  useEffect(()=>{
    if(!running) return;
    let stopped=false;
    const tick=async()=>{if(!stopped)try{await refreshJobs();}catch{/* retry on next poll */}};
    const timer=window.setInterval(tick,3000);
    return ()=>{stopped=true;window.clearInterval(timer);};
  },[pageId,running?.id]);
  const visible=forms.filter(f=>(f.name+' '+f.id+' '+f.status).toLowerCase().includes(search.trim().toLowerCase()));
  const pageCount=Math.max(1,Math.ceil(visible.length/20));
  const currentPage=Math.min(page,pageCount-1);
  const dirty=selected.length!==saved.length || selected.some(id=>!saved.includes(id));
  const save=async()=>{
    if(locked.current||!selected.length)return;
    locked.current=true;setBusy(true);setError('');setNotice('');
    try{
      const res=await api.saveMetaForms(pageId,{form_ids:selected,history_range:period,auto_reconcile:auto});
      if(isApiError(res)){setError(apiMessage(res,'Could not save Form selection.'));return;}
      setSaved([...selected]);setMode('selected');
      setNotice(res.job?'Configuration saved. Import queued; you may close this window.':'Configuration saved. Selected Forms are now enabled.');
      setPeriod('0');
      if(res.job)setJobs(prev=>[res.job,...prev.filter(j=>j.id!==res.job.id)].slice(0,10));
      await onChanged();await refreshJobs();
    }catch{setError('Could not confirm the update. Refresh before retrying.');}
    finally{locked.current=false;setBusy(false);}
  };
  const sync=async(formId?:string)=>{
    if(locked.current||dirty||mode!=='selected'||running||period==='0')return;
    locked.current=true;setBusy(true);setError('');setNotice('');
    try{
      const res=await api.startMetaHistory(pageId,period,formId);
      if(isApiError(res)){setError(apiMessage(res,'Could not start the import.'));return;}
      setJobs(prev=>[res.job,...prev.filter(j=>j.id!==res.job.id)].slice(0,10));
      setNotice('Import queued. You may close this window; processing continues on the server.');
    }catch{setError('Could not confirm import. Refresh sync history before retrying.');}
    finally{locked.current=false;setBusy(false);}
  };
  return <div role="dialog" aria-modal="true" aria-label="Manage Facebook Forms" className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/60 p-2 backdrop-blur-sm sm:p-5">
    <section className="max-h-[94vh] w-full max-w-3xl overflow-y-auto rounded-3xl bg-white shadow-2xl">
      <header className="sticky top-0 z-10 flex items-start justify-between gap-3 bg-gradient-to-br from-slate-950 via-blue-950 to-blue-700 p-4 text-white sm:p-6">
        <div className="flex items-center gap-3"><span className="rounded-2xl bg-white p-2.5 text-[#1877F2]"><FacebookMark className="h-7 w-7"/></span><div><p className="text-[10px] font-bold uppercase tracking-widest text-blue-200">Meta · Lead Forms</p><h3 className="mt-1 text-lg font-extrabold">Manage Instant Forms</h3><p className="mt-1 text-xs text-blue-100">{pageName}</p></div></div>
        <button type="button" disabled={busy} onClick={onClose} aria-label="Close Form Manager" className={btn+' border border-white/20'}><X className="h-4 w-4"/></button>
      </header>
      <div className="space-y-4 p-4 sm:p-6">
        {error&&<div role="alert" className="flex items-start gap-2 rounded-xl bg-rose-50 p-3 text-xs text-rose-800"><AlertCircle className="h-4 w-4 shrink-0"/>{error}</div>}
        {notice&&<div role="status" className="rounded-xl bg-emerald-50 p-3 text-xs text-emerald-800">{notice}</div>}
        {mode==='pending'&&<div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">Select at least one Form and save to enable new lead imports for this Page.</div>}
        {mode==='legacy'&&<div className="rounded-xl border border-blue-100 bg-blue-50 p-3 text-xs text-blue-800">Existing Page sync remains unchanged until you save a Form selection. All current Forms are listed below.</div>}
        <div className="grid grid-cols-2 gap-2"><div className="rounded-2xl bg-slate-50 p-3"><p className="text-xs text-slate-500">Available Forms</p><p className="mt-1 text-2xl font-extrabold">{forms.length}</p></div><div className="rounded-2xl bg-blue-50 p-3"><p className="text-xs text-blue-700">Selected Forms</p><p className="mt-1 text-2xl font-extrabold text-blue-900">{selected.length}</p></div></div>
        <div className="flex flex-wrap items-center justify-between gap-2"><h4 className="text-sm font-extrabold">Choose Forms</h4><div className="flex gap-2"><button type="button" disabled={loading||busy} onClick={()=>void load()} className={btn+' border'}><RefreshCw className={'h-3.5 w-3.5 '+(loading?'animate-spin':'')}/>Refresh Forms</button><button type="button" disabled={loading||busy||!forms.length} className={btn+' bg-blue-50 text-blue-700'} onClick={()=>setSelected(selected.length===forms.length?[]:forms.map(f=>f.id))}>{selected.length===forms.length?'Clear selection':'Select all'}</button></div></div>
        <label className="flex items-center gap-2 rounded-xl border border-slate-200 p-3"><Search className="h-4 w-4 text-slate-400"/><input aria-label="Search Forms" value={search} onChange={e=>{setSearch(e.target.value);setPage(0);}} placeholder="Search name, ID or status…" className="min-w-0 flex-1 text-xs outline-none"/></label>
        {loading?<p className="py-6 text-center text-xs text-slate-500">Loading Forms from Facebook…</p>:!visible.length?<p className="rounded-xl border border-dashed p-5 text-center text-xs text-slate-500">No matching Forms available.</p>:<div className="space-y-2">
          {visible.slice(currentPage*20,(currentPage+1)*20).map(f=><div key={f.id} className={'flex flex-wrap items-center gap-3 rounded-2xl border p-3 '+(selected.includes(f.id)?'border-blue-300 bg-blue-50/50':'border-slate-200')}>
            <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-3"><input type="checkbox" checked={selected.includes(f.id)} disabled={busy||loading} onChange={()=>setSelected(prev=>prev.includes(f.id)?prev.filter(id=>id!==f.id):[...prev,f.id])} className="h-4 w-4 shrink-0 accent-blue-600"/><span className="rounded-xl bg-white p-2 text-blue-600"><FileText className="h-5 w-5"/></span><span className="min-w-0"><span className="block break-words text-sm font-bold">{f.name}</span><span className="mt-1 block break-all text-[10px] text-slate-500">{f.status} · ID {f.id}</span></span></label>
            {saved.includes(f.id)&&<button type="button" disabled={busy||dirty||!!running||period==='0'} onClick={()=>void sync(f.id)} className={btn+' border border-blue-100 text-blue-700'}><Download className="h-3.5 w-3.5"/>Sync Form</button>}
          </div>)}
        </div>}
        {pageCount>1&&<div className="flex items-center justify-between text-xs"><button disabled={currentPage===0} onClick={()=>setPage(currentPage-1)} className={btn+' border'}>Previous</button><span>{currentPage+1} / {pageCount}</span><button disabled={currentPage+1>=pageCount} onClick={()=>setPage(currentPage+1)} className={btn+' border'}>Next</button></div>}
        {!selected.length&&!loading&&<p className="text-xs font-semibold text-rose-700">Select at least one Form to continue.</p>}
        <div className="rounded-2xl border border-slate-200 p-4">
          <h4 className="flex items-center gap-2 text-sm font-extrabold"><History className="h-4 w-4 text-blue-600"/>Import Historical Leads</h4>
          <p className="mt-1 text-xs text-slate-500">All available retrieves everything Meta still makes accessible for the selected Forms. Expired or deleted leads cannot be recovered.</p>
          <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">{ranges.map(([id,label])=><label key={id} className={'flex cursor-pointer items-center gap-2 rounded-xl border p-3 text-xs '+(period===id?'border-blue-400 bg-blue-50 font-bold':'border-slate-200')}><input type="radio" name="meta-history-period" value={id} checked={period===id} onChange={()=>setPeriod(id)} disabled={busy} className="accent-blue-600"/>{label}</label>)}</div>
          <label className="mt-4 flex items-start gap-2 text-xs"><input type="checkbox" className="mt-0.5 accent-blue-600" checked={auto} disabled={busy} onChange={e=>setAuto(e.target.checked)}/><span><strong>Automatically recover missing new leads</strong><span className="mt-1 block text-slate-500">Periodic reconciliation checks selected Forms without importing pre-configuration history unless explicitly requested.</span></span></label>
        </div>
        <div className="flex flex-wrap gap-2"><button type="button" disabled={busy||loading||!selected.length||(!!running&&period!=='0'&&!dirty)} onClick={()=>void save()} className={btn+' flex-1 bg-[#1877F2] text-white hover:bg-blue-700'}><Check className="h-4 w-4"/>{busy?'Saving…':period==='0'?'Save & enable sync':'Save & import leads'}</button><button type="button" disabled={busy||loading||dirty||mode!=='selected'||!!running||period==='0'} onClick={()=>void sync()} className={btn+' border border-blue-200 text-blue-700'}><Download className="h-4 w-4"/>Sync Now</button></div>
        <div className="flex items-start gap-2 rounded-xl bg-slate-50 p-3 text-xs text-slate-600"><ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600"/><p>Existing CRM duplicate rules are preserved. Repeat enquiries may update an existing contact's activity instead of creating a new lead. Deselection does not delete imported leads.</p></div>
        <div className="space-y-2"><div className="flex items-center justify-between"><h4 className="flex items-center gap-2 text-sm font-bold"><Clock3 className="h-4 w-4 text-blue-600"/>Recent sync history</h4><button type="button" onClick={()=>void refreshJobs()} className={btn+' border'}><RefreshCw className="h-3.5 w-3.5"/>Refresh</button></div>
          {!jobs.length&&<p className="text-xs text-slate-500">No imports yet.</p>}
          {jobs.map(j=><div key={j.id} className="rounded-xl border border-slate-200 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2"><span className="text-xs font-bold">{j.kind==='automatic'?'Automatic recovery':j.period==='all'?'All available leads':'Last '+j.period+' days'}</span><span className={'rounded-full px-2 py-1 text-[10px] font-bold '+(j.status==='completed'?'bg-emerald-50 text-emerald-700':active(j)?'bg-blue-50 text-blue-700':'bg-amber-50 text-amber-800')}>{j.status}</span></div>
            <p className="mt-1 text-[10px] text-slate-500">{date(j.created_at)}</p>
            <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full bg-blue-600 transition-all" style={{width:Math.min(100,100*(j.form_index||0)/Math.max(1,j.forms_total))+'%'}}/></div>
            <p className="mt-1 text-[10px] text-slate-500">{j.form_index} / {j.forms_total} Forms scanned {active(j)?'· working in background':''}</p>
            <div className="mt-3 grid grid-cols-4 gap-1 text-center text-[10px]">{[['Imported',j.imported],['Duplicates',j.duplicates],['Failed',j.failed],['Skipped',j.skipped]].map(([label,n])=><div key={label} className="rounded-lg bg-slate-50 p-2"><p className="text-sm font-bold">{n}</p><p className="text-slate-500">{label}</p></div>)}</div>
            {j.error&&<p className="mt-2 text-xs text-rose-700">{j.error}</p>}
          </div>)}
        </div>
      </div>
    </section>
  </div>;
}
