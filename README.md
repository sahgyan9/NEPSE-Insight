<p align="center">
  <img src="docs/images/banner.svg" alt="NEPSE Portfolio Insight / नेप्से पोर्टफोलियो इनसाइट" width="100%">
</p>

<p align="center">
  <a href="#english"><b>English</b></a> &nbsp;|&nbsp; <a href="#नेपाली"><b>नेपाली</b></a>
</p>

<p align="center">
  <img src="docs/images/overview-simple-en.png" alt="Overview in Simple Bright Mode using sample NEPSE holdings" width="100%">
</p>

> **Note on screenshots:** All portfolio holdings, share counts, and rupee totals shown in the screenshots below are **synthetic sample data** created for documentation. Company prices, quarterly filings, and notices come from the running app.

---

# English

**NEPSE Portfolio Insight** is a local-first portfolio tracker and company research app for the **Nepal Stock Exchange (NEPSE)**. It runs on your own computer in a clean **bright (light) mode** by default (with dark mode one click away), works in both **English and Nepali**, and explains your numbers in plain everyday sentences. Your holdings stay on your computer unless you use the optional AI chat or AI explanation (see [Privacy](#privacy--disclaimer)).

## How it works

<p align="center">
  <img src="docs/images/how-it-works.svg" alt="How the app works in four steps: import CSV, data fills in, read in plain words, check before deciding" width="100%">
</p>

1. **Drop in your Meroshare CSV once.** Export *My Purchase Source* (or WACC report) from Meroshare and import it. You never have to type symbols, quantities, or buy prices by hand.
2. **Market data fills in automatically.** Live LTP, daily price history, quarterly NFRS reports, dividends, right shares, and ShareSansar notices load in the background.
3. **Start simple, go deep when you want.** By default, **Simple mode** answers *"How am I doing?"* and *"What needs your attention?"* in short sentences. Switch to **Advanced mode** for full charts, ratios, and tables.
4. **Information, not advice.** The app never tells you to buy or sell. It shows what the numbers say, flags risks and book-closure dates, and helps you check a company yourself.

---

## Core Features & Visual Tour

### 1. Bilingual & Bright-Mode Overview (Simple & Advanced)

Every page supports **Nepali** (with Bikram Sambat dates) and **English** (BS or AD dates), while keeping digits Latin so numbers match Meroshare and TMS.

<p align="center">
  <img src="docs/images/overview-simple-ne.png" alt="Simple Overview in Nepali with Bikram Sambat dates" width="49%">
  &nbsp;
  <img src="docs/images/overview-advanced-en.png" alt="Advanced Overview with KPIs, Realized Gains, Value Trend, and NEPSE Index benchmark" width="49%">
</p>

- **Simple mode (left, shown in Nepali):** Plain sentences for total invested, today's value, gain/loss, last trading day move, money-weighted return vs. the NEPSE index, realized profit from sold shares, and prioritized alerts (such as single-stock concentration).
- **Advanced mode (right, shown in English):** Headline KPIs, realized gains for the current fiscal year and all-time, an interactive **Portfolio Value Trend** chart (`1D` to `ALL` with buy/sell markers), **Return vs. NEPSE Index**, sector split, health grade, sortable holdings table (with live P/E, P/B, and backfilled-ratio badges), watchlist, and rule-categorized company notices.

<p align="center">
  <img src="docs/images/phone-overview-en.png" alt="Mobile responsive bright-mode layout" width="28%">
  &nbsp;&nbsp;&nbsp;
  <img src="docs/images/phone-learn-ne.png" alt="Mobile Learn page in Nepali" width="28%">
</p>

All pages are checked on narrow phone screens (360–390 px) with a sticky bottom navigation bar.

---

### 2. Quarterly Reports, P/E Valuation & Price History

Open any NEPSE company from the search palette (`/`) or your holdings strip to inspect its multi-year quarterly filings and market pricing in one place.

<p align="center">
  <img src="docs/images/quarterly-pe-en.png" alt="Quarterly P/E Valuation vs Historical and Sector Median chart" width="100%">
</p>

- **P/E Valuation vs. Historical & Sector Median:** Compares the stock's current P/E (from live LTP and TTM EPS) against its own positive-quarter historical median, P25–P75 interquartile band, and sector peer median—with an EPS TTM overlay and YoY EPS growth check to distinguish cheap growth from falling-earnings traps.
- **Quarterly Trends & Grouped Tables:** Toggle revenue, profit, EPS, BVPS, ROE/ROA, and valuation multiples across years (`Bars` or `Lines`). The **Balance sheet** and **Ratios** tabs group metrics cleanly, compare every ratio against **Sector Median** and **Sector Best** benchmarks, include dynamic `Explain` tooltips, and let you add missing NFRS note items (CFO, depreciation, finance cost, trade receivables) under **Manage**.

<p align="center">
  <img src="docs/images/quarterly-charts-en.png" alt="Price History and Position chart with 52W range, ATH distance, 3Y percentile, and Your Avg Cost line" width="100%">
</p>

- **Price History & Position:** Interactive multi-timeframe (`3M`, `6M`, `1Y`, `3Y`, `5Y`, `ALL`) price and volume chart with **Adjusted vs. Raw** toggle (removing artificial drops on bonus/right book-closure dates), 52-week range bar, distance from All-Time High, 3-year price percentile, and your own average cost reference line.

---

### 3. Side-by-Side Stock Comparison (`/compare`)

Put 2 to 4 NEPSE companies next to each other—either from your holdings, same-sector peer chips, or any listed symbol.

<p align="center">
  <img src="docs/images/compare-en.png" alt="Compare Stocks page showing NABIL vs SCB side by side" width="100%">
</p>

- **Summary Cards & 52W Range:** Instant view of LTP, daily change, 52-week position bar, and your holding gain if owned.
- **Comparison Matrix & Trend Charts:** Compares valuation, profitability, liquidity, solvency, cash flow, and dividends across the selected companies, highlights the category winner per metric alongside sector medians, and overlays multi-quarter trends.

---

### 4. Deterministic Recommendations & Deployment Planner (`/recommendations`)

Turns your local quarterly database, safety checks, active dividends, and current portfolio weights into transparent, repeatable screening plans.

<p align="center">
  <img src="docs/images/recommendations-en.png" alt="Recommendations and 10-kitta deployment planner" width="100%">
</p>

- **Budget-Sized 10-Kitta Plans:** Enter any deployment budget (`Rs. 10,000`, `Rs. 20,000`, `Rs. 50,000`, or custom) and optionally exclude symbols. The planner builds concrete **Core Single Pick**, **Balanced Split**, and **Diversifier Pick** lot orders in 10-kitta multiples with estimated broker, SEBON, and DP fees plus remaining cash buffer.
- **Safety & Catalyst Flags:** Every candidate is labeled (`Core Pick`, `Diversifier`, `Tactical`, `Watch`, or `Avoid`) with its v4 multi-factor score, 9-point financial checklist, FY `082-083` dividend yield, book-closure warnings, and saved daily snapshot history to track how past picks performed.

---

### 5. Dividends & Right Shares (`/dividends`)

Every cash dividend and bonus share accounted for automatically, without spreadsheets.

<p align="center">
  <img src="docs/images/dividends-en.png" alt="Dividends and bonus shares tracker in bright mode" width="100%">
</p>

- **Fiscal-Year & Lifetime Totals:** Shows cash dividends (after 5% tax), bonus shares added (valued at today's LTP), dividend yield per holding, and a multi-year cash chart.
- **NEPSE Right-Share Tracker:** Scrapes upcoming and active right-share issues, calculates your exact entitled shares based on your holdings and book-closure status, tracks manual adjustments, and lets you record right-share exercises directly into your portfolio WACC.

---

### 6. Portfolio Risk & Sector Screen (`/risk`, `/intelligence`)

Understand where your portfolio's swings come from and explore companies ranked within each NEPSE sector.

<p align="center">
  <img src="docs/images/risk-en.png" alt="Portfolio Risk page showing volatility, drawdown, and sector risk share" width="49%">
  &nbsp;
  <img src="docs/images/sector-screen-en.png" alt="Sector Screen page with v4 multi-factor top-5 leaders per sector" width="49%">
</p>

- **Risk Analysis (left):** Measures yearly volatility vs. the NEPSE index, portfolio beta, deepest drawdown so far, a 1-in-20 bad-week rupee estimate, effective number of equal holdings, **Money vs. Risk** share by sector and stock, and a correlation heatmap.
- **Sector Screen & Research (right):** Ranks eligible companies across 12 NEPSE sectors using a multi-factor scorer (profitability, growth, financial safety, dividend payout, valuation, and 20-session liquidity), links directly to Nepal macro/NRB policy papers, and openly reports the results of our pre-registered backtest and live forward test.

---

### 7. Learn, Research Checklists, SIP, Valuation & Tools

- **Learn (`/learn`):** Six short plain-language lessons and a 61-term Nepali/English glossary linked directly from `Explain` icons across the app.
- **Research (`/research`):** Six pre-buy questions and sector-specific due-diligence checklists (Commercial Banks, Hydropower, Microfinance, Insurance, Manufacturing, and more).
- **SIP (`/sip`):** Tracks open-ended mutual fund SIP units, instalments, dividend units, and XIRR (annualized return).
- **Valuation (`/fundamentals`), Market (`/market`), & Tools (`/misc`):** Live P/B and P/E cards with Graham number and backfilled-ratio indicators, live market breadth, IPO/FPO/right-share pipeline, 52-week high/low scanner, Portfolio Health Score, and a compounding savings projector.

<p align="center">
  <img src="docs/images/learn-ne.png" alt="Learn page in Nepali with six lessons and 61-term glossary" width="85%">
</p>

---

## All Pages & Keyboard Shortcuts

| Page | Route | Shortcut | What it shows |
| --- | --- | --- | --- |
| Overview | `/` | `g o` | Plain-language summary (Simple) or KPIs, value trend, holdings, watchlist & news (Advanced) |
| Risk | `/risk` | `g r` | Volatility, beta, drawdown, Money vs. Risk (`g k`), correlation (`g l`) |
| Recommendations | `/recommendations` | `g y` | Deterministic daily screen, safety flags, 10-kitta deployment plans & history |
| Dividends | `/dividends` | `g d` | Cash & bonus dividends by fiscal year, right-share eligibility & WACC exercise |
| Quarterly | `/quarterly` | `g q` | P/E valuation card, multi-quarter trends, Price History chart, Balance Sheet, Ratios & NFRS input |
| Compare | `/compare` | — | Side-by-side comparison of 2–4 NEPSE stocks across metrics and trends |
| Learn | `/learn` | — | 6 short lessons and 61-term bilingual glossary |
| SIP | `/sip` | `g s` | Mutual fund SIP instalments, unit growth, and XIRR |
| Research | `/research` | `g c` | 6 pre-buy questions and sector checklists |
| Valuation | `/fundamentals` | `g f` | Live P/E, P/B, Graham number, and valuation thresholds |
| Market | `/market` | `g m` | Live NEPSE indices, upcoming IPOs/right shares, 52-week scanner |
| Sector screen | `/intelligence` | `g i` | Multi-factor sector leaders, backtest status, and Nepal macro papers |
| Tools | `/misc` | — | Health score, value history, sector split, and compounding projector |

Quick actions anywhere: `/` opens the live stock search palette, `t` cycles **Light / Dark / System** theme, `c` opens the Stop App dialog, and `?` lists all shortcuts.

---

## Getting Your Portfolio from Meroshare

1. Log in to **Meroshare**.
2. Open **My Purchase Source** (or **My WACC**).
3. Click **CSV** to download (on mobile, tap the three-dot menu and choose **CSV**).
4. Drop the file into the app's **Manage my shares -> Import** box (shown automatically on first run).

---

## Running the App (Windows)

Requirements: [Node.js](https://nodejs.org) and [Python 3.11+](https://www.python.org).

### First-time setup

```sh
npm install
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy db\portfolio.example.json db\portfolio.json
```

Double-click `Portfolio-Nepse-Setup.bat` to create a **Portfolio Nepse** shortcut in your Start menu and on your Desktop.

### Daily use

- **Start:** Open **Portfolio Nepse** from the Start menu or Desktop (or run `PortfolioInsight.vbs`, `start.bat`, or `npm start`). The dashboard opens at `http://localhost:5175`.
- **Stop:** Click the power button at the top right of the app (or press `c`), run `Stop-Portfolio-Nepse.bat`, or run `npm run stop`.

---

## Architecture & MCP Integration

<p align="center">
  <img src="docs/images/architecture.svg" alt="Architecture: React frontend on 5175, portfolio_db on 5001, nepse_server on 8002, JSON files in db/" width="100%">
</p>

| Component | Technology | Port |
| --- | --- | --- |
| Frontend UI | React 18, TypeScript, Vite, Tailwind CSS, shadcn-ui, Recharts | `5175` |
| Portfolio Service | `portfolio_db.py` (Python stdlib HTTP server) | `5001` |
| Market Data Service | `nepse_server.py` (Flask) | `8002` |
| Local MCP Server | `tools/nepse_mcp_server.py` (11 stdio JSON-RPC 2.0 tools) | stdio |
| Data Store | Local JSON files in `db/` | disk |

### Local MCP Server (`tools/nepse_mcp_server.py`)

Any MCP-compatible AI client can connect locally via `.venv\Scripts\python.exe tools/nepse_mcp_server.py` to query 11 deterministic tools:
`get_portfolio_summary`, `get_portfolio_health`, `get_portfolio_risk`, `get_portfolio_optimization`, `get_realized_gains`, `get_sip_summary`, `get_sector_leaders`, `get_company_profile`, `get_dividends`, `get_recent_news`, and `simulate_deployment`.

### Repository Layout

```text
src/          React + TypeScript frontend (Nepali & English locales in src/i18n/locales/{ne,en}/)
tools/        Python scrapers, risk/health/EPS engines, recommendations, v4 scorer, MCP server & tests
workflows/    Step-by-step data pipeline SOPs (prices, dividends, quarterly, news, forward test)
db/           Cached market JSON data (db/portfolio.json is personal and git-ignored)
docs/         Research pre-registrations, backtest results, hosting plan, and README assets
scripts/      Windows setup, launch, splash, and uninstall scripts
```

### Verification

```sh
npm run build
.venv\Scripts\python.exe -m pytest tools/ -q
```

---

## Research & Validation

- **Sector Leaders Backtest (Phase 2):** Scoring rules were frozen and pre-registered in [PHASE2_PREREGISTRATION.md](docs/research/PHASE2_PREREGISTRATION.md). Across 15 quarterly periods (Dec 2022 – Sep 2026, ~163 eligible stocks/rebalance), holding the top 3 per sector did not beat holding all eligible sector peers; full results are documented in [PHASE2_RESULTS.md](docs/research/PHASE2_RESULTS.md) and shown transparently next to the ranking in the app.
- **Forward Test:** Ongoing out-of-sample tracking through December 2027 ([FORWARD_TEST_PROTOCOL.md](docs/research/FORWARD_TEST_PROTOCOL.md)).
- **Quantum vs. Classical Selection Benchmark (Phase 3):** QUBO formulation and solver benchmark documented in [PHASE3_PREREGISTRATION.md](docs/research/PHASE3_PREREGISTRATION.md).

## Privacy & Disclaimer

- **Privacy:** Your shares stay in `db/portfolio.json` on your computer (git-ignored, never uploaded). The repo ships only `db/portfolio.example.json`. The optional AI features use your own Gemini API key, directly from the browser. When you use the AI chat or the AI explanation card, your holdings (share counts, average cost and values) are sent to Google to write the answer. The research review sends your journal note, your question and the company's figures.
- **Disclaimer:** This app is for information and education only—not investment advice. Always verify numbers against official NEPSE, Meroshare, and company filings before making decisions.

---

# नेपाली

**नेप्से पोर्टफोलियो इनसाइट** नेप्से (NEPSE) मा लगानी गर्ने साधारण लगानीकर्ताका लागि बनाइएको पोर्टफोलियो र कम्पनी अध्ययन एप हो। यो सफा **उज्यालो (Bright) मोड** मा चल्छ (चाहेमा एक क्लिकमा डार्क मोडमा बदल्न सकिन्छ), **नेपाली र अंग्रेजी** दुवै भाषामा काम गर्छ, र तपाईंका सेयरको विवरण कतै पठाइँदैन।

## मुख्य विशेषताहरू

- **एक पटक मेरो सेयर CSV हाल्नुहोस्:** *My Purchase Source* वा WACC CSV फाइल अपलोड गरेपछि सेयरको नाम, कित्ता वा खरिद मूल्य टाइप गरिरहनु पर्दैन।
- **सजिलो र विस्तृत दृश्य:** **सरल दृश्य** ले *"मेरो लगानी कस्तो चलिरहेको छ?"* र *"ध्यान दिनुपर्ने कुरा"* छोटा नेपाली वाक्यमा बताउँछ। चार्ट र विस्तृत तालिका हेर्न **विस्तृत** मोड छान्नुहोस्।
- **त्रैमासिक रिपोर्ट र P/E मूल्याङ्कन:** कम्पनीको ऐतिहासिक P/E र क्षेत्रीय मध्यकको तुलना, समायोजित मूल्य इतिहास चार्ट, वासलात र अनुपात तुलना (`Explain` व्याख्या सहित), र छुटेका NFRS अंक थप्ने सुविधा।
- **स्टक तुलना (`/compare`):** २ देखि ४ वटा नेप्से कम्पनीलाई मूल्याङ्कन, नाफा, तरलता, ऋण र लाभांशका आधारमा सँगै राखेर तुलना गर्नुहोस्।
- **सिफारिस र लगानी योजना (`/recommendations`):** तय बजेट (जस्तै रु. १०,००० वा रु. २०,०००) अनुसार १० कित्ताको लट र ब्रोकर/सेबोन/DP शुल्कसहित स्पष्ट योजना र सुरक्षा जाँच।
- **लाभांश र हकप्रद सेयर (`/dividends`):** करपछिको नगद लाभांश, बजार मूल्यमा बोनस सेयरको हिसाब, र हकप्रद सेयरको हकदार कित्ता तथा WACC समायोजन।
- **जोखिम र क्षेत्र तुलना (`/risk`, `/intelligence`):** पोर्टफोलियोको उतारचढाव, गिरावट, क्षेत्र अनुसार जोखिम हिस्सा, र v4 बहु-आधार क्षेत्रगत क्रम।
- **सिक्नुहोस् र SIP (`/learn`, `/sip`):** ६ वटा छोटा पाठ, ६१ शब्दको नेपाली–अंग्रेजी शब्दकोश, र म्युचुअल फन्ड SIP को XIRR हिसाब।

## कसरी चलाउने (Windows)

पहिलो पटक मात्र:

```sh
npm install
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy db\portfolio.example.json db\portfolio.json
```

त्यसपछि `Portfolio-Nepse-Setup.bat` मा डबल क्लिक गर्नुहोस्। Start मेनु र डेस्कटपमा **Portfolio Nepse** सर्टकट बन्छ। एप ब्राउजरमा `http://localhost:5175` मा खुल्छ र माथि दायाँ कुनामा रहेको पावर बटन (`c`) बाट बन्द गर्न सकिन्छ।

## गोपनीयता र सूचना

तपाईंका सेयर `db/portfolio.json` फाइलमा तपाईंकै कम्प्युटरमा सुरक्षित रहन्छन् र git मा जाँदैनन्। वैकल्पिक AI च्याट वा AI व्याख्या प्रयोग गर्दा भने जवाफ बनाउन तपाईंको सेयर संख्या, औसत लागत र मूल्य Google मा पठाइन्छ। यो एप सिकाइ र जानकारीका लागि मात्र हो; लगानी सल्लाह होइन। निर्णय गर्नुअघि नेप्से, मेरो सेयर र कम्पनीको आधिकारिक रिपोर्ट अवश्य जाँच गर्नुहोस्।
