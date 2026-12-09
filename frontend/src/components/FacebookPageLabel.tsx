import React from 'react';
import { parseUtcDate } from '../utils/dateUtils';
import { Flag, FileText } from 'lucide-react';
import type { Lead } from '../services/api';

export function FacebookPageLabel({ lead, showSubmitted = true }: { lead: Lead; showSubmitted?: boolean }) {
  if (lead.source !== 'facebook') return null;
  const id = lead.facebook_page_id || lead.custom_fields?.facebook_page_id;
  const name = lead.facebook_page_name;
  const label = name || (id ? 'Page ID: ' + id : 'Page unavailable');
  const form = lead.facebook_form_name || (lead.facebook_form_id || lead.custom_fields?.facebook_form_id ? 'Form ID: '+(lead.facebook_form_id || lead.custom_fields?.facebook_form_id) : null);
  return <div className="min-w-0"><div className="mt-1 flex min-w-0 items-center gap-1 text-[10px] font-semibold text-blue-700" title={label + (lead.facebook_page_name_current ? ' (current Page name)' : '')}>
    <Flag className="h-3 w-3 shrink-0" /><span className="truncate max-w-[190px]">{label}</span>
  </div>{form && <div className="mt-1 flex min-w-0 items-center gap-1 text-[10px] font-semibold text-indigo-700" title={form}><FileText className="h-3 w-3 shrink-0"/><span className="truncate max-w-[190px]">{form}</span></div>}{showSubmitted && lead.facebook_submitted_at && <div className="mt-1 text-[10px] text-slate-500" title="Original Facebook submission time">Submitted: {parseUtcDate(lead.facebook_submitted_at)?.toLocaleDateString() || '—'}</div>}</div>;
}
