# Portfolio Insight on phones and PCs

Distribution plan · 16 December 2026 · Proposed, no deployment made

Send each tester one HTTPS link. They sign in with Google, preview a MeroShare WACC CSV on a PC, confirm the import, and open the same holdings on a phone with the same account. Anyone signing in with a different account starts with an empty portfolio. The owner's laptop can be off.

## First release

Start with invited testers and synthetic CSVs. Test sign-in, import, holdings, cost totals, refresh on another device, sign-out and deletion. Label purchase cost clearly. Leave current value and returns out until a permitted price feed is connected. Keep the existing Windows app and its data separate.

| Component | Proposed setup |
| --- | --- |
| Web app | Host a production React build over HTTPS on Cloudflare Pages. Use the same URL on Android, iPhone and PC. Add a 192 px icon alongside the 512 px icon in the manifest. Support normal browser use and optional installation. |
| Identity | Configure [Google sign-in in Supabase](https://supabase.com/docs/guides/auth/social-sign-in/auth-google). Register the Supabase callback in Google and allow the exact deployed redirect URL in Supabase. Enforce the tester list on the server or in database policies. |
| Private records | Store each person's holdings in Supabase Postgres. Use the authenticated account ID as owner, with a unique key on owner and symbol. Enforce [row-level security](https://supabase.com/docs/guides/database/postgres/row-level-security) on every private table for reads, writes and deletes. Deny anonymous access. |
| Import | Reuse the rules in `portfolio_db.py` and the review step in `src/components/PortfolioImportZone.tsx`. For a static beta, parse the CSV in the browser, validate normalized rows again in a database function, and commit them in one transaction under the signed-in user's permissions. Keep raw CSVs out of storage and logs. |
| Sync | Read on sign-in, page focus and refresh. Check the saved portfolio revision when committing an import. If another device changed it, require a new preview. Clear private state on logout and account change. |
| Later releases | Migrate transactions, watchlists, dividends, rights, SIPs and research notes per user. Use a hosted Python process for approved market data and calculations. Fetch shared quotes once and keep personal results separate. |

## Release checks

1. Use a separate staging project or verify the existing Supabase project's ownership and policies. Local environment entries alone do not establish that it is ready. Put only the project URL and publishable key in the browser. Keep provider secrets in the provider's configuration.
2. Build from an allowlist of assets. Exclude local screenshots, CSVs, `db/`, logs, backups and `.env`. The existing desktop build includes a configured Gemini key. Remove the build-time key fallback in `src/hooks/useApiKey.ts` and `src/components/AIChatbot.tsx` from any shared build. See [Vite's environment guidance](https://vite.dev/guide/env-and-mode).
3. Remove production calls to localhost ports 5001, 8002 and 5189. Exclude desktop shutdown, launcher and maintenance controls. Both Python servers read a single local portfolio. Keep them off the public network.
4. Test two accounts in separate browsers using synthetic data. Import on PC as A, reopen as A on mobile data with the PC off, and confirm the exact same quantities and costs. Verify B cannot read, change, replace or delete A's data. Repeat after signing out of A and into B on the same phone. Confirm signed-out requests fail.
5. Check stale imports, interrupted uploads and malformed rows. Each failure must preserve the last valid portfolio. Test deletion and backup restoration using synthetic records before collecting real data. Explain what is stored, where, and how people can delete it. Confirm data redistribution rights before enabling market feeds. See the [hosting review](HOSTING_PLAN.md).

## Estimated monthly infrastructure costs in USD

| Stage | Base estimate | Assumptions |
| --- | ---: | --- |
| Small synthetic-data pilot | $0 | [Cloudflare Pages static hosting](https://developers.cloudflare.com/pages/functions/pricing/) and [Supabase Free](https://supabase.com/pricing) within quotas. Free projects can pause after a week of inactivity. |
| Hosted holdings | $25 | One Supabase Pro project at the base rate with [daily backups](https://supabase.com/docs/guides/platform/backups), plus static hosting. |
| Hosted holdings and Python | From $32 | Add one [Render web service](https://render.com/pricing) from $7. Measure memory and load before choosing capacity. |

These estimates exclude engineering time, a custom domain, additional workers, data licences, AI, taxes and overages. The pilot assumes Google sign-in. [Email codes for external users require an SMTP provider](https://supabase.com/docs/guides/auth/auth-smtp).
