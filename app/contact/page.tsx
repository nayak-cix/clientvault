'use client';
import Link from 'next/link';
import { FormEvent, KeyboardEvent, useRef, useState } from 'react';
import styles from './contact-faq.module.css';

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
  const [form, setForm] = useState({ name: '', firm: '', email: '', size: '', message: '' });
  const [openIds, setOpenIds] = useState<string[]>([]);
  const triggerRefs = useRef<(HTMLButtonElement | null)[]>([]);

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const subject = encodeURIComponent(`ClientVault enquiry — ${form.firm}`);
    const body = encodeURIComponent(`Name: ${form.name}\nFirm: ${form.firm}\nEmail: ${form.email}\nClient portfolio: ${form.size}\n\n${form.message}`);
    window.location.href = `mailto:hello@clientvault.example?subject=${subject}&body=${body}`;
    setSubmitted(true);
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

  return <>
    <section className="page-hero page-width"><p className="section-number">CONTACT / 01</p><h1>Start a<br /><span>conversation.</span></h1><p className="page-hero-lede">Tell us how your firm manages monthly close, reconciliations and unresolved exceptions. We can assess whether ClientVault is suitable for a controlled evaluation.</p></section>
    <section className="contact-section page-width"><div className="contact-information"><p className="section-number">PRODUCT ENQUIRIES</p><h2>Discuss your<br /><span>operating requirements.</span></h2><p>Use this form for product discussions, pilot enquiries, deployment questions and commercial scope.</p><div className="contact-detail"><span>GENERAL ENQUIRIES</span><a href="mailto:hello@clientvault.example">hello@clientvault.example</a></div><div className="contact-detail"><span>RESPONSE</span><p>Enquiries are reviewed by the ClientVault team.</p></div><p className="muted-copy contact-privacy">Please do not submit bank statements, customer records, credentials or other confidential financial information through this contact form.</p></div>
      <form className="contact-form" onSubmit={submit}><div className="form-heading"><span>ENQUIRY FORM</span><span>ALL FIELDS REQUIRED</span></div><label>Your name<input required value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder="Full name" /></label><label>Firm name<input required value={form.firm} onChange={e => setForm({ ...form, firm: e.target.value })} placeholder="Accounting or bookkeeping firm" /></label><label>Business email<input required type="email" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} placeholder="name@firm.com" /></label><label>Approximate client portfolio<select required value={form.size} onChange={e => setForm({ ...form, size: e.target.value })}><option value="">Select portfolio size</option><option>1–10 clients</option><option>11–30 clients</option><option>31–75 clients</option><option>76–150 clients</option><option>More than 150 clients</option></select></label><label>What would you like to discuss?<textarea required rows={5} value={form.message} onChange={e => setForm({ ...form, message: e.target.value })} placeholder="Briefly describe your current close and reconciliation process." /></label><button type="submit" className="button button-primary">Prepare enquiry <span>↗</span></button>{submitted && <p className="form-confirmation">Your email application should open with the enquiry details. Review the message and send it to complete your enquiry.</p>}<p className="form-disclaimer">Submitting this form opens your email application. No information is transmitted to a ClientVault server by this demonstration form.</p></form>
    </section>

    <section className={styles.faqSection} aria-labelledby="contact-faqs-heading">
      <div className={`page-width ${styles.faqGrid}`}>
        <h2 id="contact-faqs-heading" className={styles.faqHeading}>FAQs</h2>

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
            <Link href="/pricing" className={styles.moreLink}>
              See more frequently asked questions
            </Link>
          </div>
        </div>
      </div>
    </section>
  </>;
}
