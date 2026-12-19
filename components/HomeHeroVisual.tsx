'use client';

import { useState } from 'react';
import HomeLedgerPreview from './HomeLedgerPreview';
import styles from '@/app/home.module.css';

export default function HomeHeroVisual() {
  const [mode, setMode] = useState<'topology' | 'workbench'>('topology');

  return (
    <div className={styles.heroStage}>
      <div className={styles.heroStageTopbar}>
        <div className={styles.heroModeTabs} role="tablist" aria-label="Hero product view">
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'topology'}
            className={`${styles.heroModeBtn}${
              mode === 'topology' ? ` ${styles.heroModeBtnActive}` : ''
            }`}
            onClick={() => setMode('topology')}
          >
            Platform Topology
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'workbench'}
            className={`${styles.heroModeBtn}${
              mode === 'workbench' ? ` ${styles.heroModeBtnActive}` : ''
            }`}
            onClick={() => setMode('workbench')}
          >
            Live Workbench
          </button>
        </div>
        <span className="cv-demo-badge">Illustrative close view</span>
      </div>

      {mode === 'topology' ? (
        <div
          className={styles.heroBlueprintCard}
          role="region"
          aria-label="ClientVault Financial Close Intelligence Topology"
        >
          <div className={styles.blueprintCallouts}>
            <div className={styles.blueprintPin}>
              <span className={styles.blueprintPinDotTeal} aria-hidden="true" />
              <span>Cross-System Match</span>
            </div>
            <div className={styles.blueprintPin}>
              <span className={styles.blueprintPinDotCobalt} aria-hidden="true" />
              <span>Exception Lineage</span>
            </div>
            <div className={styles.blueprintPin}>
              <span className={styles.blueprintPinDotViolet} aria-hidden="true" />
              <span>Partner Gate</span>
            </div>
          </div>

          <div className={styles.blueprintDiagramWrap}>
            <svg
              className={styles.blueprintSvg}
              viewBox="0 0 600 320"
              fill="none"
              role="img"
              aria-label="Architectural diagram showing ledgers, bank statements, and vendor invoices converging through ClientVault reconciliation and exception lineage into partner sign-off"
            >
              <defs>
                <linearGradient id="cvPlaneA" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0%" stopColor="#075E59" stopOpacity="0.16" />
                  <stop offset="100%" stopColor="#25B3A9" stopOpacity="0.32" />
                </linearGradient>
                <linearGradient id="cvPlaneB" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0%" stopColor="#2859C5" stopOpacity="0.16" />
                  <stop offset="100%" stopColor="#7662A8" stopOpacity="0.28" />
                </linearGradient>
                <linearGradient id="cvCoreGrad" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0%" stopColor="#101D2C" />
                  <stop offset="100%" stopColor="#1B344D" />
                </linearGradient>
              </defs>

              {/* Precision architectural grid lines */}
              <path
                d="M40 64 H560 M40 160 H560 M40 256 H560"
                stroke="#101D2C"
                strokeOpacity="0.06"
                strokeDasharray="3 4"
              />

              {/* Left Source Planes */}
              <g>
                <rect
                  x="16"
                  y="36"
                  width="158"
                  height="56"
                  rx="10"
                  fill="#FFFFFF"
                  stroke="#101D2C"
                  strokeOpacity="0.14"
                />
                <circle cx="34" cy="64" r="5" fill="#25B3A9" />
                <text x="48" y="60" fill="#101D2C" fontSize="11.5" fontWeight="600" fontFamily="ui-monospace, monospace">
                  GL EXTRACT
                </text>
                <text x="48" y="76" fill="#5D646B" fontSize="10.5" fontFamily="system-ui, sans-serif">
                  JE-4388 · GL 2140
                </text>

                <rect
                  x="16"
                  y="132"
                  width="158"
                  height="56"
                  rx="10"
                  fill="#FFFFFF"
                  stroke="#101D2C"
                  strokeOpacity="0.14"
                />
                <circle cx="34" cy="160" r="5" fill="#2859C5" />
                <text x="48" y="156" fill="#101D2C" fontSize="11.5" fontWeight="600" fontFamily="ui-monospace, monospace">
                  BANK FEED
                </text>
                <text x="48" y="172" fill="#5D646B" fontSize="10.5" fontFamily="system-ui, sans-serif">
                  UTR-449018 · Cleared
                </text>

                <rect
                  x="16"
                  y="228"
                  width="158"
                  height="56"
                  rx="10"
                  fill="#FFFFFF"
                  stroke="#101D2C"
                  strokeOpacity="0.14"
                />
                <circle cx="34" cy="256" r="5" fill="#7662A8" />
                <text x="48" y="252" fill="#101D2C" fontSize="11.5" fontWeight="600" fontFamily="ui-monospace, monospace">
                  INVOICE PDF
                </text>
                <text x="48" y="268" fill="#5D646B" fontSize="10.5" fontFamily="system-ui, sans-serif">
                  INV-8821 · ₹ 86,250
                </text>
              </g>

              {/* Connecting Conduits */}
              <path
                d="M174 64 C212 64, 212 144, 240 144"
                stroke="#075E59"
                strokeWidth="1.75"
                strokeOpacity="0.55"
              />
              <path
                d="M174 160 L240 160"
                stroke="#2859C5"
                strokeWidth="1.75"
                strokeOpacity="0.65"
              />
              <path
                d="M174 256 C212 256, 212 176, 240 176"
                stroke="#7662A8"
                strokeWidth="1.75"
                strokeOpacity="0.65"
              />

              {/* Central Layered Geometric Verification Engine */}
              <g transform="translate(240, 62)">
                <rect
                  x="16"
                  y="14"
                  width="156"
                  height="168"
                  rx="16"
                  fill="url(#cvPlaneB)"
                  stroke="#7662A8"
                  strokeOpacity="0.32"
                />
                <rect
                  x="8"
                  y="7"
                  width="156"
                  height="168"
                  rx="16"
                  fill="url(#cvPlaneA)"
                  stroke="#075E59"
                  strokeOpacity="0.35"
                />
                <rect
                  x="0"
                  y="0"
                  width="156"
                  height="168"
                  rx="16"
                  fill="url(#cvCoreGrad)"
                  stroke="rgba(255,255,255,0.22)"
                />
                <text x="16" y="28" fill="#25B3A9" fontSize="10" fontWeight="700" fontFamily="ui-monospace, monospace">
                  CLIENTVAULT ENGINE
                </text>
                <text x="16" y="50" fill="#FFFFFF" fontSize="14" fontWeight="600" fontFamily="system-ui, sans-serif">
                  Lineage &amp; Match
                </text>

                <rect x="16" y="66" width="124" height="32" rx="7" fill="rgba(255,255,255,0.08)" stroke="rgba(255,255,255,0.14)" />
                <text x="25" y="80" fill="#7EE8DF" fontSize="10" fontWeight="600" fontFamily="ui-monospace, monospace">
                  EX-2041 GROUPED
                </text>
                <text x="25" y="92" fill="rgba(255,255,255,0.72)" fontSize="9.5" fontFamily="system-ui, sans-serif">
                  2 postings vs 1 PDF
                </text>

                <rect x="16" y="106" width="124" height="44" rx="7" fill="rgba(118,98,168,0.2)" stroke="rgba(196,182,230,0.35)" />
                <text x="25" y="122" fill="#E3D9FF" fontSize="10" fontWeight="600" fontFamily="ui-monospace, monospace">
                  ADVISORY CAUSE
                </text>
                <text x="25" y="136" fill="rgba(255,255,255,0.86)" fontSize="9.5" fontFamily="system-ui, sans-serif">
                  Duplicate batch import
                </text>
              </g>

              {/* Output Conduit to Partner Gate */}
              <path
                d="M412 146 H452"
                stroke="#075E59"
                strokeWidth="2"
                strokeDasharray="4 3"
              />
              <circle cx="452" cy="146" r="3.5" fill="#075E59" />

              {/* Right Governance Output Cards */}
              <g>
                <rect
                  x="456"
                  y="72"
                  width="126"
                  height="74"
                  rx="11"
                  fill="#FFFFFF"
                  stroke="#075E59"
                  strokeOpacity="0.35"
                />
                <text x="470" y="94" fill="#075E59" fontSize="10" fontWeight="700" fontFamily="ui-monospace, monospace">
                  PARTNER GATE
                </text>
                <text x="470" y="114" fill="#101D2C" fontSize="12.5" fontWeight="600" fontFamily="system-ui, sans-serif">
                  Human Sign-off
                </text>
                <text x="470" y="131" fill="#5D646B" fontSize="10" fontFamily="system-ui, sans-serif">
                  Dual-actor verified
                </text>

                <rect
                  x="456"
                  y="164"
                  width="126"
                  height="74"
                  rx="11"
                  fill="#FFFFFF"
                  stroke="#101D2C"
                  strokeOpacity="0.16"
                />
                <text x="470" y="186" fill="#2859C5" fontSize="10" fontWeight="700" fontFamily="ui-monospace, monospace">
                  AUDIT LOG
                </text>
                <text x="470" y="206" fill="#101D2C" fontSize="12.5" fontWeight="600" fontFamily="system-ui, sans-serif">
                  Hash Chain
                </text>
                <text x="470" y="223" fill="#5D646B" fontSize="10" fontFamily="system-ui, sans-serif">
                  Append-only trail
                </text>
              </g>
            </svg>
          </div>

          <div className={styles.blueprintTelemetry}>
            <div className={styles.telemetryTile}>
              <span>Source Provenance</span>
              <strong>100% Hash-Linked</strong>
            </div>
            <div className={styles.telemetryTile}>
              <span>Advisory AI Scope</span>
              <strong>Zero Auto-Postings</strong>
            </div>
            <div className={styles.telemetryTile}>
              <span>Close Control</span>
              <strong>Partner Approval</strong>
            </div>
          </div>
        </div>
      ) : (
        <HomeLedgerPreview />
      )}
    </div>
  );
}
