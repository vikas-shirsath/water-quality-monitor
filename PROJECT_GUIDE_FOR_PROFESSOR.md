# Smart Water Quality Monitoring and Alert System

**Project guide and technical report**  
**Prepared for:** Project evaluation  
**Student:** [Add student name]  
**Date:** 3 November 2026

## 1. Project summary

This project is an IoT prototype that collects water-related measurements from an ESP32, stores them in a Supabase-hosted PostgreSQL database, estimates a dataset category with a machine-learning model, and presents readings and alerts in a web dashboard. The measured parameters are pH, total dissolved solids (TDS), turbidity, and temperature.

The system is intended for learning, demonstrations, and preliminary monitoring. The model predicts labels from the supplied dataset; neither its score nor the sensor readings certify that water is safe to drink. Decisions about drinking water require appropriate laboratory testing.

## 2. Goals

- Collect periodic water measurements using an ESP32 and connected sensors.
- Transmit measurements securely to a cloud-hosted API.
- Store readings, device state, thresholds, and alerts in PostgreSQL.
- Visualize recent readings, history, and model output in a web application.
- Create a persistent dashboard alert when the model predicts the `Poor` category.
- Submit alert emails through an HTTPS email provider API.

## 3. System architecture

```mermaid
flowchart LR
  S[Water sensors] --> E[ESP32 firmware]
  E -->|HTTPS POST every 30 seconds| A[FastAPI backend on Render]
  A -->|SQLAlchemy / psycopg SSL| D[(Supabase PostgreSQL)]
  A -->|REST API and WebSocket| F[React and TypeScript dashboard on Vercel]
  A -->|HTTPS API request| M[Brevo transactional email API]
  M --> I[Alert recipient inbox]
  T[CSV training dataset] --> L[Random Forest training script]
  L --> J[Saved model artifact]
  J --> A
```

The frontend communicates with FastAPI; it does not connect directly to PostgreSQL. The ESP32 posts JSON readings to the backend. The backend validates and stores readings, computes the dataset-category prediction, evaluates alert rules, and returns data to the dashboard. WebSocket events are used to deliver new readings and alerts while the dashboard is open; periodic REST refresh is also enabled.

## 4. Main technologies and repository layout

| Area | Technology | Main files |
|---|---|---|
| Dashboard | React, Vite, TypeScript, React Router, Recharts, Lucide | `src/App.tsx`, `src/styles.css`, `src/services/api.ts`, `src/types.ts` |
| API and business logic | FastAPI, Pydantic, SQLAlchemy, Uvicorn | `backend/app/main.py` |
| Database | Supabase PostgreSQL, accessed with psycopg 3 over SSL | `DATABASE_URL` in the backend environment |
| Classification | scikit-learn Random Forest | `backend/train_model.py`, `backend/app/water_quality_model.joblib` |
| Training data | CSV water-quality dataset | `dataset/Water Quality Classification for Rural Areas.csv` |
| Device | ESP32 Arduino sketch | `esp32/water_quality_monitor.ino` |
| Example telemetry | Python seed utility | `backend/seed.py` |

## 5. Hardware and firmware

### Sensors and ESP32 pins

| Measurement | Sensor connection in firmware | Firmware pin | Notes |
|---|---|---:|---|
| Temperature | DS18B20 using OneWire | GPIO 4 | Temperature is also used to compensate the TDS voltage. |
| TDS | Analog sensor output | GPIO 35 | The firmware converts ADC voltage to an approximate ppm value. |
| pH | Analog pH module output | GPIO 32 | Requires calibration using buffer solutions and the voltage at the ESP32 pin. |
| Turbidity | Analog turbidity module output | GPIO 34 | The sketch estimates NTU from voltage and assumes the configured divider setting. |

Analog inputs must stay within the ESP32 board’s allowed input voltage. Sensor and board grounds must be connected. The pH calibration values currently in the sketch (`1.65 V` at pH 7 and `2.00 V` at pH 4) are placeholders and must be replaced with measured calibration values for the actual probe and circuit.

### Firmware sampling and calculations

The sketch samples and posts every 30 seconds. It averages 20 ADC samples per analog sensor. TDS uses temperature compensation and a polynomial approximation. pH is calculated by linear interpolation between the configured pH 7 and pH 4 calibration voltages. Turbidity uses a voltage-based approximation intended for a common analog turbidity module.

