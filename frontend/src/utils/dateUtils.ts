/**
 * Utility functions to parse server UTC timestamps and format in Indian Standard Time (IST - Asia/Kolkata)
 */

export const parseUtcDate = (timestamp: string | Date | undefined | null): Date | null => {
  if (!timestamp) return null;
  if (timestamp instanceof Date) return isNaN(timestamp.getTime()) ? null : timestamp;
  let dateStr = String(timestamp).trim();
  if (!dateStr) return null;

  // If already an ISO string with Z or +/- offset
  if (dateStr.endsWith('Z') || /[+-]\d{2}:\d{2}$/.test(dateStr)) {
    const d = new Date(dateStr);
    return isNaN(d.getTime()) ? null : d;
  }

  // If local datetime-local format YYYY-MM-DDTHH:mm (16 chars from input)
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(dateStr)) {
    const d = new Date(dateStr);
    return isNaN(d.getTime()) ? null : d;
  }

  // Server UTC string without Z (e.g. 2026-11-17T11:00:00 or with ms)
  const d = new Date(dateStr + 'Z');
  return isNaN(d.getTime()) ? null : d;
};

export const formatIndianDateTime = (
  timestamp: string | Date | undefined | null,
  includeTimezoneBadge = true
): string => {
  const d = parseUtcDate(timestamp);
  if (!d) return 'N/A';

  const formatted = d.toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });

  return includeTimezoneBadge ? `${formatted} IST` : formatted;
};

export const formatIndianDate = (timestamp: string | Date | undefined | null): string => {
  const d = parseUtcDate(timestamp);
  if (!d) return 'N/A';

  return d.toLocaleDateString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  });
};


/** Full server timestamp, with year, seconds and explicit IST. */
export const formatFullIndianTimestamp = (timestamp: string | Date | null | undefined): string => {
  const d = parseUtcDate(timestamp);
  if (!d) return 'Not available';
  return d.toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', year: 'numeric',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true,
  }) + ' IST';
};

export const getEnquiryTimestamp = (lead: { enquiry_at?: string; facebook_submitted_at?: string; source: string; created_at: string; custom_fields?: Record<string, unknown> }): string | Date | null => {
  if (lead.enquiry_at) return lead.enquiry_at;
  if (lead.facebook_submitted_at) return lead.facebook_submitted_at;
  // Legacy IndiaMART records already preserve the original local query time.
  if (lead.source === 'indiamart') {
    const raw = String(lead.custom_fields?.indiamart_query_time || '').trim();
    const iso = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}:\d{2}:\d{2})(?:\.\d+)?$/.exec(raw);
    if (iso) return parseUtcDate(iso[1]+'-'+iso[2]+'-'+iso[3]+'T'+iso[4]+'+05:30');
    const named = /^(\d{1,2})-([A-Za-z]{3})-(\d{4})\s*(\d{2}:\d{2}:\d{2})$/.exec(raw);
    if (named) {
      const month = ['jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'].indexOf(named[2].toLowerCase())+1;
      if (month) return parseUtcDate(named[3]+'-'+String(month).padStart(2,'0')+'-'+named[1].padStart(2,'0')+'T'+named[4]+'+05:30');
    }
    if (/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:?\d{2})$/.test(raw)) return parseUtcDate(raw);
  }
  return lead.source === 'manual' || lead.source === 'website' ? lead.created_at : null;
};
