# IoT to Website and Backend Integration Report

**Project:** Smart Water Quality Monitoring and Alert System  
**Prepared for:** Project review  
**Student:** [Add name]  
**Date:** 30 November 2026

## 1. Purpose

This report explains how the project moves water measurements from physical sensors connected to an ESP32 to the website. It describes the device firmware, secure network request, FastAPI backend, Supabase PostgreSQL storage, machine-learning assessment, alert handling, and dashboard updates.

The implementation is an educational monitoring prototype. Its sensor conversions and dataset classifier are not laboratory measurements or a certification that water is safe to drink.

## 2. End-to-end architecture

```mermaid
flowchart LR
  subgraph Device[Sensor node]
    P[pH module]
    T[TDS module]
    U[Turbidity module]
    C[DS18B20 temperature sensor]
    E[ESP32 firmware]
    P --> E
    T --> E
    U --> E
    C --> E
  end
  E -->|HTTPS POST JSON /api/readings| API[FastAPI on Render]
  API -->|SQLAlchemy + psycopg + SSL| DB[(Supabase PostgreSQL)]
  API -->|REST polling and authenticated WebSocket| WEB[React dashboard on Vercel]
  API -->|HTTPS email API request| EMAIL[Brevo]
  EMAIL --> INBOX[Alert recipient]
  DATA[Water quality CSV] --> TRAIN[Random Forest training script]
  TRAIN --> MODEL[Saved joblib model]
  MODEL --> API
```

The primary path is:

1. Sensors produce electrical signals or a digital temperature value.
2. ESP32 firmware samples and converts those values into pH, ppm, NTU, and °C values.
3. The ESP32 connects to Wi-Fi and sends one JSON reading to the public FastAPI endpoint over HTTPS every 30 seconds.
4. FastAPI validates the request, applies the turbidity fallback, stores the reading in Supabase PostgreSQL, calculates the model category, and evaluates alert rules.
5. The dashboard retrieves readings and status from the FastAPI API. It never connects directly to Supabase.
6. If an applicable model alert is pending and Brevo settings are configured, the backend submits an email request to Brevo over HTTPS.

## 3. Hardware, wiring, and firmware

### Sensors and firmware pins

| Measurement | Firmware connection | Pin | Data handling |
|---|---|---:|---|
| Temperature | DS18B20 via OneWire | GPIO 4 | Read digitally; also used for TDS temperature compensation. |
| TDS | Analog output | GPIO 35 | Average ADC samples; estimate voltage and ppm. |
| pH | Analog output | GPIO 32 | Average ADC samples; convert voltage using pH 7 and pH 4 calibration points. |
| Turbidity | Analog output | GPIO 34 | Average ADC samples; compensate for the configured voltage divider and estimate NTU. |

All sensor grounds must share a common ground with the ESP32. Protect ESP32 analog pins from voltages above their supported input range. The exact voltage limits depend on the board and circuit; the firmware assumes the signal has been conditioned appropriately.

### Sensor conversion details

The firmware uses 12-bit analog-to-digital conversion and averages 20 samples for the analog sensors to reduce noise. It computes TDS from compensated voltage using a polynomial approximation, where temperature compensation is based on the DS18B20 reading. pH is interpolated linearly between the configured pH 7 and pH 4 voltages. Turbidity uses a common analog-module voltage approximation and the `TURBIDITY_USES_DIVIDER` setting.

The pH constants currently in the sketch (`PH7_VOLTAGE = 1.65` and `PH4_VOLTAGE = 2.00`) are placeholders. Measure actual voltages with the probe in calibration buffer solutions and replace these constants. The turbidity formula also requires validation against known reference samples.

### Device connectivity and HTTPS

The sketch in `esp32/water_quality_monitor.ino`:

- Connects to a 2.4 GHz Wi-Fi network using `WIFI_SSID` and `WIFI_PASSWORD`.
- Gets current time from NTP before HTTPS certificate checks.
- Validates the Render host's TLS certificate with its bundled root CA.
- Sends JSON to `https://water-quality-monitor-dyac.onrender.com/api/readings`.
- Logs the payload and HTTP response to Serial Monitor at 115200 baud.
- Repeats sampling and submission at a 30-second interval.

The Wi-Fi strings in the checked-in sketch are placeholders. Set them on the local device before uploading. Never add the Supabase database password, backend authentication secret, or Brevo API key to the ESP32 firmware.

### Current turbidity fallback

