import React, { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { MoreVertical, Receipt, Trash2 } from 'lucide-react';

interface Props {
  customerName: string;
  onConvert?: () => void;
  onDelete?: () => void;
}

/** Render outside the scrollable table so the last row's actions never get clipped. */
export function LeadActionsMenu({ customerName, onConvert, onDelete }: Props) {
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const [position, setPosition] = useState<{ left: number; top: number } | null>(null);
  const open = position !== null;

  const close = (restoreFocus = false) => {
    setPosition(null);
    if (restoreFocus) trigger.current?.focus();
  };

  useEffect(() => {
    if (!open) return;
    menu.current?.querySelector<HTMLButtonElement>('button')?.focus({ preventScroll: true });
    const outside = (event: PointerEvent) => {
      if (!trigger.current?.contains(event.target as Node) && !menu.current?.contains(event.target as Node)) close();
    };
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        close(true);
      }
    };
    const dismiss = () => close();
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', keydown);
    window.addEventListener('resize', dismiss);
    document.addEventListener('scroll', dismiss, true);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', keydown);
      window.removeEventListener('resize', dismiss);
      document.removeEventListener('scroll', dismiss, true);
    };
  }, [open]);

  const toggle = () => {
    if (open) return close();
    const rect = trigger.current?.getBoundingClientRect();
    if (!rect) return;
    const width = Math.min(176, window.innerWidth - 16);
    const height = (Number(Boolean(onConvert)) + Number(Boolean(onDelete))) * 36 + 12;
    setPosition({
      left: Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8)),
      top: Math.max(8, rect.bottom + height + 6 <= window.innerHeight - 8
        ? rect.bottom + 6 : rect.top - height - 6),
    });
  };

  if (!onConvert && !onDelete) return <span className="text-slate-400">—</span>;

  return (
    <>
      <button ref={trigger} type="button" onClick={toggle}
        aria-label={`Actions for ${customerName}`} title="Lead actions"
        aria-expanded={open} aria-controls={open ? menuId : undefined}
        className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 hover:bg-slate-100 hover:text-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-500">
        <MoreVertical className="h-4 w-4" aria-hidden="true" />
      </button>
      {position && createPortal(
        <div ref={menu} id={menuId} role="group" aria-label="Lead actions"
          onClick={(event) => event.stopPropagation()}
          onBlur={(event) => {
            const target = event.relatedTarget as Node | null;
            if (target && !menu.current?.contains(target) && !trigger.current?.contains(target)) close();
          }}
          style={{ position: 'fixed', left: position.left, top: position.top, width: 'min(176px, calc(100vw - 16px))', zIndex: 45 }}
          className="rounded-xl border border-slate-200 bg-white p-1 shadow-xl text-left text-xs text-slate-700">
          {onConvert && <button type="button" onClick={() => { close(); onConvert(); }}
            className="flex h-9 w-full items-center gap-2 rounded-lg px-2.5 font-semibold hover:bg-blue-50 hover:text-blue-700 focus-visible:bg-blue-50 focus-visible:outline-none">
            <Receipt className="h-4 w-4 shrink-0" aria-hidden="true" /> Convert to Bill
          </button>}
          {onDelete && <button type="button" onClick={() => { close(); onDelete(); }}
            className="flex h-9 w-full items-center gap-2 rounded-lg px-2.5 font-semibold text-rose-600 hover:bg-rose-50 focus-visible:bg-rose-50 focus-visible:outline-none">
            <Trash2 className="h-4 w-4 shrink-0" aria-hidden="true" /> Delete
          </button>}
        </div>, document.body)}
    </>
  );
}
