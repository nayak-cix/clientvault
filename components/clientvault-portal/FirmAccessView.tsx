'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import styles from './portal.module.css';
import ClientVaultLogo from '@/components/ClientVaultLogo';
import {
  ApiError,
  BackendUnavailableError,
  loginWithPassword,
  recoverMfaWithCode,
  requestPasswordReset,
  verifyMfaTotp,
} from '@/lib/api';

type AuthStep = 'credentials' | 'mfa' | 'recovery' | 'reset';

export default function FirmAccessView() {
  const router = useRouter();
  const [step, setStep] = useState<AuthStep>('credentials');
  const [firmId, setFirmId] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [mfaCode, setMfaCode] = useState('');
  const [recoveryCode, setRecoveryCode] = useState('');
  const [resetEmail, setResetEmail] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [standalonePreviewAvailable, setStandalonePreviewAvailable] = useState(false);

  async function submitCredentials(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError('');
    setNotice('');
    setStandalonePreviewAvailable(false);

    const trimmedEmail = email.trim();
    if (!trimmedEmail || !password) {
      setError('Enter your work email and password to continue.');
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmedEmail)) {
      setError('Enter a valid work email address.');
      return;
    }

    setBusy(true);
    try {
      const session = await loginWithPassword({
        email: trimmedEmail,
        password,
        firm_identifier: firmId.trim() || undefined,
        remember_me: remember,
      });

      if (session.mfa_required) {
        setStep('mfa');
        setNotice('Two-factor authentication is required for this firm account.');
        return;
      }

      router.push('/dashboard');
    } catch (err) {
      if (err instanceof BackendUnavailableError) {
        setStandalonePreviewAvailable(true);
        setError(
          'Live firm authentication server is unreachable in this standalone preview. Use the Demonstration Workbench below to inspect the UI with illustrative records.'
        );
      } else if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError('Unable to complete sign-in. Verify your connection and try again.');
      }
    } finally {
      setBusy(false);
    }
  }

  async function submitMfa(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError('');
    const cleaned = mfaCode.replace(/\s+/g, '');
    if (!/^\d{6}$/.test(cleaned)) {
      setError('Enter the 6-digit verification code from your authenticator app.');
      return;
    }

    setBusy(true);
    try {
      await verifyMfaTotp(cleaned);
      router.push('/dashboard');
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError('Verification failed. Confirm the current code and try again.');
      }
    } finally {
      setBusy(false);
    }
  }

  async function submitRecovery(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError('');
    const cleaned = recoveryCode.trim();
    if (cleaned.length < 6) {
      setError('Enter a valid single-use recovery code.');
      return;
    }

    setBusy(true);
    try {
      await recoverMfaWithCode(cleaned);
      router.push('/dashboard');
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError('Recovery code could not be verified.');
      }
    } finally {
      setBusy(false);
    }
  }

  async function submitReset(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError('');
    setNotice('');
    const trimmed = resetEmail.trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed)) {
      setError('Enter a valid work email address.');
      return;
    }

    setBusy(true);
    try {
      const msg = await requestPasswordReset(trimmed);
      setNotice(msg);
    } catch (err) {
      if (err instanceof BackendUnavailableError) {
        setNotice(
          'Live password reset service is unavailable in standalone preview. Contact your firm administrator or email support@clientvault.example.'
        );
      } else if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError('Unable to submit password reset request.');
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className={styles.loginPage}>
      <div className={styles.loginTopBar}>
        <Link className={styles.loginBrand} href="/" aria-label="ClientVault home">
          <ClientVaultLogo tone="light" size={30} />
        </Link>
        <Link className={styles.loginBackLink} href="/">
          Return to overview
        </Link>
      </div>

      <section className={styles.loginCenter} aria-labelledby="login-title">
        <div className={styles.loginCard}>
          {step === 'credentials' && (
            <>
              <div className={styles.loginIntro}>
                <h1 id="login-title">Firm access</h1>
                <p>Sign in to your financial close and exception workbench.</p>
              </div>

              <form className={styles.loginForm} onSubmit={submitCredentials} noValidate>
                <div className={styles.fieldGroup}>
                  <label className={styles.fieldLabel} htmlFor="firmId">
                    Firm identifier <span className={styles.optionalTag}>Optional</span>
                  </label>
                  <input
                    className={styles.field}
                    id="firmId"
                    name="firmId"
                    value={firmId}
                    onChange={(e) => setFirmId(e.target.value)}
                    placeholder="e.g. ARBOR-CO (required if multi-firm)"
                    autoComplete="organization"
                  />
                </div>

                <div className={styles.fieldGroup}>
                  <label className={styles.fieldLabel} htmlFor="email">
                    Work email
                  </label>
                  <input
                    className={styles.field}
                    id="email"
                    name="email"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="name@firm.com"
                    autoComplete="username"
                    required
                  />
                </div>

                <div className={styles.fieldGroup}>
                  <label className={styles.fieldLabel} htmlFor="password">
                    Password
                  </label>
                  <div className={styles.passwordWrap}>
                    <input
                      className={styles.field}
                      id="password"
                      name="password"
                      type={showPassword ? 'text' : 'password'}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="Enter your password"
                      autoComplete="current-password"
                      required
                    />
                    <button
                      type="button"
                      className={styles.showPassword}
                      onClick={() => setShowPassword(!showPassword)}
                      aria-label={showPassword ? 'Hide password' : 'Show password'}
                    >
                      {showPassword ? 'Hide' : 'Show'}
                    </button>
                  </div>
                </div>

                <div className={styles.formMeta}>
                  <label className={styles.remember}>
                    <input
                      type="checkbox"
                      checked={remember}
                      onChange={(e) => setRemember(e.target.checked)}
                    />
                    <span>Keep me signed in</span>
                  </label>
                  <button
                    type="button"
                    className={styles.textLinkBtn}
                    onClick={() => {
                      setError('');
                      setNotice('');
                      setResetEmail(email);
                      setStep('reset');
                    }}
                  >
                    Forgot password?
                  </button>
                </div>

                {error && (
                  <p className={styles.formError} role="alert">
                    {error}
                  </p>
                )}

                <button className={styles.primaryButton} type="submit" disabled={busy}>
                  {busy ? 'Verifying access…' : 'Sign in to firm workspace'}
                </button>
              </form>

              <div className={styles.demoAccessBox}>
                <div>
                  <strong>Interactive demonstration workbench</strong>
                  <p>
                    Inspect the close control, reconciliation, and exception workflows using clearly labelled illustrative data.
                  </p>
                </div>
                <Link
                  href="/dashboard?mode=demo"
                  className={
                    standalonePreviewAvailable
                      ? styles.primaryButton
                      : styles.secondaryLinkButton
                  }
                >
                  Open demonstration workbench
                </Link>
              </div>
            </>
          )}

          {step === 'mfa' && (
            <>
              <div className={styles.loginIntro}>
                <h1 id="login-title">Authenticator verification</h1>
                <p>Enter the 6-digit code generated by your authenticator application.</p>
              </div>

              <form className={styles.loginForm} onSubmit={submitMfa} noValidate>
                <div className={styles.fieldGroup}>
                  <label className={styles.fieldLabel} htmlFor="mfaCode">
                    Verification code
                  </label>
                  <input
                    className={`${styles.field} ${styles.codeInput}`}
                    id="mfaCode"
                    inputMode="numeric"
                    maxLength={6}
                    value={mfaCode}
                    onChange={(e) => setMfaCode(e.target.value)}
                    placeholder="000000"
                    autoComplete="one-time-code"
                    required
                  />
                </div>

                {notice && <p className={styles.formNotice}>{notice}</p>}
                {error && (
                  <p className={styles.formError} role="alert">
                    {error}
                  </p>
                )}

                <button className={styles.primaryButton} type="submit" disabled={busy}>
                  {busy ? 'Verifying code…' : 'Verify & enter workspace'}
                </button>

                <div className={styles.subActionRow}>
                  <button
                    type="button"
                    className={styles.textLinkBtn}
                    onClick={() => {
                      setError('');
                      setNotice('');
                      setStep('recovery');
                    }}
                  >
                    Use a single-use recovery code
                  </button>
                  <button
                    type="button"
                    className={styles.textLinkBtn}
                    onClick={() => {
                      setError('');
                      setNotice('');
                      setStep('credentials');
                    }}
                  >
                    Back to sign-in
                  </button>
                </div>
              </form>
            </>
          )}

          {step === 'recovery' && (
            <>
              <div className={styles.loginIntro}>
                <h1 id="login-title">MFA recovery code</h1>
                <p>Enter one of your single-use recovery codes to complete sign-in.</p>
              </div>

              <form className={styles.loginForm} onSubmit={submitRecovery} noValidate>
                <div className={styles.fieldGroup}>
                  <label className={styles.fieldLabel} htmlFor="recoveryCode">
                    Recovery code
                  </label>
                  <input
                    className={styles.field}
                    id="recoveryCode"
                    value={recoveryCode}
                    onChange={(e) => setRecoveryCode(e.target.value)}
                    placeholder="Enter recovery code"
                    required
                  />
                </div>

                {error && (
                  <p className={styles.formError} role="alert">
                    {error}
                  </p>
                )}

                <button className={styles.primaryButton} type="submit" disabled={busy}>
                  {busy ? 'Verifying code…' : 'Complete recovery sign-in'}
                </button>

                <div className={styles.subActionRow}>
                  <button
                    type="button"
                    className={styles.textLinkBtn}
                    onClick={() => {
                      setError('');
                      setStep('mfa');
                    }}
                  >
                    Back to authenticator code
                  </button>
                </div>
              </form>
            </>
          )}

          {step === 'reset' && (
            <>
              <div className={styles.loginIntro}>
                <h1 id="login-title">Reset password</h1>
                <p>Enter your work email to request password reset instructions.</p>
              </div>

              <form className={styles.loginForm} onSubmit={submitReset} noValidate>
                <div className={styles.fieldGroup}>
                  <label className={styles.fieldLabel} htmlFor="resetEmail">
                    Work email
                  </label>
                  <input
                    className={styles.field}
                    id="resetEmail"
                    type="email"
                    value={resetEmail}
                    onChange={(e) => setResetEmail(e.target.value)}
                    placeholder="name@firm.com"
                    required
                  />
                </div>

                {notice && <p className={styles.formNotice}>{notice}</p>}
                {error && (
                  <p className={styles.formError} role="alert">
                    {error}
                  </p>
                )}

                <button className={styles.primaryButton} type="submit" disabled={busy}>
                  {busy ? 'Submitting…' : 'Request reset instructions'}
                </button>

                <div className={styles.subActionRow}>
                  <button
                    type="button"
                    className={styles.textLinkBtn}
                    onClick={() => {
                      setError('');
                      setNotice('');
                      setStep('credentials');
                    }}
                  >
                    Return to sign-in
                  </button>
                </div>
              </form>
            </>
          )}

          <div className={styles.loginFoot}>
            <span className={styles.secureDot} aria-hidden="true" />
            <span>Protected firm workspace · Authorised personnel only</span>
          </div>
          <p className={styles.legal}>
            Access is restricted to authorised firm personnel. Session cookies, tenant isolation, and MFA verification follow firm security policy.
          </p>
        </div>
      </section>

      <div className={styles.loginBottomMeta}>
        <span>ClientVault Financial Operations</span>
        <span>Firm-controlled authentication · Audit logging active</span>
      </div>
    </main>
  );
}
