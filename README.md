# Sensee

Gesture-powered control for your space.

Sensee is a local engine that watches your camera and executes gesture-driven actions in real time. Configure mappings through a built-in web dashboard — no app install required — or use the optional mobile app.

The goal is a plug-and-play experience: power the device, open the dashboard in your browser, map gestures to actions, and control your environment naturally.

## Demo Showcase

https://github.com/user-attachments/assets/64bbf61c-e38d-4bf4-9064-bd26c9c91c62

## The Experience

Think of Sensee like this:

1. You plug in your Sensee device (PC or Raspberry Pi).
2. You open `sensee.local:8000` in your browser (or the auto-opened dashboard).
3. You add a mapping — choose a target (e.g. TV), a gesture (e.g. Open Palm), and an action (e.g. Volume Up).
4. The camera sees your gesture and the action runs.

The web dashboard handles setup and configuration, while the engine handles real-time detection and execution.

The dashboard shows when the camera is ready, when Sensee is waiting for its wake gesture, and when it is listening. Enable **Require a wake gesture** in gesture settings to use a timed listening window. **Pause gestures** stops gesture-triggered TV and PC actions for this engine session (including cursor gestures). A command already sent to a device cannot be recalled. Resume starts a fresh wake window only after you perform the wake gesture again if wake mode is enabled. The camera preview, configuration, and voice controls are separate; pausing gestures does not turn them off. Pause resets when the engine restarts.

## The Loop

### 1. Configure

The web dashboard (served by the engine itself) is the control center for:

- Adding gesture-to-action mappings
- Editing and deleting mappings
- Pairing with Home Assistant devices
- Adjusting gesture and camera settings

An optional Flutter mobile app is also available for users who prefer a native experience with automatic network discovery.

### 2. Detect

The engine continuously processes camera frames and recognizes hand gestures in real time.

### 3. Execute

When a mapping is matched, Sensee routes the action to the right target:

- Smart Home / Home Assistant actions
- IR-style device actions (future implementation, not ready yet)
- PC actions

## Product Vision

The product is designed as a consumer flow:

- Plug in your Sensee device (Raspberry Pi or PC)
- Open the web dashboard or phone app
- Configure gestures in a guided UI
- Start controlling devices instantly

The long-term direction is a seamless hardware + software experience where setup feels as simple as onboarding a smart speaker.

## Setup For Non Developers

