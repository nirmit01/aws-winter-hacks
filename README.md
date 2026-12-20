# 🩸 Winter Blood Guard

**Keep blood drives running through cold waves and fog.**

Cold weather cuts blood donation camps and the blood banks run low. Winter Blood Guard watches the forecast
for every upcoming drive, and when weather risk is persistently high it suggests a safer plan to the organizer.
Once the organizer approves, it asks pledged donors to re-confirm and invites eligible donors of the short blood
groups in the same city, one message per donor, in Hindi or English, with a voice version (Amazon Polly).

> We recommend, we don't reshuffle.

## Why this matters (sources)

- West Bengal, South Dinajpur: cold weather cut donation camps and caused a blood crisis in district hospitals — [Millennium Post](https://www.millenniumpost.in/bengal/blood-crisis-hits-major-govt-hospitals-in-south-dinajpur-642912)
- Punjab: blood banks near exhausting buffer stock after severe cold reduced voluntary donors — [Tribune](https://www.tribuneindia.com/news/punjab/with-weather-clearing-surgeries-set-to-increase-medical-staff-gear-up-595251)
- Bengaluru: December camps are hard to organise because of vacations, and low stocks run into January — [Sankalp India Foundation](https://sankalpindia.net/node/5202)
- US: winter weather affected about 400 Red Cross drives in December 2025 — [Axios](https://www.axios.com/2026/01/21/american-red-cross-blood-shortage-2026-winter-storm-flu)

## How it works

1. **Organizer** creates a drive (date, venue, units needed by blood group).
2. **Donors** pledge on a public drive page (no account) or join the donor pool with their home city.
3. **EventBridge** triggers a check every 12 hours. **Open-Meteo** gives hourly temperature and visibility; the
   drive window (plus 2 travel hours) is scored LOW / MEDIUM / HIGH.
4. **Anti-churn rules** (so it never spams or flip-flops):
   - A change is suggested only if risk is HIGH on **two checks in a row**.
   - Only **3–5 days** before the drive. Beyond 5 days: "watch" only.
   - The plan **locks 2 days** before the drive.
   - The organizer **approves** every change. **One reschedule** per drive.
   - A donor gets **at most one message per drive per day**.
5. The suggestion is the cheapest fix first: shift the slot after the fog lifts, then move the day, then hold it in a heated indoor venue.
6. On approval: pledged donors are asked to re-confirm; eligible pool donors of short blood groups in that city are invited.
   Each donor gets a message (Bedrock polishes the wording if enabled; template otherwise), a Polly voice file, and a one-tap confirm link.
7. The dashboard shows pledged vs target by blood group, updating as donors confirm.

## Architecture

```
 Browser (Amplify Hosting: static site)
      │  HTTPS
      ▼
 API Gateway (HTTP API) ──► Lambda (Python) ──► DynamoDB   drives, pledges, donors, nudges
                              ▲   │  │  │
 EventBridge (every 12h) ─────┘   │  │  └──► Open-Meteo   forecast (free, no key)
                                  │  ├─────► Bedrock       message wording (optional)
                                  │  ├─────► Polly ► S3    Hindi/English voice (presigned URLs)
                                  │  └─────► SNS / SES     team digest / direct email (optional)
```

| Service | Used for |
|---|---|
| Amplify Hosting | Static frontend |
| API Gateway HTTP API + Lambda | REST API |
| DynamoDB | Single-table storage |
| EventBridge | 12-hourly forecast check |
| Polly + S3 | Voice nudges |
| Bedrock | Optional message polish (facts verified, falls back to template) |
| SNS (+ SES optional) | Delivery digest to the team; direct email to donors |

## Run locally (no AWS account needed)

```bash
python3 backend/local_server.py        # http://localhost:8080 , organizer passcode: demo123
python3 -m unittest discover -s tests -v
```

Local mode uses an in-memory database, so data resets on restart. Click **Organizer → Load demo data**.

## Deploy to AWS

**Prerequisites:** AWS account, AWS CLI configured (`aws configure`), [SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), Python 3.12 (or Docker with `--use-container`).

```bash
# 1) Backend: DynamoDB, Lambda, API, EventBridge, S3, SNS
sam build
sam deploy --guided
```

Answer the prompts: stack name `winter-blood-guard`, region `ap-south-1` (Mumbai), a passcode for `OrganizerKey`,
your email for `NotifyEmail`, leave `FrontendUrl` as default for now, `UseBedrock` = `false`. Accept the
"function has no authentication" prompt (the public endpoints are intentionally open; organizer routes check the passcode).
Save arguments to `samconfig.toml` when asked.

```bash
# 2) Point the frontend at your API
#    Copy the ApiUrl output into frontend/config.js  ->  API_BASE: "https://xxxx.execute-api.ap-south-1.amazonaws.com"
```

3. **Confirm the SNS email** (AWS sends a "Subscription confirmation" mail to `NotifyEmail`).
4. **Frontend on Amplify Hosting:** zip the *contents* of the `frontend/` folder (so `index.html` is at the zip root) →
   AWS Console → Amplify → *Create new app* → *Deploy without Git* → upload the zip. Copy the `https://….amplifyapp.com` URL.
   (Or connect this GitHub repo in Amplify and set the app root to `frontend`.)
5. **Tell the backend its frontend URL** (used in donor confirm links):
   ```bash
   sam deploy --parameter-overrides FrontendUrl=https://main.xxxx.amplifyapp.com
   ```
   Reuse the same parameter values (the `NoEcho` passcode must be re-entered).
6. **Optional, Bedrock:** Console → Bedrock → *Model access* → enable the model in `BedrockModelId`
   (default `amazon.nova-lite-v1:0`; use a model available in your region) → redeploy with `UseBedrock=true`.
   Each message in the organizer view shows whether it was drafted by `bedrock` or `template`.
7. **Optional, email donors directly:** verify a sender in SES and set `SesSender`. In the SES sandbox it only
   delivers to verified addresses.

### Try it end to end

1. Open the Amplify URL → **Organizer** → passcode → **Load demo data**.
2. Turn on **Demo mode**, click **Run weather check now** **twice** (the two-check rule).
3. Open the flagged drive → **Approve & notify donors**.
4. See the messages (with Polly audio), open a donor's confirm link, tap **Yes, I can come**, watch the dashboard update.
5. Your `NotifyEmail` receives the nudge digest from SNS.

### Troubleshooting

- *"Cannot reach the server"*: `API_BASE` in `frontend/config.js` is wrong, or you didn't re-upload the frontend after editing it.
- *No audio*: check Lambda logs (`sam logs -n ApiFunction --stack-name winter-blood-guard --tail`). If the Kajal neural voice
  isn't available in your region, the code falls back to Aditi; you can also set `POLLY_VOICE` / `POLLY_ENGINE`.
- *Bedrock chip says `template`*: model access isn't enabled or the model ID isn't available in the region; the app falls back safely.
- *Real forecasts*: drives get coordinates from Open-Meteo geocoding by city name. Unknown city → forecast unavailable (treated as LOW).

## What is real and what is demo

- Real: forecast scoring on live Open-Meteo data, the rules engine, the API, storage, voice, optional Bedrock.
- Demo: **Demo mode** replaces the forecast with a synthetic foggy cold morning so the flow can be shown in a 3-minute video.
  Demo drives and donors are labelled "(demo)" and use `example.com` contacts (never emailed).
- No live blood-stock data is used; targets are entered by organizers.

## Limitations (be upfront about these)

- **Auth is a shared organizer passcode**, which is fine for a hackathon. For production, use Cognito (user pool + JWT authorizer on the HTTP API) with per-organization data.
- **Donor delivery** is in-app + optional SES email + a team digest via SNS. SMS/WhatsApp to donors needs extra setup
  (for example, India SMS sender registration), so it isn't included.
- **Risk thresholds are heuristics** (see `backend/risk.py`), not official IMD definitions. Tune them with a local blood bank.
- **Eligibility** uses a conservative placeholder (`ELIGIBILITY_DAYS=120` since last donation). Medical eligibility is always decided by the blood bank, not this app.
- **Privacy:** donor contacts are visible only to organizers. Public endpoints never return them. Add consent text and retention rules before real use.

## Project layout

```
backend/   app.py (Lambda handler + routes) · logic.py (rules engine) · risk.py (forecast scoring)
           notify.py (Bedrock/Polly/SES/SNS) · store.py (DynamoDB or in-memory) · local_server.py
frontend/  index.html · app.js · styles.css · config.js
tests/     test_flow.py (14 tests, no AWS needed)
template.yaml   AWS SAM template
```
