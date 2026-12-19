'use client';

import Link from 'next/link';
import { FormEvent, KeyboardEvent, useRef, useState } from 'react';
import styles from './contact-faq.module.css';

const scopingSteps = [
  {
    step: '01',
    title: 'Walkthrough of your close calendar',
    detail: 'Review how your team handles bank feeds, AP bills, and month-end exceptions.',
  },
  {
    step: '02',
    title: 'Defined pilot portfolio & scope',
    detail: 'Agree on selected client entities, data sources, and evaluation criteria.',
  },
  {
    step: '03',
    title: 'Local environment assessment',
    detail: 'Confirm firm-hosted deployment requirements before moving sensitive records.',
  },
];

const faqs = [
  {
    id: 'what-clientvault-does',
    question: 'What does ClientVault do?',
    answer:
      'ClientVault is a financial close and exception intelligence platform that helps accounting teams reconcile records across systems, investigate discrepancies with linked evidence, and track month-end close readiness across client portfolios.',
  },
  {
    id: 'who-should-use-clientvault',
    question: 'Who should use ClientVault?',
    answer:
      'ClientVault is built for accounting firms, bookkeeping practices, controllers, and senior review teams managing recurring reconciliations, open client queries, and multi-entity month-end close cycles.',
  },
  {
    id: 'how-reconciliation-works',
    question: 'How does financial reconciliation work?',
    answer:
      'ClientVault compares corresponding entries across general ledgers, bank statements, vendor invoices, payroll summaries, and payment settlement reports within one review process, surfacing matched, partially matched, and unmatched items together.',
  },
  {
    id: 'how-ai-identifies-exceptions',
    question: 'How does AI identify transaction exceptions?',
    answer:
      'The platform analyses relationships across uploaded or connected financial records to detect balance variances, unmatched payments, duplicate invoice references, timing differences, and missing supporting documents, grouping related discrepancies into structured exceptions.',
  },
  {
    id: 'human-control-over-approvals',
    question: 'Do accountants retain control over approvals?',
    answer:
      'Yes. ClientVault supports professional judgement and never silently posts journal entries or accounting adjustments. Automated workflows can route requests and prepare evidence, while authorised personnel retain final review and financial approval.',
  },
  {
    id: 'investigation-and-evidence',
    question: 'How do investigation and supporting evidence work?',
    answer:
      'Each flagged exception links directly to its underlying ledger entries, statement lines, and supporting documents alongside an explanation of why it was flagged and the required next action, so reviewers do not have to search across separate files.',
  },
  {
    id: 'audit-trails-and-oversight',
    question: 'How does ClientVault support audit trails and financial oversight?',
    answer:
      'Every exception assignment, evidence request, classification change, reviewer note, and approval decision is recorded chronologically with actor identity and period context, giving partners and auditors a traceable close record.',
  },
  {
    id: 'deployment-and-security',
    question: 'How is ClientVault deployed and how is firm data handled?',
    answer:
      'For initial evaluation and controlled pilots, ClientVault can be supplied as a locally runnable application within a firm-managed environment, allowing your team to assess the workflow without first moving sensitive records into a public cloud service.',
  },
  {
    id: 'request-demonstration',
    question: 'How can our firm request a demonstration?',
    answer:
      'Use the enquiry form above or email hello@clientvault.example with your firm name, approximate client portfolio size, and current reconciliation workflow. Our team will arrange a product walkthrough and discuss an appropriate pilot scope.',
  },
];

