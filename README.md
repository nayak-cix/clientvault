# ClientVault Website

A responsive, multi-page Next.js marketing and product website for ClientVault.

## Included pages

- `/` — Home and product positioning
- `/how-it-works` — Product workflow and capability guide
- `/pricing` — Pilot and pricing approach
- `/contact` — Enquiry form (opens the visitor's configured email application)
- `/firm-access` — Firm access placeholder; authentication/dashboard is intentionally not connected

## Requirements

- Node.js 18.17 or newer
- npm

## Run locally

```bash
npm install
npm run dev
```

Open http://localhost:3000.

## Production build

```bash
npm run build
npm run start
```

## Notes before publishing

1. Replace `hello@clientvault.example` with the monitored ClientVault contact address in `components/Footer.tsx` and `app/contact/page.tsx`.
2. Configure the firm access destination when the authentication service and dashboard are implemented. The current page explicitly indicates that authentication is not configured.
3. The contact form uses a `mailto:` link and does not transmit or store form submissions. For a production website, connect it to an approved form endpoint and add the applicable privacy notice.
4. Review privacy, security, accessibility and legal copy before public deployment. Do not present the website as government-approved or certified unless that status has been formally obtained.

## Design system

- Background: warm off-white
- Primary text: near-black
- Accent: restrained institutional blue
- Typography: single system sans-serif stack
- Layout: wide editorial grid, generous spacing, text-led sections, responsive navigation
