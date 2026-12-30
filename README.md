# DWARF 3 Smart Scheduler

A mobile-friendly, text-first deep-sky astrophotography planner that pushes native on-device schedules directly to your **DWARF 3** smart telescope over local Wi-Fi — so they appear right inside the official **DWARFLAB app** and run unattended overnight.

## Features

- **Paste Table OR Natural-Language Input**
  - Paste a schedule table (TSV, CSV, or Markdown) with `Time | Target | Filter | Shutter | Gain | Frames` — handles AM/PM inheritance (`7:35–8:55 pm`), overnight midnight crossings (`11:15 pm–12:45 am`, `1:10–3:25 am`), and repeat references (`Christmas Tree again`).
  - Or simply type what you want to shoot: *"I need to shoot Rosetta today"* or *"Shoot Orion Nebula and Pleiades tonight"*.
- **EQ Mode vs. Normal (Alt-Az) Mode**
  - Choose **Normal (Alt-Az)** (`15s` subs to avoid field rotation) or **EQ Mode** (`30–60s` subs for deeper signal and cleaner mosaics) — settings, gain, and frame counts adapt automatically.
- **Location, Live Clear-Sky Weather & Smart Recommendations**
  - Uses your current location (browser GPS or city search) + free **Open-Meteo** hourly cloud cover forecast + astronomical twilight & Moon phase/separation.
  - Warns you when a requested target isn't good tonight (too low, cloudy, or washed out by the Moon) and recommends the best alternatives visible tonight.
  - **Auto-Plan Tonight:** pick your start and end times and generate a complete, 5-minute-gapped multi-target plan.
- **Confirm & Edit Before Syncing**
  - Visual night timeline, 880+ DSO catalog search, editable filter/shutter/gain/frames/mosaic table, and an explicit confirmation summary before pushing to hardware.
- **Direct Native DWARF 3 Sync + Device Manager + Offline Queue**
  - Speaks the hardware-verified DWARF 3 WebSocket Protobuf protocol (`ws://<ip>:9900`, `MODULE_SHOOTING_SCHEDULE`) + HTTP `/deviceInfo` (`:8082`).
  - View and delete schedules already stored on your DWARF 3.
  - **Offline / >12h Queue:** DWARF 3 firmware only accepts schedules starting within 12 hours (`-16308`). Anything further out — or created while your DWARF 3 is powered off — is saved to your Pending Sync Queue and synced in 1 tap (or automatically once within 12 hours).
  - **Built-in Simulator Mode** to test the entire workflow before taking your telescope outside.
  - **Red Night-Vision Mode** + installable PWA (`Add to Home Screen` on iPhone/Android).

## Quick Start

Run on any laptop, desktop, or Raspberry Pi on the **same Wi-Fi network as your DWARF 3** (and open the printed LAN URL from your phone!):

### macOS / Linux
```bash
git clone https://github.com/antonykollamkulam/dwarf3-scheduler.git
cd dwarf3-scheduler
chmod +x run.sh
./run.sh
```

### Windows
Double-click `run.bat` (or run `run.bat` from Command Prompt).

### Docker
```bash
docker build -t dwarf3-scheduler .
docker run -p 8080:8080 -v $(pwd)/state:/app/state dwarf3-scheduler
```

Open `http://localhost:8080` on your computer, or `http://<your-computer-ip>:8080` from your phone on the same Wi-Fi.

## Connecting to Your DWARF 3

1. **STA Mode (Home Wi-Fi — Recommended):** Find your DWARF 3's IP in the official DWARFLAB app under **Me → My Devices → IP Address**, then enter it in **Device & Setup**.
2. **AP Mode (Direct Hotspot):** Connect your computer to the DWARF 3 Wi-Fi hotspot and use the default IP `192.168.88.1`.
3. Click **Test Connection** — once green, any schedule you push will appear immediately in the official DWARFLAB app's **Schedule Shooting** list.

## Notes on DWARF 3 Native Schedule Firmware Limits

- Native on-device schedules run on the **Tele camera in Deep-Sky mode** (DWARF 3 handles calibration and plate-solving automatically before each target).
- Start and end times are snapped to whole `:00` minutes (required by firmware).
- Consecutive targets require at least a **5-minute gap** for slewing and calibration.

## Acknowledgments

DSO catalog (`data/dso_catalog.json`, MIT) and V3 native schedule wire specifications verified via the open-source DWARF community (`stevejcl/dwarf_python_api` & `stevejcl/astro_dwarf_session`).