export default function Contact() {
  const [submitted, setSubmitted] = useState(false);
  const [copied, setCopied] = useState(false);
  const [formError, setFormError] = useState('');
  const [form, setForm] = useState({ name: '', firm: '', email: '', size: '', message: '' });
  const [openIds, setOpenIds] = useState<string[]>([]);
  const triggerRefs = useRef<(HTMLButtonElement | null)[]>([]);

  function buildSummaryText() {
    return `Name: ${form.name.trim()}\nFirm: ${form.firm.trim()}\nEmail: ${form.email.trim()}\nClient portfolio: ${form.size}\n\n${form.message.trim()}`;
  }

  function validateForm(): string | null {
    if (!form.name.trim() || !form.firm.trim() || !form.email.trim() || !form.size || !form.message.trim()) {
      return 'Complete all enquiry fields before preparing the message.';
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email.trim())) {
      return 'Enter a valid business email address.';
    }
    return null;
  }

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setFormError('');
    setCopied(false);

    const validationError = validateForm();
    if (validationError) {
      setFormError(validationError);
      return;
    }

    const subject = encodeURIComponent(`ClientVault enquiry — ${form.firm.trim()}`);
    const body = encodeURIComponent(buildSummaryText());
    window.location.href = `mailto:hello@clientvault.example?subject=${subject}&body=${body}`;
    setSubmitted(true);
  }

  async function copyEnquiry() {
    setFormError('');
    const validationError = validateForm();
    if (validationError) {
      setFormError(validationError);
      return;
    }
    try {
      await navigator.clipboard.writeText(buildSummaryText());
      setCopied(true);
    } catch {
      setFormError('Clipboard access was unavailable. Please use Prepare enquiry to open your mail client.');
    }
  }

  function toggleFaq(id: string) {
    setOpenIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  }

  function handleAccordionKeyDown(e: KeyboardEvent<HTMLButtonElement>, index: number) {
    const count = faqs.length;
    let nextIndex: number | null = null;
    if (e.key === 'ArrowDown') {
      nextIndex = (index + 1) % count;
    } else if (e.key === 'ArrowUp') {
      nextIndex = (index - 1 + count) % count;
    } else if (e.key === 'Home') {
      nextIndex = 0;
    } else if (e.key === 'End') {
      nextIndex = count - 1;
    }
    if (nextIndex !== null) {
      e.preventDefault();
      triggerRefs.current[nextIndex]?.focus();
    }
  }

  return (
    <div className={styles.contactPage}>
      {/* SECTION 01 — CONVERSION-FOCUSED SPLIT-SCREEN STAGE */}
      <section className={styles.heroSplitBand}>
        <div className={styles.heroGlow} aria-hidden="true" />
        <div className={`page-width ${styles.contactGrid}`}>
          <div>
            <div className="cv-eyebrow">
              <span className="cv-eyebrow-dot" />
              <span>Contact &amp; Pilot Scoping</span>
            </div>
            <h1 className={styles.contactTitle}>
              Start a
              <span>conversation.</span>
            </h1>
            <p className={styles.contactLede}>
              Tell us how your firm manages monthly close and reconciliations so we can arrange a walkthrough and scope a controlled evaluation.
            </p>

            <div className={styles.scopingList} aria-label="Pilot scoping process">
              {scopingSteps.map((item) => (
                <div key={item.step} className={styles.scopingItem}>
                  <span className={styles.scopingNum}>{item.step}</span>
                  <div>
                    <strong>{item.title}</strong>
                    <p>{item.detail}</p>
                  </div>
                </div>
              ))}
            </div>

            <div className={styles.contactMetaBox}>
              <div className={styles.contactMetaRow}>
                <span>GENERAL ENQUIRIES</span>
                <a href="mailto:hello@clientvault.example">hello@clientvault.example</a>
              </div>
              <div className={styles.contactMetaRow}>
                <span>RESPONSE PROCESS</span>
                <p>Enquiries are reviewed directly by the ClientVault team.</p>
              </div>
            </div>

            <p className={styles.privacyNote}>
              Do not submit bank statements, client records, or credentials through this form.
            </p>
          </div>

          <form className={styles.formCard} onSubmit={submit} noValidate>
            <div className={styles.formHead}>
              <h2 className={styles.formTitle}>Product &amp; pilot enquiry</h2>
              <span className="cv-pill cv-pill-teal">Direct mail draft</span>
            </div>

            <div className={styles.formGrid}>
              <label className={styles.fieldGroup}>
                <span>Your name</span>
                <input
                  className="cv-input"
                  required
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="Full name"
                />
              </label>

              <label className={styles.fieldGroup}>
                <span>Firm name</span>
                <input
                  className="cv-input"
                  required
                  value={form.firm}
                  onChange={(e) => setForm({ ...form, firm: e.target.value })}
                  placeholder="Accounting or bookkeeping firm"
                />
              </label>
            </div>

            <div className={styles.formGrid}>
              <label className={styles.fieldGroup}>
                <span>Business email</span>
                <input
                  className="cv-input"
                  required
                  type="email"
                  value={form.email}
                  onChange={(e) => setForm({ ...form, email: e.target.value })}
                  placeholder="name@firm.com"
                />
              </label>

              <label className={styles.fieldGroup}>
                <span>Approximate client portfolio</span>
                <select
                  className="cv-select"
                  required
                  value={form.size}
                  onChange={(e) => setForm({ ...form, size: e.target.value })}
                >
                  <option value="">Select portfolio size</option>
                  <option>1–10 clients</option>
                  <option>11–30 clients</option>
                  <option>31–75 clients</option>
                  <option>76–150 clients</option>
                  <option>More than 150 clients</option>
                </select>
              </label>
            </div>

            <label className={styles.fieldGroup}>
              <span>What would you like to discuss?</span>
              <textarea
                className="cv-textarea"
                required
                rows={5}
                value={form.message}
                onChange={(e) => setForm({ ...form, message: e.target.value })}
                placeholder="Briefly describe your current close and reconciliation process."
              />
            </label>

            {formError && (
              <p className={styles.formError} role="alert">
                {formError}
              </p>
            )}

            <div className={styles.formActions}>
              <button type="submit" className="cv-btn cv-btn-primary">
                Prepare enquiry <span aria-hidden="true">→</span>
              </button>
              <button type="button" className="cv-btn cv-btn-secondary" onClick={copyEnquiry}>
                {copied ? 'Summary copied' : 'Copy summary'}
              </button>
            </div>

            {submitted && (
              <p className={styles.formSuccess} role="status">
                Your email application should open with the enquiry details. Review the message and send it to complete your enquiry.
              </p>
            )}

            <p className={styles.formNote}>
              Submitting this form opens your email application. No information is transmitted to a ClientVault server by this form.
            </p>
          </form>
        </div>
      </section>

      {/* SECTION 02 — FREQUENTLY ASKED QUESTIONS */}
      <section className={styles.faqSection} aria-labelledby="contact-faqs-heading">
        <div className={`page-width ${styles.faqGrid}`}>
          <div>
            <div className="cv-eyebrow">
              <span className="cv-eyebrow-dot" />
              <span>Operational Clarity</span>
            </div>
            <h2 id="contact-faqs-heading" className={styles.faqHeading}>
              Frequently asked questions
            </h2>
            <p className={styles.faqSub}>
              Answers on reconciliation workflows, advisory AI boundaries, local evaluation, and audit logs.
            </p>
          </div>

          <div>
            <div className={styles.faqList}>
              {faqs.map((faq, index) => {
                const isOpen = openIds.includes(faq.id);
                const triggerId = `faq-trigger-${faq.id}`;
                const panelId = `faq-panel-${faq.id}`;

                return (
                  <div key={faq.id} className={styles.faqItem}>
                    <h3 className={styles.faqItemHeading}>
                      <button
                        ref={(el) => {
                          triggerRefs.current[index] = el;
                        }}
                        id={triggerId}
                        type="button"
                        className={styles.faqTrigger}
                        aria-expanded={isOpen}
                        aria-controls={panelId}
                        onClick={() => toggleFaq(faq.id)}
                        onKeyDown={(e) => handleAccordionKeyDown(e, index)}
                      >
                        <span>{faq.question}</span>
                        <svg
                          className={`${styles.chevron} ${isOpen ? styles.chevronOpen : ''}`}
                          width="18"
                          height="18"
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="1.9"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <path d="m6 9 6 6 6-6" />
                        </svg>
                      </button>
                    </h3>
                    <div
                      id={panelId}
                      role="region"
                      aria-labelledby={triggerId}
                      className={styles.faqPanel}
                      hidden={!isOpen}
                    >
                      <p>{faq.answer}</p>
                    </div>
                  </div>
                );
              })}
            </div>

            <div className={styles.moreWrap}>
              <Link href="/pricing" className="cv-inline-link">
                See pilot &amp; commercial FAQs <span aria-hidden="true">→</span>
              </Link>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