1. Download the latest Windows zip from the [Releases page](https://github.com/RafailAndreou/sensee/releases)
2. Extract the zip
3. Run the executable (`sensee.exe`)
4. The web dashboard will auto-open in your browser, or navigate to `http://sensee.local:8000`
   Open the dashboard or connect the mobile app to configure Sensee directly; no security code is required.
5. Open Settings and put your Home Assistant URL and token (Home Assistant URL is `http://localhost:8123` by default)
   **If you don't know how to setup Home Assistant check [raspi/docker/dockertutorial.md](raspi/docker/dockertutorial.md) or https://www.home-assistant.io/docs/**

### Optional: Mobile App

You can also download the latest Android APK from the [Releases page](https://github.com/RafailAndreou/sensee/releases) for a native experience with automatic device discovery. The app and the engine must be on the same network (no internet access required).

## Technical Setup (Developer Section)

This section keeps the implementation details separate from the user experience narrative.

### Prerequisites

- Python 3.10+
- Webcam
- Flutter SDK (optional, only if building the mobile app)

### Run the Engine (Python)

```powershell
cd raspi
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python gesture.py
```

On a Windows x64 PC with a camera, open the dashboard and check the Camera view.
For an Android TV or Google TV running **Android TV Remote Service v2**, use
**Connect Android / Google TV** on the empty dashboard (or **+ → TV → Android / Google TV · Direct volume control**). Select the discovered
TV or enter its private IPv4 address. Request the code, enter the six characters
displayed on the TV, then choose Increase or Decrease volume, a gesture and hand,
and **Add Mapping**. Enable listening (and perform your wake gesture if configured).
The TV must support volume keys; fixed-volume or external audio systems may handle them differently.

Direct mode supports one paired TV per Windows account. Replacing it requires a
new TV code. The local client certificate and private key stay in the user's
`%LOCALAPPDATA%/Sensee/androidtv` directory, separate from the portable program.
The saved TV certificate fingerprint is checked before sending volume commands.
Use the existing trusted-LAN dashboard; no TV PIN is saved. Direct mode needs
neither Home Assistant nor Docker. Existing Home Assistant mappings still use
their configured transport. Set `SENSEE_HA_AUTOSTART=1` to request Compose
startup before configuring Home Assistant on a fresh installation.

To build a private portable candidate on Windows x64, use a fresh Python 3.11
x64 environment and run the installation commands above, then
`python build_exe.py` from `raspi`. Extract `dist/sensee-x64.zip` on the
test PC and launch `sensee-x64/sensee-x64.exe` with the entire extracted folder
intact. Native Windows build and clean-PC execution require a Windows runner.

Running `gesture.py` starts the FastAPI server and opens the web UI in your browser (`/web`) on the first available port from `8000-8004`.

For operation without the local camera window, set `SENSEE_PREVIEW=0` before
starting the engine. Recognition continues, and LAN clients can still open
the video stream. Stream JPEGs are encoded only while a client is watching,
at a maximum of 15 frames per second, independently of recognition.

Camera changes saved through the dashboard or API reopen capture automatically.
Settings are cached in memory; restart the engine after editing JSON files
directly. Dashboard and API saves invalidate the cache automatically.

Touch confirmations use distinct, fresh recognition results. Losing tracking
resets confirmations and interrupts wake holds. Confirmed touch transitions and
device commands use bounded queues that preserve order; continuous inputs keep
the latest state. All camera commands expire 100 ms after their original
inference timestamp, including confirmed touches and commands waiting for a
device worker. Queuing never resets their age. Before dispatch, a command must
also agree with the latest processed gesture on the same hand. Changing gestures,
clearly releasing a touch, or losing tracking cancels pending commands; returning
to the same gesture does not revive them.

Continuous controls require a current match. Confirmed one-shot touches allow up
to 50 ms of uncertain recognition while the hand remains visible. For contacts,
separation beyond 1.2 times the detection threshold counts as a definite release;
smaller threshold fluctuations can use that grace period. The 100 ms overall limit
still applies. These defaults need validation on the target camera and hardware.
Home Assistant requests and TV wake fallbacks check the same guard before sending,
so delayed wake retries beyond the deadline are skipped. Requests already sent
cannot be recalled. An action overlay indicates accepted dispatch, rather than
confirmation that a physical device has responded.

Voice capture keeps about one second of pending audio. If transcription falls
behind and speech is interrupted by overflow, the engine waits for a pause
before collecting a new utterance. Disabling voice or changing its settings
cancels pending transcription output.

### Run the Surface Controller App (Flutter, Optional)

```powershell
cd mobile/surface_controller
flutter pub get
flutter run
```

### Home Assistant Connect

Create a `ha_config.json` file in the server folder with the following format (check [raspi/docker/dockertutorial.md](raspi/docker/dockertutorial.md) for more details on how to setup your Home Assistant):

```json
{
  "url": "http://localhost:8123",
  "token": "YOUR_LONG_LIVED_ACCESS_TOKEN"
}
```

The engine adds `http://` when the scheme is omitted. Leaving the token field blank in the dashboard or app preserves the saved token.

Sensee allows clients that can reach the engine to view the camera and change settings without a Sensee client pairing key. Home Assistant TV pairing still uses its device-specific flow. Web and Flutter clients read the current settings revision before saving so a stale edit cannot overwrite a newer save.

Settings are written atomically and the previous valid save is kept in a `.bak` file. The engine falls back to that backup if the main JSON file is damaged. `SENSEE_DATA_DIR` can override the settings directory.

### Optional: Home Assistant Container

```powershell
cd docker
docker compose up -d
```

## Repository Layout

```text
sensee/
├── mobile/surface_controller/   # Flutter configuration app (optional)
├── raspi/                       # Python engine + server + web dashboard
└── docker/                      # Home Assistant container setup
```

## Roadmap

- Expand plug-and-play onboarding flow
- Improve gesture robustness and personalization
- Broaden action coverage across smart and local devices
- Continue evolving IR-first and smart-home-first control paths

## Tech Stack

- Web Dashboard: Vanilla JS, CSS, HTML
- Mobile App (optional): Flutter (Dart)
- Engine & API: Python, FastAPI
- Vision: MediaPipe, OpenCV
- Smart Home Integration: Home Assistant

# Community Testing

This section is to list the hardware people have successfully run it on. If you run it on your Raspberry Pi or another SBC, please share the exact hardware so I can update this section.

# Contribute

### Getting Started

1. Fork the repo and clone it locally:
   ```powershell
   git clone https://github.com/YOUR_USERNAME/sensee.git
   cd sensee
   ```
2. Follow the **Technical Setup** section above to get the engine running
3. Create a branch for your changes:
   ```powershell
   git checkout -b feature/your-feature-name
   # or: fix/issue-description, docs/update-readme, etc.
   ```

### Before Submitting

Run the tests to make sure nothing is broken:

**Engine (Python):**

```powershell
cd raspi
pip install -r requirements-test.txt
python -m unittest discover -s tests -p "test_*.py"
```

**App (Flutter, optional):**

```powershell
cd mobile/surface_controller
flutter analyze
flutter test
```

### Submitting a Pull Request

1. One feature or fix per PR (keep changes focused and reviewable)
2. Write a clear PR title and description explaining **what** changed and **why**
3. For larger changes, open an issue first to discuss the approach
4. Make sure your code passes all tests and lint checks

**AI-assisted contributions:** Upload `guidelines.md` to your AI assistant before generating changes.

## Dashboard navigation and card order

On a phone, tap **☰** to open the navigation drawer. Select Dashboard, Camera or
Settings, tap outside the drawer, or press Escape to close it. Keyboard focus
stays within the open drawer and returns to the menu button on dismissal. Mobile
navigation does not change the saved desktop sidebar preference.

To change configuration positions, drag a card on desktop or drag its **⠿**
handle on a touchscreen. Dropping on another card swaps their positions; dragging
near the top or bottom scrolls a longer list. The card body remains available for
normal page scrolling. **Move up / Move down** buttons provide touch and keyboard
alternatives; they swap with the previous/next card in the list. The order saves
through the usual revision-checked configuration sync. A failed save keeps the
local order pending, and clean clients adopt saved order changes when polling.

Dashboard tests include DOM interactions and synthetic touch/pen pointer events.
They do not replace checks on physical Android/iOS browsers. For local checks:

```bash
cd raspi/web
npm ci
npm test
```

The dashboard itself remains buildless; Node dependencies are only for tests.

## Engine tools (browser and Flutter)

Open **Settings → Engine tools** on either client. The controls are shared with
the LAN engine; settings persist on that engine, while **test mode is
session-only** and starts disabled after a restart.

- **Performance:** capture width/height/FPS, recognition width, preview width/FPS,
  and JPEG quality. Widths preserve the camera's aspect ratio. Start with
  640×480 at 30 FPS, 640 recognition/preview width, 15 preview FPS, quality 80;
  lower recognition width or preview FPS on a slower Pi. Camera drivers may
  negotiate different capture dimensions or FPS. The worker continues draining
  the decoder and limits published frames to the requested FPS, preventing a
  slower requested rate from accumulating old RTSP frames. Recognition and preview resize
  independently. Preview drawing/encoding runs only when a window or subscriber
  needs it, at the configured rate.
- **Calibration:** optional and off by default, preserving existing contact
  thresholds. Keep one hand visible, touch thumb to index, press **1. Sample
  touching**, and collect 30 fresh observations. Separate those fingers and press
  **2. Sample separated** for another 30. Refresh diagnostics to see progress,
  apply the samples, then save settings. Poor separation requires a new sample.
  The contact and depth ratios use palm size and image aspect ratio; the saved
  threshold applies to index, middle, ring and pinky contacts. You can edit the
  ratios or disable calibration. Any camera, configuration or test-mode epoch
  change clears all transient samples and results, including between sampling
  steps and after completion. Restart from **1. Sample touching**. This is one
  index/thumb calibration applied to all contacts, not per-finger calibration.
- **Gestures:** mapping and wake selectors include thumb/ring, thumb/pinky,
  Victory, Thumb Up, Thumb Down and Pointing Up. Fist and Closed_Fist are aliases;
  Open Hand and Open_Palm are aliases. Touch priority is pinky, ring, middle,
  index. An uncertain near-contact frame blocks output without rearming an
  already held one-shot touch; a definite release or lost tracking rearms it.
- **Home Assistant:** device actions follow the discovered entity's capabilities.
  Switches get power controls; dimmable lights also get brightness presets;
  variable-speed fans get percentage presets; temperature-capable climate
  entities get temperature presets within their advertised range. Scene and
  Script device types use **Activate**. JSON mappings may use `Brightness 50`,
  `Fan speed 25`, or `Temperature 22`; temperature uses the unit configured in HA.
  Domain and numeric bounds are validated at save and dispatch. Actual device
  capability and temperature-unit behavior still need a live HA check.
  Brightness, fan speed, temperature and scene/script activation require two
  consecutive observations and fire once per held gesture, for both contacts and
  native poses. A definite release/different pose or tracking loss rearms them;
  a 1.5-second cooldown also limits successive accepted commands.
- **Test mode:** intended device/PC/cursor/voice actions appear in diagnostics,
  while device calls, browser launches, clipboard, mouse and keyboard output are
  blocked. Voice transcript text is never included in the action history or
  normal logs. Switching mode cancels pending work in both directions; old work
  cannot run when test mode is disabled again.
- **Profiles:** save current server mappings under a name, load or delete a saved
  profile, or export/import `{ "name": "Evening", "configurations": [...] }`
  as JSON. Browser export uses a copyable text area; Flutter also offers **Copy
  JSON**. Profiles include mappings only, without HA tokens, camera URLs, voice
  settings, or test mode. There are at most 32 profiles. Loading replaces server
  mappings; unsaved client edits are retained for review.
- **Conflicts:** saves serialize and use the ETag returned by the last accepted
  read/write. A `412` preserves edits and does not automatically overwrite a
  newer server revision. Delayed settings loads cannot overwrite an edited
  Flutter camera/wake draft or replace a newer browser form. Saves use snapshots;
  failed saves and edits made while a save is pending stay in the form. In Engine tools, **Review latest server mappings** shows
  the server and local versions. After reviewing, **Retry local mappings** sends
  your local version against that reviewed revision; another concurrent change
  still conflicts. Copy/export important edits before closing a client.
- **Diagnostics:** capture/recognition latency, current observation age,
  rejection counters, and the latest 64 gesture/action decisions. History is
  bounded and kept in memory. Camera logs omit URL credentials, paths and query
  strings.

The capture worker owns the camera and replaces a single pending frame. The
camera URL and capture properties are opened from one configuration snapshot;
changes during opening discard that handle before reading it. Reads crossing an
epoch or capture-configuration change are discarded, never retagged with the new
epoch. Failed reads invalidate camera agreement before reconnecting. Late frames/results,
changed or uncertain gestures, disconnected cameras, settings changes and
mode changes cancel queued commands. Each command retains its original camera
observation time through every queue and expires after 100 ms; moving it into
another queue never refreshes its age. A newer callback applies mismatches
before main-loop processing; matching observations retain uninterrupted agreement. Final dispatch checks the
current uninterrupted hand/gesture agreement, including cursor interpolation
and delayed TV wake fallbacks. Home Assistant connection preparation and network
I/O run without holding the observation/settings lock. The final freshness and
test-mode check runs after connection preparation, immediately before HTTP
handoff. Handoff is the commit boundary: once handed to `requests`, a call may
send bytes and cannot reliably be recalled, even if test mode/configuration
changes before its response arrives. Queued commands and subsequent TV wake
fallbacks still undergo the original freshness checks; timestamps are never
refreshed. A slow device response therefore cannot stall camera observations,
settings saves or test-mode changes.

See the [audit-fix checklist](showcase/engine-audit-checklist.md) for regression
coverage and remaining hardware validation.

Settings and mapping writes require **If-Match**. Custom API clients must first
GET the relevant resource, keep its `ETag`, and POST with `If-Match: <etag>`.
Missing preconditions return `428`; stale preconditions return `412`. Profile
loads also require `If-Match-Configuration` from GET `/configuration`.
`GET /engine-settings`, `POST /engine-settings`, `GET /engine-tools`,
`POST /test-mode`, `POST /calibration/contact`, `POST /calibration/open`,
`GET /profiles`, and `POST /profiles` require pairing like the other control APIs.
Profile POST uses `name`, `operation` (`save`, `load`, `delete`, `import`), and
`configurations` for import. Settings and profiles use the existing atomic JSON
persistence/backup mechanism in `SENSEE_DATA_DIR`.

## Regression and native vision checks

Use Python 3.11 or 3.12. Desktop automation imports are lazy, so camera, desktop,
Whisper and microphone hardware are not needed for the unit suite.

```bash
python -m venv .venv
.venv/bin/python -m pip install -r raspi/requirements-test.txt -r raspi/requirements-vision.txt
cd raspi
SENSEE_REQUIRE_MEDIAPIPE=1 ../.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

The pinned vision requirements keep MediaPipe 0.10.21, NumPy 1.26.4, OpenCV
4.10.0.84, protobuf 4.25.9 and JAX/JAXlib 0.4.30 compatible. The integration test
loads the repository's actual gesture recognizer model and runs both native image
inference and the asynchronous live-stream callback on a synthetic blank image.
`SENSEE_REQUIRE_MEDIAPIPE=1` makes a missing dependency fail, not skip. CI runs a
separate Linux native-vision job, plus the Python unit, dashboard and Flutter jobs.

```bash
cd mobile/surface_controller
flutter pub get
flutter analyze --no-fatal-infos
flutter test
# from the repository root:
node --test raspi/web/tests/*.test.mjs
```

Hardware acceptance still requires a USB/network camera (including unplug/replug
and a stalled RTSP stream), real hands at multiple distances/aspect ratios, a
Raspberry Pi performance run, an Android/iOS discovery/background/resume run,
a desktop cursor/clipboard test and microphone dictation, and real Home Assistant
lights/fans/climate/scenes/scripts. Start those checks in session test mode.
