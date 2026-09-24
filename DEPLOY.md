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
   - Secrets: paste the contents of [`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example). The defaults give you a free demo with no API key.
5. **Deploy.** The first build takes a few minutes: it installs Tesseract from `packages.txt` and the Python packages from `requirements.txt`.
6. Open the app. Pick "Phone-photo style scan" → **Process invoice** → **Review this invoice**, and check the fields appear.

## 3. Point the README at your demo

Replace the `LIVE_DEMO_URL` placeholder (3 places in README.md) with your real URL, then push:

```bash
sed -i.bak 's#LIVE_DEMO_URL#https://ai-invoice-processor.streamlit.app#g' README.md && rm README.md.bak
git commit -am "Link live demo" && git push
```

## Optional: show real Claude extraction in the demo

The free demo uses the offline `rules` extractor. To let visitors see the LLM version:

1. Create an API key at https://console.anthropic.com and **set a low monthly spend limit** there.
2. In Streamlit Cloud → app → **Settings → Secrets**, set:

```toml
DEMO_MODE = "true"
LLM_PROVIDER = "anthropic"
LLM_MODEL = "<a current Claude model id from Anthropic's models page>"
ANTHROPIC_API_KEY = "sk-ant-..."
DEMO_MAX_LLM_CALLS = "10"
```

Each visitor session gets 10 LLM extractions, then silently falls back to `rules`. The Evaluation page stays on `rules` in demo mode, because one run would otherwise make 12 API calls.

3. Before you publish accuracy numbers for the LLM, run the held-out evaluation locally with the same settings (`python -m src.evaluate --split holdout`) and update the README's results table.

## How the demo stays safe to share

- `DEMO_MODE` gives each browser session its own temporary database and upload folder, deleted after about 3 hours. Visitors never see each other's files.
- The upload tab warns visitors not to use real invoices, and the sample picker covers every feature.
- There's a per-session cap on LLM calls, plus the spend limit you set with the provider.
- Community Cloud apps go to sleep after a period without visitors and take a moment to wake. Mention this if you link the demo in an application.
