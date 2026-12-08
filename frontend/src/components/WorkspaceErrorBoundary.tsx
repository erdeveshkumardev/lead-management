import React from 'react';
import { reportSupportEvent } from '../services/api';
import { AlertCircle } from 'lucide-react';

export class WorkspaceErrorBoundary extends React.Component<{ children: React.ReactNode; module: string; onSupport: () => void }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch() { reportSupportEvent('render_error', this.props.module); }
  render() {
    if (this.state.failed) return <div className="flex min-h-[40vh] flex-col items-center justify-center gap-3 text-center text-slate-600">
      <AlertCircle className="h-8 w-8 text-amber-600" /><h2 className="font-bold text-slate-900">This screen could not be displayed</h2>
      <p className="text-xs">Try opening it again, or report the issue to support.</p>
      <div className="flex gap-2"><button className="rounded-xl border px-3 py-2 text-xs font-bold" onClick={() => this.setState({failed:false})}>Try again</button><button className="rounded-xl bg-indigo-600 px-3 py-2 text-xs font-bold text-white" onClick={this.props.onSupport}>Open support</button></div>
    </div>;
    return this.props.children;
  }
}