The firmware connects to 2.4 GHz Wi-Fi, obtains time from NTP, validates the backend’s TLS certificate using the bundled public root CA, and sends an HTTPS `POST` request to `/api/readings`. Wi-Fi credentials are placeholders in the source; enter the local Wi-Fi SSID and password before uploading. Do not put database credentials or email API keys in ESP32 firmware.

**Current turbidity fallback:** the ESP32 sketch still reads and sends its turbidity estimate. The backend intentionally replaces the submitted turbidity with the configurable server-side value `DEFAULT_TURBIDITY_NTU`, which defaults to **2.8 NTU**, because the turbidity sensor is not working. Therefore the dashboard, alerts, database, and ML model currently use 2.8 NTU rather than the actual sensor reading. This is a placeholder and should not be described as measured data. After repairing the sensor, change or remove the backend override and validate the sensor calibration.

### Arduino IDE setup

1. Install the ESP32 board support package in Arduino IDE.
2. Install the `OneWire` and `DallasTemperature` libraries.
3. Open `esp32/water_quality_monitor.ino`.
4. Enter Wi-Fi credentials and replace the pH calibration placeholders with measured values.
5. Select the correct ESP32 board and serial port, then compile and upload.
6. Open Serial Monitor at **115200 baud**. Check Wi-Fi, clock synchronization, sensor values, and the HTTP response. A successful backend insert returns HTTP `201`.

## 6. Backend and database

The backend is a FastAPI application. SQLAlchemy maps application records to PostgreSQL tables. On startup the prototype creates its tables and performs small additive migrations for email status columns. Database passwords remain on the backend and are never included in browser bundles or device firmware.

### Database entities

- **`devices`** — device ID, name, online status, last-seen time, firmware version, and sample interval.
- **`readings`** — device ID, pH, TDS, turbidity, temperature, and timestamp.
- **`alerts`** — alert parameter, measured/predicted value, threshold, severity, acknowledgement/resolution state, and email attempt status.
- **`thresholds`** — configured pH, TDS, turbidity, and temperature monitoring limits.

The default project thresholds are pH 6.5–8.5, TDS maximum 500 ppm, turbidity maximum 5 NTU, and temperature 10–35 °C. These are configurable project rules, not a certification standard.

### API endpoints

| Endpoint | Purpose |
|---|---|
| `GET /health` or `GET /api/health` | Health check; public. |
| `POST /api/auth/login` | Checks the configured username/password and issues a signed 24-hour bearer token. |
| `GET /api/dashboard` | Latest reading, device state, current model assessment, thresholds, and recent alerts. It also reconciles a current `Poor` prediction into a persisted alert. |
| `GET /api/readings` | Paginated reading history. |
| `POST /api/readings` | Validates and stores an ESP32 reading, then evaluates thresholds and the model. This device-ingest endpoint is currently public so the ESP32 can post without a user token. |
| `GET /api/readings/export.csv` | Downloads reading history as CSV. |
| `GET /api/analytics` | Computes summary statistics for a selected parameter and time range. |
| `GET /api/alerts` | Lists alert records. |
| `POST /api/alerts/{id}/acknowledge` | Acknowledges an alert. |
| `POST /api/alerts/{id}/resolve` | Resolves an alert. |
| `GET` / `PUT /api/thresholds` | Reads or updates project thresholds. |
| `GET` / `POST /api/devices` | Lists or registers devices. |
| `WS /ws?token=...` | Authenticated WebSocket for live reading and alert events. |

All `/api` routes other than health, login, and ESP32 reading ingestion require a bearer token. The web app stores the returned token in browser local storage and attaches it to protected API requests.

## 7. Machine-learning model

The project trains a Random Forest classifier to predict one of the dataset’s `Water_Quality` labels: `Good`, `Moderate`, or `Poor`. The model uses the four fields currently available from the ESP32: pH, TDS, turbidity, and temperature. Conductivity and dissolved oxygen are present in the training data but omitted because the current device does not report them.

Training settings in `backend/train_model.py` include 500 trees, a minimum leaf size of 2, balanced subsampling by class, square-root feature selection, a fixed random seed, and a stratified 80/20 train/test split. The saved artifact is `backend/app/water_quality_model.joblib`; the reported holdout metrics are in `backend/app/water_quality_model_metrics.json`.