Turbidity is currently unavailable. The firmware still sends the NTU estimate it calculates, but the backend replaces that submitted value with `DEFAULT_TURBIDITY_NTU` before storage and downstream processing. The default is **2.8 NTU**. This means dashboard readings, threshold checks, model assessment, and exported values use 2.8 NTU; the value is not a live turbidity measurement. The server environment can override this default. When the sensor is repaired, remove or change the backend override and calibrate the sensor before interpreting new readings.

## 4. Sensor request format and API validation

The ESP32 sends an HTTP `POST` request with the `Content-Type: application/json` header. A representative request body is:

```json
{
  "device_id": "WQM-001",
  "ph": 7.12,
  "tds": 245.0,
  "turbidity": 2.8,
  "temperature": 26.4
}
```

The backend uses the receipt time as the reading timestamp because the current ESP32 payload does not include `created_at`. Expected ranges enforced by the Pydantic request schema are:

| Field | Validation |
|---|---|
| `device_id` | Required string, 1–80 characters. |
| `ph` | Required number from 0 to 14. |
| `tds` | Required number from 0 to 100,000 ppm. |
| `turbidity` | Required number from 0 to 10,000 NTU; accepted, then replaced by the configured server fallback. |
| `temperature` | Required number from −50 to 150 °C. |

On a successful insert, the endpoint returns HTTP **201 Created** with the stored reading. Validation errors produce a 4xx response. The current sketch prints the HTTP status and response body, making this the first place to check if a device submission fails.

`POST /api/readings` is intentionally excluded from user-login requirements so the ESP32 can submit a reading without a browser token. That means the ingest endpoint currently has no per-device credential. For a public production service, add device authentication, request limits, and abuse monitoring.

## 5. Backend processing

The backend lives in `backend/app/main.py` and runs as a FastAPI application on Render. For each incoming reading it:

1. Parses and validates the JSON using the `ReadingIn` Pydantic model.
2. Applies the fixed server-side turbidity value.
3. Creates or updates the device record and marks the device online.
4. Creates a reading row in PostgreSQL through SQLAlchemy.
5. Evaluates configured parameter thresholds and the saved ML model.
6. Creates model or threshold alerts when the corresponding rules are met.
7. Publishes `reading.created` and any `alert.created` events to connected, authenticated WebSocket clients.
8. Queues an email request when the model predicts `Poor`, the email API is configured, and the retry cooldown has elapsed.

The backend also reconciles the latest `Poor` prediction during `GET /api/dashboard`. This ensures a persistent model alert can appear even if the current stored reading predates alert creation or the original insert flow did not create one.

### PostgreSQL and Supabase

Supabase hosts PostgreSQL. The backend connects using SQLAlchemy and the psycopg 3 driver over SSL; the frontend and ESP32 do not connect to Supabase directly. The database URL is stored only in the backend environment as `DATABASE_URL`.

The application stores data in four main tables:

- `devices`: device identity and latest connectivity status.
- `readings`: timestamped measurements associated with a device.
- `alerts`: threshold and model incidents, acknowledgement and resolution state, and email delivery metadata.
- `thresholds`: configurable project monitoring limits.

For IPv4-only deployments, use the Supabase session pooler connection string when appropriate. Database credentials must remain secret. The prototype creates tables and adds email tracking columns on application startup. A mature deployment should manage schema changes through versioned migrations.

## 6. Machine-learning assessment and alert rules

The backend loads `backend/app/water_quality_model.joblib`, trained by `backend/train_model.py`. It predicts a supplied-dataset category: `Good`, `Moderate`, or `Poor`. The current model uses the same four inputs the ESP32 reports: pH, TDS, turbidity, and temperature.

When the model predicts `Poor`, the backend creates or updates an unresolved critical model alert. Its score is the model's top-class output. That score is not calibrated as a real-world probability or confidence value. The training CSV is small and imbalanced, with only 10 `Good` rows, so especially the `Good` class is poorly supported. The model is not a drinking-water safety classifier validated against laboratory results or regulatory standards.

The default project parameter thresholds are pH 6.5–8.5, TDS up to 500 ppm, turbidity up to 5 NTU, and temperature 10–35 °C. They are configurable demonstration thresholds. A model prediction and a threshold alert are different alert paths: the model uses the classifier category; threshold events compare numeric readings with the configured values.

## 7. Backend to website connection

### Frontend API configuration

