import { Lead } from '../services/api';

const PREFS_KEY = 'lc_live_alert_prefs';

export interface LiveAlertPrefs {
  sound: boolean;
  desktop: boolean;
}

const DEFAULT_PREFS: LiveAlertPrefs = { sound: true, desktop: true };

export const loadLiveAlertPrefs = (): LiveAlertPrefs => {
  try {
    const raw = window.localStorage.getItem(PREFS_KEY);
    if (!raw) return DEFAULT_PREFS;
    const parsed = JSON.parse(raw);
    return {
      sound: typeof parsed?.sound === 'boolean' ? parsed.sound : true,
      desktop: typeof parsed?.desktop === 'boolean' ? parsed.desktop : true,
    };
  } catch {
    return DEFAULT_PREFS;
  }
};

export const saveLiveAlertPrefs = (prefs: LiveAlertPrefs): void => {
  try {
    window.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage quota / private mode restrictions
  }
};

export const desktopNotificationState = (): NotificationPermission | 'unsupported' => {
  if (typeof window === 'undefined' || typeof Notification === 'undefined') return 'unsupported';
  return Notification.permission;
};

export const requestDesktopNotificationPermission = async (): Promise<NotificationPermission | 'unsupported'> => {
  if (typeof window === 'undefined' || typeof Notification === 'undefined') return 'unsupported';
  if (Notification.permission !== 'default') return Notification.permission;
  try {
    return await Notification.requestPermission();
  } catch {
    return Notification.permission;
  }
};

let sharedAudioCtx: AudioContext | null = null;

/** Plays a short, pleasant two-note chime via Web Audio API (no external audio assets required). */
export const playLeadChime = (): void => {
  try {
    const Ctor = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return;
    if (!sharedAudioCtx) sharedAudioCtx = new Ctor();
    if (sharedAudioCtx.state === 'suspended') {
      void sharedAudioCtx.resume();
    }
    const now = sharedAudioCtx.currentTime;
    const notes = [
      { freq: 587.33, start: 0, dur: 0.14 },
      { freq: 880.0, start: 0.11, dur: 0.22 },
    ];
    for (const n of notes) {
      const osc = sharedAudioCtx.createOscillator();
      const gain = sharedAudioCtx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(n.freq, now + n.start);
      gain.gain.setValueAtTime(0.001, now + n.start);
      gain.gain.exponentialRampToValueAtTime(0.09, now + n.start + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, now + n.start + n.dur);
      osc.connect(gain);
      gain.connect(sharedAudioCtx.destination);
      osc.start(now + n.start);
      osc.stop(now + n.start + n.dur);
    }
  } catch {
    // browser may block audio before first user interaction
  }
};

export const formatSourceLabel = (source?: string): string => {
  const s = (source || 'manual').toLowerCase();
  if (s === 'facebook') return 'Meta / Facebook';
  if (s === 'indiamart') return 'IndiaMART';
  if (s === 'tradeindia') return 'TradeIndia';
  if (s === 'justdial') return 'Justdial';
  if (s === 'website') return 'Website';
  return s.charAt(0).toUpperCase() + s.slice(1);
};

export const showDesktopLeadNotification = (
  lead: Lead,
  isDuplicate: boolean,
  onSelect: () => void,
): void => {
  if (typeof window === 'undefined' || typeof Notification === 'undefined') return;
  if (Notification.permission !== 'granted') return;

  const title = isDuplicate
    ? `Re-inquiry: ${lead.full_name}`
    : `New Lead: ${lead.full_name}`;
  const parts = [
    formatSourceLabel(lead.source),
    lead.phone || lead.email || '',
    lead.product_inquired || '',
  ].filter(Boolean);

  try {
    const note = new Notification(title, {
      body: parts.join(' • ') || 'Open LeadCRM to view details',
      icon: '/favicon.png',
      tag: `lead-${lead._id || lead.id || 'new'}`,
    });
    note.onclick = () => {
      window.focus();
      note.close();
      onSelect();
    };
    window.setTimeout(() => note.close(), 10000);
  } catch {
    // ignore OS notification restrictions
  }
};