The checked-in dataset has 450 rows: 10 `Good`, 82 `Moderate`, and 358 `Poor`. The saved holdout report shows 90 test rows, 93.33% accuracy, and macro-F1 of about 0.731. The minority `Good` category has only two examples in the holdout set, so its reported performance is highly uncertain. The dashboard’s score is the model’s maximum class probability output; it is **not calibrated real-world confidence** and is **not a drinking-water safety result**.

**Reproducibility note:** the current CSV is stored under `dataset/`, while `backend/train_model.py` currently constructs a path under `ml model/`. Before rerunning training, update the `DATASET` path in the script to `ROOT / "dataset" / "Water Quality Classification for Rural Areas.csv"`, or place the file at the path the script expects. The checked-in model artifact can still be loaded by the running backend.

## 8. Alert and email behavior

1. On every incoming sample, the backend evaluates configured parameter thresholds and obtains the model prediction.
2. If the model predicts `Poor`, the backend creates or updates an unresolved critical model alert.
3. The dashboard also checks the current prediction and persists a missing `Poor` alert. This covers a prediction that was already present in stored readings before alert creation was available.
4. If Brevo is configured, the backend submits an email using HTTPS. A successful response means Brevo accepted the API request; it does not prove the message reached the inbox. Delivery, bounce, or suppression should be checked in Brevo’s transactional email logs.
5. Failed requests are recorded in the alert and retried no more than once every 30 seconds when a new sensor reading is processed or the dashboard is refreshed.

The recipient is controlled by `ALERT_EMAIL_TO` (default `vikasshirsath04@gmail.com`). The sender address must be registered and verified in Brevo. A user may acknowledge or resolve an alert in the dashboard. A resolved incident can produce a new alert if the model continues to predict `Poor`.

## 9. Frontend features

- **Dashboard:** current sensor cards, model assessment, live telemetry graph, recent alerts, and device status.
- **Analytics:** aggregates readings by selected parameter and time range.
- **Readings:** searchable historical table with CSV export.
- **Alerts:** alert severity, status, email API status/error, acknowledgement, and resolution actions.
- **Devices:** device online state and registration information.
- **Settings:** editable monitoring thresholds.

The dashboard uses REST polling as a fallback and opens a WebSocket for live updates. It refreshes backend data periodically while the page remains open.

## 10. Local development setup

### Frontend

1. Install Node.js 20 or newer.
2. From the repository root, run `npm install`.
3. Set the root `.env` values, especially `VITE_API_BASE_URL=http://localhost:8000` and `VITE_ENABLE_MOCK_DATA=false`.
4. Run `npm run dev` and open `http://localhost:5173`.

### Backend

1. Install Python 3.11 or newer.
2. Create and activate a virtual environment in `backend/`.
3. Run `pip install -r requirements.txt`.
4. Copy `backend/.env.example` to `backend/.env` and set `DATABASE_URL` to the Supabase PostgreSQL connection URI. Use the Supabase session pooler for IPv4-only networks and keep the password secret.
5. Set `CORS_ORIGINS=http://localhost:5173` for local use.
6. From the `backend/` directory, run `uvicorn app.main:app --reload`.
7. Open `http://localhost:8000/docs` for the interactive API documentation.
8. Optional: run `python seed.py` from `backend/` to add three days of representative synthetic readings to a development database. Do not seed production data.

The local demo login defaults are `admin` / `water123`. Production deployments must set `AUTH_USERNAME`, a non-demo `AUTH_PASSWORD`, and a unique `AUTH_TOKEN_SECRET`; the backend refuses production startup if the demo password or signing secret remains. Configure `APP_ENV=production` in Render.

To generate a new token secret locally, Python can print one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Never put the database URL, Brevo key, or auth secret in Vite variables, firmware, source control, or screenshots.

## 11. Cloud deployment overview

- **Frontend:** deploy the Vite app to Vercel with the repository root as project root, build command `npm run build`, output directory `dist`, and `VITE_API_BASE_URL` set to the Render API base URL.
- **Backend:** deploy `backend/` as a Render web service. Install from `requirements.txt`; start with `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
- **CORS:** set `CORS_ORIGINS` on Render to the exact Vercel frontend origin, such as `https://your-app.vercel.app`.
- **Database:** set `DATABASE_URL` to the Supabase PostgreSQL URI on Render only.
- **Email:** set `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`, optional `BREVO_SENDER_NAME`, and `ALERT_EMAIL_TO` on Render. Use a verified Brevo sender. The API key is a secret and must not be committed.
- **Authentication:** set `APP_ENV=production`, `AUTH_USERNAME`, `AUTH_PASSWORD`, and `AUTH_TOKEN_SECRET` on Render.
- **Turbidity fallback:** set `DEFAULT_TURBIDITY_NTU=2.8` unless a different fixed placeholder is needed while the sensor is unavailable.