The frontend is a React + TypeScript Vite application in `src/`. Its API client is `src/services/api.ts`. The base address is read from the Vite build-time variable:

```env
VITE_API_BASE_URL=https://water-quality-monitor-dyac.onrender.com
```

For local development, use `http://localhost:8000`. The frontend sends browser requests to FastAPI, attaching an `Authorization: Bearer <token>` header to protected requests. The login route obtains a signed 24-hour token. The API stores that token in browser local storage. Sensor ingestion is the public exception used by the ESP32.

### REST requests and live updates

The dashboard initially requests the summary, reading history, alerts, and devices through REST endpoints. It refreshes backend data every 15 seconds while the app is open. It also opens an authenticated WebSocket at `/ws?token=...` for live readings and alerts; polling continues as a fallback.

Important endpoints include:

| Endpoint | Role in the website |
|---|---|
| `POST /api/auth/login` | User sign-in and bearer token. |
| `GET /api/auth/me` | Checks whether the saved browser token is valid. |
| `GET /api/dashboard` | Latest reading, device status, thresholds, alerts, and model assessment. |
| `GET /api/readings` | Historical readings for charts and tables. |
| `GET /api/alerts` | Alert history and email status. |
| `POST /api/alerts/{id}/acknowledge` | Acknowledge an alert. |
| `POST /api/alerts/{id}/resolve` | Resolve an alert. |
| `GET` / `PUT /api/thresholds` | Read and update monitoring limits. |
| `GET /api/analytics` | Statistics and historical series for a parameter/range. |
| `GET /api/devices` | Device status and metadata. |
| `GET /api/readings/export.csv` | Download reading history. |
| `WS /ws?token=...` | Live reading and alert events. |

### Browser CORS

The backend allows browser origins configured in `CORS_ORIGINS`. On Render, set this to the exact frontend origin, for example `https://hydroliq.vercel.app` (without a trailing slash). CORS applies to web browsers. It does not control the ESP32's HTTP client; the ESP32 instead needs working Wi-Fi, DNS, TLS, and a reachable backend URL.

## 8. Login and security settings

The browser's dashboard API reads require a signed bearer token. The local demo defaults are `admin` / `water123`; production must set a private `AUTH_USERNAME`, non-demo `AUTH_PASSWORD`, and unique `AUTH_TOKEN_SECRET`. With `APP_ENV=production`, the backend refuses to start if the demo password or demo signing secret is still active.

Keep secrets in the provider environment settings:

| Secret/config | Where it belongs |
|---|---|
| `DATABASE_URL` | Render backend environment only. |
| `AUTH_PASSWORD`, `AUTH_TOKEN_SECRET` | Render backend environment only. |
| `BREVO_API_KEY` | Render backend environment only. |
| Wi-Fi SSID/password | Local ESP32 sketch/device configuration. |
| `VITE_API_BASE_URL` | Vercel frontend configuration; this is a public API address, not a secret. |

## 9. Email alert delivery

For model `Poor` alerts, the backend calls Brevo's transactional email HTTPS endpoint. Required backend settings are `BREVO_API_KEY` and a registered/verified `BREVO_SENDER_EMAIL`; `BREVO_SENDER_NAME` is optional. `ALERT_EMAIL_TO` specifies the receiving address and defaults to the project's configured recipient.

Email retries are attempted at most once every 30 seconds when another incoming reading is processed or the dashboard endpoint is refreshed. The alert row records the attempt time, provider acceptance time, and the latest failure detail. A successful API response means Brevo accepted the request for processing; it does not confirm inbox delivery. Use Brevo's transactional email logs to inspect delivery, bounce, or suppression.

## 10. Deployment arrangement

- **ESP32:** connects from the local Wi-Fi network to the public Render API hostname using HTTPS.
- **Backend:** Render web service running `uvicorn app.main:app --host 0.0.0.0 --port $PORT` from the backend directory.
- **Database:** Supabase PostgreSQL reached only by the backend using `DATABASE_URL`.
- **Frontend:** Vercel static Vite deployment, built with `npm run build`; set `VITE_API_BASE_URL` to the Render URL.
- **CORS:** set backend `CORS_ORIGINS` to the deployed Vercel site origin.

The backend's environment variables are read by the running service after deployment. Vite environment variables are embedded during frontend build, so changes to `VITE_API_BASE_URL` require a frontend redeploy. Backend code or backend secret changes require a Render deploy. If code changes affect both sides, deploy both services.

