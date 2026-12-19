'use client';

import { useState } from 'react';
import styles from '@/app/home.module.css';

export default function HomeCloseConvergence() {
  const [view, setView] = useState<'clientvault' | 'manual'>('clientvault');

  const isGuided = view === 'clientvault';

  return (
    <div className={styles.convergenceCard}>
      <div className={styles.convergenceHead}>
        <div>
          <strong>Unresolved Exception Convergence</strong>
          <small>Illustrative month-end close progression across Day 1 to Day 6</small>
        </div>

        <div className={styles.convergenceToggle} role="tablist" aria-label="Close trajectory comparison">
          <button
            type="button"
            role="tab"
            aria-selected={isGuided}
            className={`${styles.convergenceBtn}${
              isGuided ? ` ${styles.convergenceBtnActive}` : ''
            }`}
            onClick={() => setView('clientvault')}
          >
            With ClientVault
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={!isGuided}
            className={`${styles.convergenceBtn}${
              !isGuided ? ` ${styles.convergenceBtnActive}` : ''
            }`}
            onClick={() => setView('manual')}
          >
            Manual Spreadsheets
          </button>
        </div>
      </div>

      <div className={styles.convergenceChartWrap}>
        <svg
          className={styles.convergenceChartSvg}
          viewBox="0 0 540 210"
          fill="none"
          role="img"
          aria-label={
            isGuided
              ? 'Chart showing rapid exception resolution and partner sign-off with ClientVault'
              : 'Chart showing delayed bottlenecked exception resolution with manual spreadsheets'
          }
        >
          <defs>
            <linearGradient id="cvAreaTeal" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#075E59" stopOpacity="0.22" />
              <stop offset="100%" stopColor="#075E59" stopOpacity="0" />
            </linearGradient>
            <linearGradient id="cvAreaCoral" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#C65B54" stopOpacity="0.18" />
              <stop offset="100%" stopColor="#C65B54" stopOpacity="0" />
            </linearGradient>
          </defs>

          {/* Horizontal reference grid */}
          <path d="M40 30 H515 M40 80 H515 M40 130 H515 M40 175 H515" stroke="#101D2C" strokeOpacity="0.08" />

          {/* Y-axis labels */}
          <text x="8" y="34" fill="#5D646B" fontSize="10" fontFamily="ui-monospace, monospace">100%</text>
          <text x="14" y="84" fill="#5D646B" fontSize="10" fontFamily="ui-monospace, monospace">66%</text>
          <text x="14" y="134" fill="#5D646B" fontSize="10" fontFamily="ui-monospace, monospace">33%</text>
          <text x="20" y="178" fill="#5D646B" fontSize="10" fontFamily="ui-monospace, monospace">0%</text>

          {/* X-axis day markers */}
          {['Day 1', 'Day 2', 'Day 3', 'Day 4', 'Day 5', 'Day 6'].map((d, i) => (
            <text
              key={d}
              x={55 + i * 88}
              y="196"
              fill="#5D646B"
              fontSize="10.5"
              fontFamily="ui-monospace, monospace"
            >
              {d}
            </text>
          ))}

          {/* Background comparison reference curve (muted) */}
          <path
            d="M55 34 C 130 42, 220 55, 310 88 C 390 116, 445 128, 505 142"
            stroke="#949CA6"
            strokeWidth="1.5"
            strokeDasharray="4 4"
          />

          {isGuided ? (
            <>
              <path
                d="M55 34 C 115 88, 175 132, 260 152 C 345 168, 420 172, 505 174 L 505 175 L 55 175 Z"
                fill="url(#cvAreaTeal)"
              />
              <path
                d="M55 34 C 115 88, 175 132, 260 152 C 345 168, 420 172, 505 174"
                stroke="#075E59"
                strokeWidth="2.8"
                strokeLinecap="round"
              />
              <circle cx="143" cy="112" r="4.5" fill="#FFFFFF" stroke="#075E59" strokeWidth="2.2" />
              <circle cx="260" cy="152" r="4.5" fill="#FFFFFF" stroke="#075E59" strokeWidth="2.2" />
              <circle cx="505" cy="174" r="5" fill="#075E59" />
              <rect x="274" y="114" width="214" height="28" rx="6" fill="#101D2C" />
              <text x="284" y="132" fill="#FFFFFF" fontSize="10.5" fontFamily="ui-monospace, monospace">
                Grouped evidence · Ready for sign-off
              </text>
            </>
          ) : (
            <>
              <path
                d="M55 34 C 130 42, 220 55, 310 88 C 390 116, 445 128, 505 142 L 505 175 L 55 175 Z"
                fill="url(#cvAreaCoral)"
              />
              <path
                d="M55 34 C 130 42, 220 55, 310 88 C 390 116, 445 128, 505 142"
                stroke="#C65B54"
                strokeWidth="2.8"
                strokeLinecap="round"
              />
              <circle cx="310" cy="88" r="4.5" fill="#FFFFFF" stroke="#C65B54" strokeWidth="2.2" />
              <circle cx="505" cy="142" r="5" fill="#C65B54" />
              <rect x="242" y="42" width="236" height="28" rx="6" fill="#93322C" />
              <text x="252" y="60" fill="#FFFFFF" fontSize="10.5" fontFamily="ui-monospace, monospace">
                Manual PDF chase &amp; spreadsheet drift
              </text>
            </>
          )}
        </svg>
      </div>

      <div className={styles.convergenceStats}>
        <div className={styles.convergenceStat}>
          <span>Exception Triage</span>
          <strong>{isGuided ? 'Grouped by root cause' : 'Row-by-row sheets'}</strong>
        </div>
        <div className={styles.convergenceStat}>
          <span>Evidence Lookup</span>
          <strong>{isGuided ? '1-click linked PDF' : 'Email & folder search'}</strong>
        </div>
        <div className={styles.convergenceStat}>
          <span>Partner Gate</span>
          <strong>{isGuided ? 'Audit-logged sign-off' : 'Unstructured sign-off'}</strong>
        </div>
      </div>
    </div>
  );
}
