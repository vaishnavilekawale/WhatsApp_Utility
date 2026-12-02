# WhatsApp Excel Sender

Send WhatsApp messages (text and optional file attachments) to every row of an Excel sheet,
from a clean web dashboard or the command line. No WhatsApp window needs to be opened.

[![tests](https://github.com/<your-user>/<your-repo>/actions/workflows/tests.yml/badge.svg)](../../actions)

## Features

- **Two sending methods** behind one interface
  - **Own number** - free; drives a hidden Chrome with your linked WhatsApp Web session (Playwright).
  - **Company number** - the official **WhatsApp Business Cloud API** (Meta). Stable, no ban risk.
- **Dashboard** - password login, phone-friendly layout, upload Excel, preview valid/invalid rows, choose method, live progress, **instant cancel**,
  campaign history, downloadable `.xlsx` report, settings page.
- **Safe by design** - invalid rows are skipped and explained; "SENT" is only reported after the message is
  verified (file appears in the chat / API accepts it); failed numbers are detected quickly.
- **Modular** - add a new provider (Twilio, Gupshup, ...) by subclassing one class.
- Command-line mode, SQLite history, offline test-suite, CI workflow.

## Excel format

Row 1 must contain these headers (extra columns are ignored, common aliases such as `Mobile`, `Message` work):

| SerialNo | MobileNumber | TextToRespond | FilePathToUpload |
|---|---|---|---|
| 1 | 9876543210 | Hello! | |
| 2 | 919876543211 | Invoice attached | C:\Files\invoice.pdf |

- A 10-digit number gets the `default_country_code` (default `91`).
- `FilePathToUpload` is optional: full path on the machine running the tool (or a name relative to the
  *Attachments base folder* setting). `TextToRespond` becomes the caption. Quotes from Windows
  "Copy as path" are removed automatically.
- Sample file: [`sample_input.xlsx`](sample_input.xlsx) (also downloadable from the dashboard).

## Quick start

Requires **Python 3.10+**. The dashboard must run on **your own computer** (it has no login screen and the
QR-code window needs a screen).

```bash
git clone https://github.com/<your-user>/<your-repo>.git
cd whatsapp_sender_pro

# Windows:        start_windows.bat
# Linux / macOS:  ./start_linux_mac.sh
```

The script creates a virtual environment, installs the requirements and Chromium, creates `config.yaml`
from the template and opens <http://127.0.0.1:5000>.

Manual setup:

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
python run.py
```

## Using the dashboard

1. **Settings -> Own number -> Link WhatsApp (scan QR)** - once. A browser opens; on your phone open
   *WhatsApp -> Linked devices -> Link a device* and scan the code.
2. **Settings -> Company number** - paste the *permanent access token* and *Phone number ID*, then *Test connection*.
3. **New campaign** - upload the Excel, review the preview, pick a method, tick the confirmation, **Start**.
4. Watch progress, **Cancel** any time, open **History** for old campaigns and download the report.

> *Why link?* WhatsApp has no public API for personal accounts. The tool uses WhatsApp Web as a
> "linked device" (exactly like WhatsApp Desktop). The phone app or the Windows app cannot be
> controlled from outside, so a one-time QR link is required. The login is stored in `data/wa_profile`.

## Sending methods

### 1. Own number (free)

Unofficial browser automation. WhatsApp's terms discourage automation, and sending many messages quickly to
people who have not saved your number can get the number **blocked**.

- Keep the random delay (`min_delay_sec` / `max_delay_sec`, default 4-8 s) and send small batches.
- Lower delays are faster but riskier. For large or business use choose method 2.
- If WhatsApp changes its web page, only the `SELECTORS` block in
  `wa_sender/providers/personal.py` needs updating. Set `debug_screenshots: true` and read
  `data/debug/` to see what the browser saw.

### 2. Company number (WhatsApp Business Cloud API)

1. [developers.facebook.com](https://developers.facebook.com) -> create an app (type *Business*) -> add **WhatsApp**.
2. Create a System User and a **permanent token**; copy the **Phone number ID** from *WhatsApp -> API Setup*.
3. Enter them in *Settings* (or set the `WA_CLOUD_TOKEN` environment variable).

Meta rules: free-form text and files are only allowed within 24 h after the customer wrote to you.
To start a conversation you need an approved **template** (*Settings -> Use approved template*; the Excel text
is passed as template variable `{{1}}`). The free test number accepts 5 recipients; real numbers are billed
per conversation by Meta.

## Deploy on a website (Render + Neon)

The dashboard can also run as a website (open it from your phone). **Only the Company number (Cloud API)
method works there**; the Own number method needs a visible browser for the QR code, so run that one on your PC.

1. Push this repo to GitHub.
2. **Neon** (neon.tech): create a project and copy the connection string (`postgresql://...`).
3. **Render**: *New -> Blueprint* (uses [`render.yaml`](render.yaml)) or *New -> Web Service* with
   - Build command: `pip install -r requirements.txt`
   - Start command: `gunicorn wsgi:app --workers 1 --threads 8 --timeout 120`
4. Environment variables (Render -> *Environment*):

| Variable | Required | Value |
|---|---|---|
| `DASHBOARD_PASSWORD` | **yes** | Login password for the website. The app refuses to start without it. |
| `DATABASE_URL` | yes | Neon connection string. History **and Settings** are stored here. |
| `WA_HOSTED` | yes | `1` (Render sets `RENDER` automatically, `WA_HOSTED` also works elsewhere) |
| `APP_TZ` | recommended | `Asia/Kolkata` so dates are in your time zone |
| `WA_CLOUD_TOKEN` | optional | Meta permanent token (overrides the Settings page) |
| `WA_PHONE_NUMBER_ID` | optional | Meta phone number ID (overrides the Settings page) |
| `SECRET_KEY` | optional | Random string for login cookies (derived from the password if empty) |

Notes for hosted use:
- The disk of a free Render service is temporary: that is why history and settings go to Neon.
- Files on **your PC** (`C:\...`) do not exist on the server. In *New campaign -> Attachment files* upload the files
  and put only the **file name** in the Excel, or put a public `https://` link in `FilePathToUpload`
  (links work with the Company number method).
- Keep `--workers 1`: running campaigns live in that process. A free service sleeps when idle; the first
  request after a pause is slow.

## Command line

```bash
python main.py --mode dry      --input sample_input.xlsx     # simulate, sends nothing
python main.py --mode personal --login                       # one-time QR link
python main.py --mode personal --input contacts.xlsx
python main.py --mode cloud    --input contacts.xlsx
```

Reports are written to `data/reports/`.

## Configuration

`config.yaml` (created from [`config.example.yaml`](config.example.yaml); editable from the dashboard and
**git-ignored** because it contains your token).

| Key | Meaning |
|---|---|
| `default_country_code` | Added to 10-digit numbers |
| `attachments_dir` | Base folder for relative file names |
| `personal.headless` | `true` = no browser window while sending |
| `personal.browser_channel` | `chrome`, `msedge` or `""` (bundled Chromium) |
| `personal.min_delay_sec` / `max_delay_sec` | Random wait between messages |
| `personal.debug_screenshots` | Save screenshots to `data/debug/` |
| `cloud_api.*` | Token, phone number ID, API version, template settings |

Environment variables: `DASHBOARD_PASSWORD`, `DATABASE_URL`, `WA_HOSTED`, `APP_TZ`, `WA_CLOUD_TOKEN`,
`WA_PHONE_NUMBER_ID`, `SECRET_KEY`, `PORT`, `HOST` (see *Deploy on a website*).

## Project structure

```
whatsapp_sender_pro/
├── run.py                    start the dashboard on your PC
├── wsgi.py                   production entry point (gunicorn)
├── render.yaml               Render blueprint
├── main.py                   command-line interface
├── config.example.yaml       settings template (copied to config.yaml on first run)
├── requirements.txt
├── sample_input.xlsx
├── start_windows.bat / start_linux_mac.sh
├── wa_sender/
│   ├── base.py               WhatsAppSender interface + cancellation
│   ├── factory.py            mode -> provider (register new providers here)
│   ├── models.py             Record, SendResult
│   ├── excel_io.py           read Excel, write report / template
│   ├── jobs.py               background campaign runner
│   ├── storage.py            history + settings (SQLite locally, Neon/PostgreSQL when DATABASE_URL is set)
│   ├── config.py             config load / save
│   ├── runner.py             CLI runner
│   ├── providers/
│   │   ├── personal.py       Option 1 - own number (Playwright)
│   │   ├── cloud_api.py      Option 2 - company number (Meta Cloud API)
│   │   └── dry_run.py        simulation
│   └── web/                  Flask app, templates, static assets
├── tests/                    offline tests
└── .github/workflows/        CI
```

### Adding a provider

```python
# wa_sender/providers/twilio.py
from ..base import WhatsAppSender
from ..models import Record, SendResult

class TwilioSender(WhatsAppSender):
    def send(self, record: Record) -> SendResult:
        ...   # never raise for a per-message problem: return SendResult(success=False, ...)
```

Register it in `wa_sender/factory.py` and (optionally) add it to the dashboard method list.

## Tests

```bash
python -m unittest discover -s tests -t . -v
```

The suite needs no WhatsApp account or internet (the Cloud API is tested against a local fake server).

## Troubleshooting

| Problem | Fix |
|---|---|
| `Not linked yet` | Settings -> *Link WhatsApp* and scan the QR code |
| `Timeout ... web.whatsapp.com` | Open web.whatsapp.com in a normal browser; check internet/VPN/firewall; close stray Chrome processes; raise `page_load_timeout_sec` |
| `Number is not on WhatsApp` | The number is wrong or has no WhatsApp |
| `File not found` | Check the full path in the Excel; unblock/copy the file if Windows locked it |
| Browser window needed to debug | Settings -> untick *Run hidden* |

## Disclaimer

Use only for recipients who agreed to receive your messages and comply with WhatsApp's terms and local law.
The *own number* method is unofficial and used at your own risk; the authors are not affiliated with WhatsApp or Meta.