## 11. Step-by-step local connection and verification

1. **Configure Supabase.** Create the PostgreSQL project and copy its connection URI. Put it in `backend/.env` as `DATABASE_URL`; do not commit this file.
2. **Start FastAPI.** Install Python requirements, configure the environment, then run from `backend/`:

   ```powershell
   uvicorn app.main:app --reload
   ```

3. **Check API health.** Open `http://localhost:8000/health`; the expected response contains `"status":"ok"`.
4. **Configure the frontend.** Set root `.env` to `VITE_API_BASE_URL=http://localhost:8000` and `VITE_ENABLE_MOCK_DATA=false`.
5. **Start Vite.** From the project root run `npm install` once, then `npm run dev`; open `http://localhost:5173` and sign in using the configured backend user.
6. **Prepare ESP32.** Set Wi-Fi credentials, install the ESP32 Arduino board package plus `OneWire` and `DallasTemperature`, and set/calibrate sensor constants.
7. **Upload and inspect.** Flash the sketch, open Serial Monitor at 115200 baud, and watch for Wi-Fi connection, successful time sync, measurement lines, and an HTTP `201` response.
8. **Check the data path.** Confirm the timestamp and new values appear in the dashboard and reading history. Confirm that the device is shown online and that the chart updates.
9. **Check alert behavior.** A `Poor` prediction should create a persistent model alert. When Brevo is configured, inspect the alert's email status and Brevo logs.

## 12. Troubleshooting by layer

| Symptom | What to check |
|---|---|
| ESP32 never connects to Wi-Fi | Verify SSID/password, 2.4 GHz availability, signal strength, and router client restrictions. |
| NTP sync fails | Confirm Wi-Fi and outbound DNS/time access; TLS upload is deferred until device time is plausible. |
| HTTPS certificate validation fails | Check NTP synchronization and that the bundled CA remains valid for the backend host's certificate chain. |
| Serial output shows HTTP 422 | Inspect JSON fields/ranges and sensor values; backend validation rejected the payload. |
| Serial output shows HTTP 500 | Review Render backend logs for a database or application error. |
| HTTP 201 appears but website has no data | Confirm Vercel `VITE_API_BASE_URL` points to the same Render service, login is valid, and the website has refreshed. |
| Browser console shows CORS error | Add the exact Vercel origin to Render `CORS_ORIGINS`, save, and redeploy the backend. |
| Dashboard says reconnecting | Check Render health endpoint, backend service status, API base URL, auth token, and browser network requests. |
| Device appears offline | Confirm successful 201 uploads continue within the configured heartbeat window; the app marks stale devices offline. |
| Turbidity never changes on dashboard | This is expected while the backend override uses `DEFAULT_TURBIDITY_NTU`. Check the Render variable and remove/change the override after sensor repair. |
| Email status is retry pending | Check the recorded error and Render logs; confirm Brevo API key, verified sender address, recipient setting, deployment, and a later reading/dashboard refresh. Check Brevo logs for accepted or bounced messages. |
| Chart has no points | Ensure stored readings exist for the selected range and that the frontend is using the real backend rather than mock mode. |

## 13. Limitations and future improvements

- Add a device-specific token or signed request for `/api/readings`; the endpoint is currently public for firmware simplicity.
- Replace startup schema changes with versioned migrations.
- Calibrate sensors with lab-grade references and record calibration history.
- Remove the turbidity fallback after repairing and calibrating the hardware.
- Collect more balanced training examples and evaluate the model on independent, representative samples.
- Calibrate predicted probabilities if the score will be interpreted probabilistically.
- Implement notification delivery webhooks so the dashboard can distinguish API acceptance from final email delivery.
- Add monitoring for API availability, database failures, and missed sensor updates.
- Continue to require laboratory testing for drinking-water safety decisions.

## Appendix A — Key source files

- `esp32/water_quality_monitor.ino` — complete device firmware and HTTPS posting logic.
- `backend/app/main.py` — API routes, database models, validation, thresholds, model integration, alerts, and email API requests.
- `backend/app/water_quality_model.joblib` — deployable classifier artifact.
- `backend/train_model.py` — script that trains the classifier from the CSV dataset.
- `src/services/api.ts` — browser REST client and bearer-token handling.
- `src/App.tsx` — dashboard state, REST refresh, WebSocket handling, and application screens.
- `src/types.ts` — frontend API data contracts.
- `src/styles.css` — visual styles.