After changing environment variables or source code, redeploy the relevant service. Deploy both the backend and frontend when changes affect both.

## 12. Known limitations and future work

- The classifier is based on a small, imbalanced dataset and has especially weak evidence for `Good` because that label has only 10 training rows.
- The predicted score is not calibrated confidence. Model labels do not directly prove potability.
- Turbidity is currently replaced with a fixed server-side value, which limits the interpretation of model output and turbidity alerts.
- pH and turbidity conversion formulas are approximate and require calibration against reference instruments and solutions.
- Sensor ingestion currently has no per-device authentication token. A production-grade system should authenticate each device and rate-limit its endpoint.
- Tables are created and amended at startup for prototype convenience. A production system should use versioned database migrations.
- Email status indicates provider API acceptance, not final delivery; delivery events/webhooks would provide stronger end-to-end status.
- Water safety decisions require laboratory measurements and applicable regulatory limits.

## Appendix A — Complete ESP32 firmware

The code below is copied from `esp32/water_quality_monitor.ino`. Update the Wi-Fi placeholders and pH calibration values before uploading. The backend currently replaces the firmware’s turbidity field with its configured server default.

```cpp
#include <OneWire.h>
#include <DallasTemperature.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <math.h>
#include <time.h>

// -------- Edit these Wi-Fi credentials before uploading --------
const char *WIFI_SSID = "YOUR_2_4_GHZ_WIFI_NAME";
const char *WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";

// Render TLS trust anchor. This certificate is public; refresh it if the host CA changes.
static const char RENDER_ROOT_CA[] = R"CERT(
-----BEGIN CERTIFICATE-----
MIIDdTCCAl2gAwIBAgILBAAAAAABFUtaw5QwDQYJKoZIhvcNAQEFBQAwVzELMAkG
A1UEBhMCQkUxGTAXBgNVBAoTEEdsb2JhbFNpZ24gbnYtc2ExEDAOBgNVBAsTB1Jv
b3QgQ0ExGzAZBgNVBAMTEkdsb2JhbFNpZ24gUm9vdCBDQTAeFw05ODA5MDExMjAw
MDBaFw0yODAxMjgxMjAwMDBaMFcxCzAJBgNVBAYTAkJFMRkwFwYDVQQKExBHbG9i
YWxTaWduIG52LXNhMRAwDgYDVQQLEwdSb290IENBMRswGQYDVQQDExJHbG9iYWxT
aWduIFJvb3QgQ0EwggEiMA0GCSqGSIb3DQEBAQUAA4IBDwAwggEKAoIBAQDaDuaZ
jc6j40+Kfvvxi4Mla+pIH/EqsLmVEQS98GPR4mdmzxzdzxtIK+6NiY6arymAZavp
xy0Sy6scTHAHoT0KMM0VjU/43dSMUBUc71DuxC73/OlS8pF94G3VNTCOXkNz8kHp
1Wrjsok6Vjk4bwY8iGlbKk3Fp1S4bInMm/k8yuX9ifUSPJJ4ltbcdG6TRGHRjcdG
snUOhugZitVtbNV4FpWi6cgKOOvyJBNPc1STE4U6G7weNLWLBYy5d4ux2x8gkasJ
U26Qzns3dLlwR5EiUWMWea6xrkEmCMgZK9FGqkjWZCrXgzT/LCrBbBlDSgeF59N8
9iFo7+ryUp9/k5DPAgMBAAGjQjBAMA4GA1UdDwEB/wQEAwIBBjAPBgNVHRMBAf8E
BTADAQH/MB0GA1UdDgQWBBRge2YaRQ2XyolQL30EzTSo//z9SzANBgkqhkiG9w0B
AQUFAAOCAQEA1nPnfE920I2/7LqivjTFKDK1fPxsnCwrvQmeU79rXqoRSLblCKOz
yj1hTdNGCbM+w6DjY1Ub8rrvrTnhQ7k4o+YviiY776BQVvnGCv04zcQLcFGUl5gE
38NflNUVyRRBnMRddWQVDf9VMOyGj/8N7yy5Y0b2qvzfvGn9LhJIZJrglfCm7ymP
AbEVtQwdpf5pLGkkeB6zpxxxYu7KyJesF12KwvhHhm4qxFYxldBniYUr+WymXUad
DKqC5JlR3XC321Y9YeRq4VzW9v493kHMB65jUr9TU/Qr6cf9tveCX4XSQRjbgbME
HMUfpIBvFSDJ3gyICh3WZlXi/EjJKSZp4A==
-----END CERTIFICATE-----
)CERT";


// -------- Wi-Fi and backend --------
const char *DEVICE_ID = "WQM-001";
const char *API_URL = "https://water-quality-monitor-dyac.onrender.com/api/readings";

// The API/device heartbeat is configured for 30 seconds.
const unsigned long SAMPLE_INTERVAL_MS = 30000UL;

// -------- Sensor pins --------
#define TEMP_PIN 4
#define TDS_PIN 35
#define PH_PIN 32
#define TURBIDITY_PIN 34

// Calibrate these from the pH 7 and pH 4 buffer readings on GPIO32.
// Values below are placeholders; replace them with measured voltages.
float PH7_VOLTAGE = 1.65f;
float PH4_VOLTAGE = 2.00f;

// true when the turbidity output uses the 10k + 20k voltage divider.
#define TURBIDITY_USES_DIVIDER true

OneWire oneWire(TEMP_PIN);
DallasTemperature tempSensor(&oneWire);
WiFiClientSecure tlsClient;
bool clockIsSet = false;

int readAverage(int pin, int samples = 20) {
  long sum = 0;
  for (int i = 0; i < samples; i++) {
    sum += analogRead(pin);
    delay(5);
  }
  return static_cast<int>(sum / samples);
}

bool connectWiFi() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.printf("Connecting to Wi-Fi: %s\n", WIFI_SSID);
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

    const unsigned long started = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - started < 20000UL) {
      delay(250);
      Serial.print('.');
    }
    Serial.println();

    if (WiFi.status() != WL_CONNECTED) {
      Serial.println("Wi-Fi connection failed; will retry next sample.");
      return false;
    }

    Serial.print("Wi-Fi connected. IP: ");
    Serial.println(WiFi.localIP());
  }

  // Certificate-date validation needs a real clock. Set it over NTP before
  // the first TLS request; Render's certificate is checked by the CA below.
  if (!clockIsSet) {
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    const unsigned long started = millis();
    time_t now = time(nullptr);
    while (now < 1700000000 && millis() - started < 15000UL) {
      delay(250);
      now = time(nullptr);
    }
    clockIsSet = now >= 1700000000;
    if (!clockIsSet) {
      Serial.println("NTP time sync failed; TLS request deferred.");
      return false;
    }
    Serial.println("Clock synchronized for HTTPS certificate validation.");
  }
  return true;
}

bool postReading(float ph, float tdsPpm, float turbidityNtu, float tempC) {
  if (!connectWiFi()) return false;

  char payload[256];
  const int length = snprintf(
      payload, sizeof(payload),
      "{\"device_id\":\"%s\",\"ph\":%.2f,\"tds\":%.1f,\"turbidity\":%.1f,\"temperature\":%.2f}",
      DEVICE_ID, ph, tdsPpm, turbidityNtu, tempC);
  if (length <= 0 || length >= static_cast<int>(sizeof(payload))) {
    Serial.println("Could not format the sensor payload.");
    return false;
  }

  HTTPClient http;
  http.setConnectTimeout(60000);
  http.setTimeout(60000);
  if (!http.begin(tlsClient, API_URL)) {
    Serial.println("Could not initialize HTTPS request.");
    return false;
  }

  http.addHeader("Content-Type", "application/json");
  Serial.print("POST ");
  Serial.println(API_URL);
  Serial.print("Payload: ");
  Serial.println(payload);

  const int statusCode = http.POST(reinterpret_cast<uint8_t *>(payload), length);
  const String response = statusCode > 0 ? http.getString() : http.errorToString(statusCode);
  Serial.printf("Backend response: HTTP %d — %s\n", statusCode, response.c_str());
  http.end();
  return statusCode == 201;
}

void setup() {
  Serial.begin(115200);
  delay(200);
  tempSensor.begin();

  analogReadResolution(12);
  analogSetPinAttenuation(TDS_PIN, ADC_11db);
  analogSetPinAttenuation(PH_PIN, ADC_11db);
  analogSetPinAttenuation(TURBIDITY_PIN, ADC_11db);

  // Validate the Render HTTPS certificate against the bundled root CA.
  tlsClient.setCACert(RENDER_ROOT_CA);

  connectWiFi();
  Serial.println("Water quality monitor ready.");
}

void loop() {
  // -------- Temperature (DS18B20) --------
  tempSensor.requestTemperatures();
  const float tempC = tempSensor.getTempCByIndex(0);
  if (tempC == DEVICE_DISCONNECTED_C || !isfinite(tempC) || tempC < -55.0f || tempC > 125.0f) {
    Serial.println("Temperature sensor missing/invalid; skipping upload (temperature is required by the API).");
    delay(SAMPLE_INTERVAL_MS);
    return;
  }
  Serial.printf("Temperature: %.2f C\n", tempC);

  // -------- TDS --------
  const int tdsRaw = readAverage(TDS_PIN);
  const float tdsVoltage = tdsRaw * 3.3f / 4095.0f;
  const float compensation = 1.0f + 0.02f * (tempC - 25.0f);
  const float compensatedVoltage = tdsVoltage / compensation;
  float tdsPpm = (133.42f * compensatedVoltage * compensatedVoltage * compensatedVoltage
                  - 255.86f * compensatedVoltage * compensatedVoltage
                  + 857.39f * compensatedVoltage) * 0.5f;
  if (!isfinite(tdsPpm)) {
    Serial.println("Invalid TDS measurement; skipping upload.");
    delay(SAMPLE_INTERVAL_MS);
    return;
  }
  if (tdsPpm < 0.0f) tdsPpm = 0.0f;
  Serial.printf("TDS raw=%d voltage=%.3f V value=%.1f ppm\n", tdsRaw, tdsVoltage, tdsPpm);

  // -------- pH --------
  const int phRaw = readAverage(PH_PIN);
  const float phVoltage = phRaw * 3.3f / 4095.0f;
  const float calibrationSpan = PH4_VOLTAGE - PH7_VOLTAGE;
  if (fabsf(calibrationSpan) < 0.001f) {
    Serial.println("pH calibration voltages are invalid; check PH7_VOLTAGE/PH4_VOLTAGE.");
    delay(SAMPLE_INTERVAL_MS);
    return;
  }
  const float phValue = 7.0f + (phVoltage - PH7_VOLTAGE) * (4.0f - 7.0f) / calibrationSpan;
  Serial.printf("pH raw=%d voltage=%.3f V value=%.2f\n", phRaw, phVoltage, phValue);

  // API validation accepts pH only within 0..14. Do not upload an uncalibrated
  // or disconnected sensor value as if it were a valid measurement.
  if (!isfinite(phValue) || phValue < 0.0f || phValue > 14.0f || phVoltage < 0.05f || phVoltage > 3.2f) {
    Serial.println("pH measurement outside API/calibration range; skipping upload.");
    delay(SAMPLE_INTERVAL_MS);
    return;
  }

  // -------- Turbidity --------
  const int turbRaw = readAverage(TURBIDITY_PIN);
  const float turbidityPinVoltage = turbRaw * 3.3f / 4095.0f;
  const float turbiditySensorVoltage = TURBIDITY_USES_DIVIDER
      ? turbidityPinVoltage * 1.5f
      : turbidityPinVoltage;

  float ntu;
  if (turbiditySensorVoltage < 2.5f) {
    ntu = 3000.0f;
  } else {
    ntu = -1120.4f * turbiditySensorVoltage * turbiditySensorVoltage
          + 5742.3f * turbiditySensorVoltage - 4352.9f;
    if (ntu < 0.0f) ntu = 0.0f;
  }
  Serial.printf("Turbidity raw=%d pin=%.3f V sensor=%.3f V value=%.1f NTU\n",
                turbRaw, turbidityPinVoltage, turbiditySensorVoltage, ntu);

  // The backend validates turbidity in the 0..10000 range.
  if (!isfinite(ntu) || ntu < 0.0f || ntu > 10000.0f) {
    Serial.println("Turbidity measurement outside API range; skipping upload.");
  } else {
    postReading(phValue, tdsPpm, ntu, tempC);
  }

  Serial.println("----------------------------");
  delay(SAMPLE_INTERVAL_MS);
}


```
