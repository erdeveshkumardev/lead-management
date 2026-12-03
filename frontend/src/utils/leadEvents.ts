import { Lead, LeadStreamEvent } from '../services/api';

const listeners = new Set<(event: LeadStreamEvent) => void>();

export const onLeadStreamEvent = (listener: (event: LeadStreamEvent) => void): (() => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

export const emitLeadStreamEvent = (event: LeadStreamEvent): void => {
  listeners.forEach((listener) => listener(event));
};

export const leadKey = (lead: Pick<Lead, '_id' | 'id'> | null | undefined): string =>
  String(lead?._id || lead?.id || '');

/**
 * Merges a real-time lead event directly into the Kanban board state with zero API re-fetches.
 */
export const applyLeadEventToKanban = (
  prev: Record<string, Lead[]>,
  event: LeadStreamEvent,
  defaultStage = 'NEW',
): Record<string, Lead[]> => {
  if (event.type === 'leads_refresh') return prev;

  if (event.type === 'lead_deleted' || event.type === 'lead_removed') {
    const targetId = event.lead_id;
    if (!targetId) return prev;
    let changed = false;
    const next: Record<string, Lead[]> = {};
    for (const [stageId, rows] of Object.entries(prev)) {
      const list = rows || [];
      const filtered = list.filter((item) => leadKey(item) !== targetId);
      if (filtered.length !== list.length) changed = true;
      next[stageId] = filtered;
    }
    return changed ? next : prev;
  }

  if (!('lead' in event) || !event.lead) return prev;
  const incoming = event.lead;
  const targetId = leadKey(incoming) || event.lead_id;
  if (!targetId) return prev;

  const stageKeys = Object.keys(prev);
  const next: Record<string, Lead[]> = {};
  let prevStage: string | null = null;

  for (const [stageId, rows] of Object.entries(prev)) {
    const list = rows || [];
    const idx = list.findIndex((item) => leadKey(item) === targetId);
    if (idx !== -1) prevStage = stageId;
    next[stageId] = list;
  }

  const fallbackStage = stageKeys[0] || defaultStage;
  const desiredStage = incoming.stage && (incoming.stage in next || stageKeys.length === 0) ? incoming.stage : fallbackStage;

  // Same stage and regular edit -> update in place to preserve board ordering
  if (prevStage === desiredStage && event.type === 'lead_updated' && !event.is_duplicate) {
    next[desiredStage] = next[desiredStage].map((item) =>
      leadKey(item) === targetId ? { ...item, ...incoming } : item,
    );
    return next;
  }

  // Remove from old stage (or existing position on duplicate re-inquiry) and prepend to target stage
  if (prevStage) {
    next[prevStage] = next[prevStage].filter((item) => leadKey(item) !== targetId);
  }
  const existing = next[desiredStage] || [];
  next[desiredStage] = [incoming, ...existing.filter((item) => leadKey(item) !== targetId)].slice(0, 300);
  return next;
};
