import React from 'react';

interface ClientVaultMarkProps {
  size?: number;
  tone?: 'dark' | 'light';
  className?: string;
}

export function ClientVaultMark({
  size = 28,
  tone = 'dark',
  className = '',
}: ClientVaultMarkProps) {
  const frameColor = tone === 'dark' ? '#FFFFFF' : '#101D2C';
  const accentColor = tone === 'dark' ? '#25B3A9' : '#075E59';
  const containerBg = tone === 'dark' ? 'rgba(255, 255, 255, 0.08)' : '#EAE9E2';
  const containerBorder = tone === 'dark' ? 'rgba(255, 255, 255, 0.16)' : 'rgba(16, 29, 44, 0.14)';

  return (
    <span
      className={className}
      aria-hidden="true"
      style={{
        display: 'inline-grid',
        placeItems: 'center',
        width: size,
        height: size,
        borderRadius: Math.round(size * 0.27),
        background: containerBg,
        border: `1px solid ${containerBorder}`,
        color: frameColor,
        flexShrink: 0,
      }}
    >
      <svg
        width={Math.round(size * 0.64)}
        height={Math.round(size * 0.64)}
        viewBox="0 0 24 24"
        fill="none"
      >
        <rect
          x="2.5"
          y="2.5"
          width="19"
          height="19"
          rx="4.25"
          stroke="currentColor"
          strokeWidth="1.8"
        />
        <path
          d="M14.75 7.5H9.25C8.2835 7.5 7.5 8.2835 7.5 9.25V14.75C7.5 15.7165 8.2835 16.5 9.25 16.5H14.75"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
        />
        <rect x="11" y="10.5" width="6.5" height="3" rx="1.2" fill={accentColor} />
      </svg>
    </span>
  );
}

interface ClientVaultLogoProps {
  tone?: 'dark' | 'light';
  size?: number;
  showSub?: boolean;
  className?: string;
}

export default function ClientVaultLogo({
  tone = 'dark',
  size = 30,
  showSub = false,
  className = '',
}: ClientVaultLogoProps) {
  const textColor = tone === 'dark' ? '#FFFFFF' : '#101D2C';
  const subColor = tone === 'dark' ? 'rgba(255, 255, 255, 0.68)' : '#5D646B';

  return (
    <span
      className={className}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 10,
        color: textColor,
        flexShrink: 0,
      }}
    >
      <ClientVaultMark size={size} tone={tone} />
      <span style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.1 }}>
        <span
          style={{
            fontSize: size >= 30 ? 17 : 15.5,
            fontWeight: 600,
            letterSpacing: '-0.025em',
            color: textColor,
          }}
        >
          ClientVault
        </span>
        {showSub && (
          <span
            style={{
              fontSize: 10.5,
              fontWeight: 500,
              letterSpacing: '0.02em',
              color: subColor,
              marginTop: 2,
            }}
          >
            Financial Intelligence
          </span>
        )}
      </span>
    </span>
  );
}

export function ClientVaultSignature({ className = '' }: { className?: string }) {
  return (
    <span className={`footer-signature-lockup ${className}`} aria-label="ClientVault">
      <svg
        className="footer-signature-mark"
        viewBox="0 0 24 24"
        fill="none"
        aria-hidden="true"
      >
        <rect
          x="2.5"
          y="2.5"
          width="19"
          height="19"
          rx="4.25"
          stroke="currentColor"
          strokeWidth="1.65"
        />
        <path
          d="M14.75 7.5H9.25C8.2835 7.5 7.5 8.2835 7.5 9.25V14.75C7.5 15.7165 8.2835 16.5 9.25 16.5H14.75"
          stroke="currentColor"
          strokeWidth="1.65"
          strokeLinecap="round"
        />
        <rect x="11" y="10.5" width="6.5" height="3" rx="1.2" fill="#075E59" />
      </svg>
      <span className="footer-signature-text">ClientVault</span>
    </span>
  );
}
