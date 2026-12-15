import type { Metadata } from 'next';
import CapabilitiesClient from './CapabilitiesClient';

export const metadata: Metadata = {
  title: 'Capabilities — Reconciliation, Exception Intelligence & Close Governance',
  description:
    'Explore ClientVault capabilities: cross-system reconciliation, exception root-cause investigation, and auditable financial close governance for accounting firms.',
};

export default function CapabilitiesPage() {
  return <CapabilitiesClient />;
}
