import React from 'react';
import { ArrowLeft, ShieldCheck } from 'lucide-react';

export const PrivacyPolicyPage: React.FC = () => {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-200 px-4 py-10 font-sans">
      <main className="max-w-3xl mx-auto bg-slate-900/90 border border-slate-800 rounded-2xl p-6 sm:p-10 shadow-2xl space-y-6">
        <div className="flex items-center justify-between gap-4 flex-wrap">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-indigo-500/10 border border-indigo-500/25 text-indigo-300 text-xs font-bold">
            <ShieldCheck className="h-3.5 w-3.5" />
            <span>LeadCRM</span>
          </div>
          <a
            href="/"
            className="inline-flex items-center gap-1.5 text-xs font-bold text-indigo-400 hover:text-indigo-300 transition-colors"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>Back to Sign In</span>
          </a>
        </div>

        <div>
          <h1 className="text-2xl sm:text-3xl font-extrabold text-white tracking-tight">Privacy Policy</h1>
          <p className="text-xs text-slate-400 mt-1">Last updated: November 2026</p>
        </div>

        <p className="text-sm text-slate-300 leading-relaxed">
          This Privacy Policy explains how <strong>LeadCRM</strong> (&ldquo;we&rdquo;, &ldquo;our&rdquo;, or
          &ldquo;the Platform&rdquo;) collects, uses, stores, and protects information when organizations and their
          authorized team members use our lead management, CRM, and GST billing application, including integrations
          with Meta (Facebook and Instagram Lead Ads).
        </p>

        <section className="space-y-2">
          <h2 className="text-base font-bold text-white border-b border-slate-800 pb-1.5">1. Information We Collect</h2>
          <ul className="list-disc pl-5 space-y-1.5 text-sm text-slate-300">
            <li>
              <strong>Account &amp; Authentication Data:</strong> Full name, business email address, role, permissions,
              and security audit logs (login timestamps, IP address, and browser user-agent). Passwords are stored using
              Argon2id hashing and are never stored in plain text.
            </li>
            <li>
              <strong>Lead &amp; Customer Inquiry Data:</strong> Contact details (name, phone number, email address,
              company name, city/state, product interest, and inquiry messages) submitted through connected lead sources
              or entered manually by your team.
            </li>
            <li>
              <strong>Billing &amp; Business Records:</strong> Quotations, tax invoices, GSTIN details, product
              catalogs, and payment records managed by each company workspace.
            </li>
            <li>
              <strong>Session Cookies:</strong> Strictly necessary <code className="px-1.5 py-0.5 rounded bg-slate-800 text-indigo-200 text-xs">HttpOnly</code> authentication
              cookies used solely to maintain secure user sessions. We do not use advertising or third-party tracking cookies.
            </li>
          </ul>
        </section>

        <section className="space-y-2">
          <h2 className="text-base font-bold text-white border-b border-slate-800 pb-1.5">2. Meta (Facebook &amp; Instagram) Lead Ads Integration</h2>
          <p className="text-sm text-slate-300 leading-relaxed">
            When a company administrator connects a Facebook Page using <strong>Connect with Facebook</strong>, we
            request only the permissions required to sync Lead Ads into their private CRM workspace:
          </p>
          <ul className="list-disc pl-5 space-y-1.5 text-sm text-slate-300">
            <li><code className="px-1.5 py-0.5 rounded bg-slate-800 text-indigo-200 text-xs">pages_show_list</code> &mdash; To list the Facebook Pages managed by the administrator so they can choose which Page to connect.</li>
            <li><code className="px-1.5 py-0.5 rounded bg-slate-800 text-indigo-200 text-xs">pages_read_engagement</code> &amp; <code className="px-1.5 py-0.5 rounded bg-slate-800 text-indigo-200 text-xs">pages_manage_metadata</code> &mdash; To subscribe the selected Page to real-time lead webhook notifications.</li>
            <li><code className="px-1.5 py-0.5 rounded bg-slate-800 text-indigo-200 text-xs">leads_retrieval</code> &amp; <code className="px-1.5 py-0.5 rounded bg-slate-800 text-indigo-200 text-xs">pages_manage_ads</code> &mdash; To securely fetch Lead Ad form submissions generated from your Meta ad campaigns into your CRM pipeline.</li>
          </ul>
          <p className="text-sm text-slate-300 leading-relaxed">
            Page access tokens obtained through Meta OAuth are encrypted at rest before storage and are used exclusively
            to retrieve leads for the authorized company workspace.
          </p>
        </section>

        <section className="space-y-2">
          <h2 className="text-base font-bold text-white border-b border-slate-800 pb-1.5">3. How We Use Information</h2>
          <ul className="list-disc pl-5 space-y-1.5 text-sm text-slate-300">
            <li>To authenticate users, enforce role-based access control, and protect workspaces against unauthorized access.</li>
            <li>To capture, organize, and track sales leads, follow-ups, and conversions across your team.</li>
            <li>To generate GST-compliant quotations and invoices.</li>
            <li>To send optional transactional notifications (such as password resets or lead alerts) when configured.</li>
          </ul>
        </section>

        <section className="space-y-2">
          <h2 className="text-base font-bold text-white border-b border-slate-800 pb-1.5">4. Data Isolation &amp; Security</h2>
          <p className="text-sm text-slate-300 leading-relaxed">
            The Platform enforces strict workspace data isolation so each organization&rsquo;s leads, invoices, and
            integration credentials remain completely separate from other organizations. Sensitive integration tokens,
            webhook secrets, and credentials are encrypted at rest using authenticated symmetric encryption.
          </p>
        </section>

        <p className="text-sm text-slate-300 leading-relaxed">For the shared Meta integration, lead submissions are retrieved only for the company workspace that authorized the Facebook Page. Platform administrators can view limited delivery diagnostics, not contact details or full Graph API payloads in the integration monitoring interface. Unmapped notifications are not enriched with customer details. Diagnostic records expire after 7 days for unmapped events and 30 days for authorized events. These periods apply to diagnostics, not CRM leads.</p>

        <section className="space-y-2">
          <h2 className="text-base font-bold text-white border-b border-slate-800 pb-1.5">5. Data Sharing</h2>
          <p className="text-sm text-slate-300 leading-relaxed">
            We do <strong>not</strong> sell, rent, or trade your personal data or lead data with third parties. Data is
            processed solely for operating your organization&rsquo;s CRM and billing workflows.
          </p>
        </section>

        <section className="space-y-2">
          <h2 className="text-base font-bold text-white border-b border-slate-800 pb-1.5">6. Data Retention &amp; Deletion Instructions</h2>
          <ul className="list-disc pl-5 space-y-1.5 text-sm text-slate-300">
            <li>
              <strong>Disconnecting Meta / Facebook:</strong> A company administrator can disconnect their Facebook Page
              at any time from <strong>Settings &rarr; Integrations &rarr; Disconnect</strong>. Doing so immediately
              removes the stored Page access token and stops new imports through that connection. Previously imported leads are not deleted by disconnecting.
            </li>
            <li>
              <strong>Account &amp; Lead Data Deletion:</strong> Users or company administrators may request deactivation
              or deletion of their workspace data by contacting their organization administrator or the platform administrator.
            </li>
          </ul>
        </section>

        <footer className="pt-4 border-t border-slate-800 flex items-center justify-between text-xs text-slate-500">
          <span>&copy; LeadCRM</span>
          <a href="/" className="text-indigo-400 hover:text-indigo-300 font-semibold">Return to Sign In</a>
        </footer>
      </main>
    </div>
  );
};
