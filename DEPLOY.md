# Put it on GitHub and deploy the live demo

About 15 minutes. You need a GitHub account; Streamlit Community Cloud is free and signs in with GitHub.

## 1. Push to GitHub

1. On GitHub, create a **new empty repository** named `ai-invoice-processor` (public, with no README, license or .gitignore, because the project already has them).
2. In a terminal, inside the unzipped `invoice-processor` folder (it's already a git repo with one commit):

```bash
git branch -M main
git remote add origin https://github.com/vishnuvarthant1126-bit/ai-invoice-processor.git
git push -u origin main
```

GitHub will ask you to log in. If it asks for a password, use a [personal access token](https://github.com/settings/tokens) or sign in with GitHub Desktop.

3. Open the repo's **Actions** tab. The `tests` workflow should go green within a few minutes, and the README's "tests" badge will turn green too.

## 2. Deploy the live demo (Streamlit Community Cloud)

1. Go to https://share.streamlit.io and sign in with GitHub.
2. **Create app** → deploy from GitHub → repository `vishnuvarthant1126-bit/ai-invoice-processor`, branch `main`, main file `app.py`.
3. **App URL:** choose a subdomain, e.g. `ai-invoice-processor` → `https://ai-invoice-processor.streamlit.app` (if it's taken, pick another).
4. **Advanced settings:**
   - Python version: **3.11**
   - Secrets: paste the contents of [`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example) and put in your Gemini key (see "Live LLM" below). With no key, set `LLM_PROVIDER = "rules"` instead.
5. **Deploy.** The first build takes a few minutes: it installs Tesseract from `packages.txt` and the Python packages from `requirements.txt`.
6. Open the app. Pick "Phone-photo style scan" → **Process invoice** → **Review this invoice**, and check the fields appear.

## 3. Point the README at your demo

Replace the `LIVE_DEMO_URL` placeholder (3 places in README.md) with your real URL, then push:

```bash
sed -i.bak 's#LIVE_DEMO_URL#https://ai-invoice-processor.streamlit.app#g' README.md && rm README.md.bak
git commit -am "Link live demo" && git push
```

## Live LLM in the demo

### Option A: Google Gemini, free tier (recommended for a portfolio)

1. Create a key at https://aistudio.google.com/apikey (sign in with a Google account; the free tier doesn't need billing set up).
2. **Test it locally first.** Put these in `.env`:
   ```
   LLM_PROVIDER=gemini
   LLM_MODEL=gemini-3.5-flash-lite
   GEMINI_API_KEY=your-key
   ```
   Then run `python scripts/check_llm.py`. You should see two invoices with fields and evidence, and `OK`. If the model ID is rejected, pick a current Flash / Flash-Lite ID from https://ai.google.dev/gemini-api/docs/models.
3. Measure it: `python -m src.evaluate --provider gemini --split holdout`, then `--split all`. Commit the new `reports/eval_gemini_*.md` files and add the numbers to the README.
4. In Streamlit Cloud → app → **Settings → Secrets**, use the Gemini block from `secrets.toml.example`, then save. The app restarts, and the sidebar shows "🟢 Live LLM: gemini".

On the free tier, Google may use the content to improve its products, and there are rate limits. That's fine for the synthetic sample invoices, which is all the demo invites. If a call fails or is rate-limited, the demo quietly falls back to the offline extractor for that invoice, and the failed attempt stays visible in the document's history.

### Option B: Anthropic Claude (paid, a fraction of a cent per invoice with Haiku)

Create a key at https://console.anthropic.com, set a **monthly spend limit**, then use:

```toml
LLM_PROVIDER = "anthropic"
LLM_MODEL = "claude-haiku-4-5"
ANTHROPIC_API_KEY = "sk-ant-..."
```

### Limits that apply to either option

- Each visitor session gets `DEMO_MAX_LLM_CALLS` (default 10) LLM extractions, then falls back to the offline extractor.
- The Evaluation page stays on `rules` in demo mode, because one run would make 12 API calls.

## How the demo stays safe to share

- `DEMO_MODE` gives each browser session its own temporary database and upload folder, deleted after about 3 hours. Visitors never see each other's files.
- The upload tab warns visitors not to use real invoices, and the sample picker covers every feature.
- There's a per-session cap on LLM calls, plus the spend limit you set with the provider.
- Community Cloud apps go to sleep after a period without visitors and take a moment to wake. Mention this if you link the demo in an application.
