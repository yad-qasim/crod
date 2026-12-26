<div align="center">

<img src="assets/crod_logo.png" alt="Crod logo" width="128" />

# Crod

### Kurdish-inspired Clash of Clans automation for Windows

**Precision farming. Verified wall spending. A modern interface with the spirit of Kurdistan.**

[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-149D55?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/yad-qasim/crod)
[![Python](https://img.shields.io/badge/python-3.13-F4C431?style=for-the-badge&logo=python&logoColor=07110E)](https://github.com/yad-qasim/crod)
[![UI](https://img.shields.io/badge/UI-PySide6-E31E24?style=for-the-badge&logo=qt&logoColor=white)](https://github.com/yad-qasim/crod)
[![Made by yadqasim](https://img.shields.io/badge/made%20by-yadqasim-F5F1E6?style=for-the-badge)](https://yadqasim.dev/)

<img src="docs/crod-screenshot.png" alt="Crod application interface" width="920" />

</div>

---

> **Ji bo Kurdistanê.** Crod carries Kurdish design remarks throughout its interface: deep mountain greens, ivory, red, and the gold of the 21-ray sun.

## What Crod does

Crod is a Windows desktop automation engine for Clash of Clans on Google Play Games. It uses computer vision, OCR, controlled mouse input, and multi-frame verification to farm loot, manage upgrades, rotate accounts, and keep long sessions recoverable.

| Area | What is included |
| --- | --- |
| Farming | Valkyries, Sneaky Goblins, Super Minions, Edrags, Builder Base Baby Dragon |
| Wall upgrades | Trigger thresholds, exact cost matching, verified wallet checks, gold/elixir payment selection |
| Auto upgrades | Dry run, Maxer, Rusher, builder reservation, cheapest/priciest ordering |
| Long-running automation | Run-until-maxed schedule, randomized daily blocks, idle/recovery handling |
| Multi-account | Ordered player rotation with per-account Run/Skip controls |
| Visibility | Live village state, loot/hour, session totals, logs, statistics, wall progress |
| Reliability | Multi-frame HUD agreement, popup recovery, OCR normalization, timeout protection |

## Production wall-money semantics

The wall system deliberately separates **when to start** from **what to buy**:

1. **Wall upgrade threshold is only a trigger.** When verified gold **or** elixir crosses the configured threshold, Crod starts a wall-upgrade pass.
2. **The threshold does not need to equal the wall cost.** A 3M trigger can look for a 4M wall; a 6M trigger will not start early merely because a 4M wall is affordable.
3. **Wall cost selects the row.** After the pass starts, Crod searches for the wall row matching the configured cost, such as 4.0M.
4. **Wallet values must be verified.** Missing or unstable OCR is never treated as unlimited money. Zero is a valid balance; unknown is not.
5. **Spending uses exact integer units.** User-facing million values are converted with rounding, avoiding floating-point truncation such as `4.3M` becoming `4,299,999`.
6. **Spending stops when neither verified resource can pay.** The loop then returns to farming instead of clicking blindly.
7. **Payment currency is deliberate.** Elixir is preferred by default because gold pays the attack-search fee; with cheapest-first ordering, the fuller resource pays when both can afford the wall.

Regression coverage for these rules lives in `tests/test_wall_money.py`.

## Interface

The Crod UI is a custom PySide6 design system built around:

- deep mountain-night green surfaces;
- warm ivory typography;
- Kurdistan red used carefully for destructive actions;
- Kurdistan green for progress and confirmation;
- 21-ray-sun gold for selected states and key labels;
- a custom Crod sun medallion;
- Kurdish text remarks including **Ji bo Kurdistanê** and **Her bijî Kurdistan**;
- a sidebar credit linking to [yadqasim.dev](https://yadqasim.dev/).

## Quick start

### Requirements

- Windows 10 or Windows 11
- Python 3.13 or compatible Python 3.x
- Clash of Clans running through Google Play Games on PC
- Tesseract OCR 5 for source builds

### Install

```bash
git clone https://github.com/yad-qasim/crod.git
cd crod
pip install -r requirements.txt
```

### Run

```bash
python main.py
```

Open **Settings**, confirm the game window, configure your wall trigger and wall cost, then press **Start** in **Run operations**.

## Important settings

| Setting | Meaning |
| --- | --- |
| Wall upgrade threshold | Trigger only. Cross it with gold or elixir to begin a wall pass. `0` means wait for full storage indicators. |
| Wall upgrade cost | Exact wall row price to buy after the trigger starts a pass. `0` means use the first verified wall row. |
| Min loot to attack | Skip bases below this combined gold + elixir amount. |
| Reserve builders | Builders the auto-upgrader must leave free. |
| Upgrade order | Priciest-first or cheapest-first building upgrades. |
| Earthquake placement | Curve or random deployment pattern. |

## Testing

Run the complete regression suite:

```bash
python -m unittest discover -s tests -v
```

The suite covers wall threshold behavior, payment-currency selection, money conversion, OCR cost normalization, HUD ordering, verified-wallet spending rules, loot gates, scheduler invariants, atomic persistence, window-capture cleanup, template completeness, event rewards, upgrade-row reading, red-price vetoes, and crafting confirmation safety.

## Build the Windows executable

Tesseract binaries are intentionally not committed. Install Tesseract 5 (for example, `winget install UB-Mannheim.TesseractOCR`), stage its minimal runtime, then build:

```bash
pip install -r requirements.txt -r requirements-build.txt
python tools/stage_tesseract.py
pyinstaller --noconfirm --clean Crod.spec
```

The output is `dist/Crod.exe`.

## Project layout

```text
crod/
├── app/
│   ├── core/              # farming, scheduling, wall logic, upgrade decisions
│   ├── services/          # window capture, vision/OCR, input, display control
│   ├── ui/qt/             # modern PySide6 interface
│   └── utils/             # settings, logging, reports, storage paths
├── assets/                # Crod logo and icon
├── docs/                  # interface screenshot and technical notes
├── templates/             # aspect-ratio template sets
├── templates_v2/          # current game UI templates
├── tests/                 # regression and money-math tests
├── main.py                # application entry point
├── farm_scheduler.py      # optional randomized daily scheduler
└── Crod.spec              # PyInstaller build definition
```

## Author

**Made by yadqasim**

Website: [https://yadqasim.dev/](https://yadqasim.dev/)

Repository: [https://github.com/yad-qasim/crod](https://github.com/yad-qasim/crod)

## Disclaimer

Crod is an educational computer-vision and UI-automation project. Automation may violate Supercell's Terms of Service and can lead to account penalties. Use it at your own risk.

---

<div align="center">
<strong>Her bijî Kurdistan</strong>
</div>
