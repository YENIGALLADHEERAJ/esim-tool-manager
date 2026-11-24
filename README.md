# eSim Automated Tool Manager

Installs, checks, updates and configures the external tools **eSim** depends on: Ngspice, KiCad, GHDL, Verilator, Icarus Verilog, build tools, and eSim's Python packages. It has a command-line interface and a desktop GUI, runs on **Linux, Windows and macOS**, and uses only the Python standard library, so it works before anything else is installed.

Its requirements are not guesses: they come from eSim's own installer scripts in [FOSSEE/eSim](https://github.com/FOSSEE/eSim), with a profile for each release (2.5 and 2.6).

> Screening task 5, eSim Semester Long Internship (Autumn 2026, FOSSEE).
> Architecture and design decisions: [DESIGN.md](DESIGN.md).

![eSim Tool Manager on Ubuntu 26.04: all 19 tools installed and green](docs/gui.png)

*The GUI on a real Ubuntu 26.04 machine after `esim-tm install --missing --optional`: every tool for the eSim 2.6 profile is found and in the supported version range. Red rows mean "not installed yet" and appear on a fresh machine; this image is produced by the [`screenshot.yml`](.github/workflows/screenshot.yml) workflow, which fails unless every row is green.*

## Features

| Area | What it does |
|---|---|
| **eSim release profiles** | `esim-2.5` and `esim-2.6` hold each release's requirements, taken from the official installer scripts. Switch with one setting. |
| **Installation** | Installs through apt, winget, Chocolatey, Homebrew or pip. Dependencies are installed first, the package index is refreshed once, and every install is verified by detecting the tool again afterwards. |
| **Version control** | Each tool has a version range (`>=35`, `>=8,<10`, `==8.*`). If the package manager's newest version is outside it (winget's KiCad 10 for eSim 2.6), the profile's recommended version is installed instead. Exact versions can be pinned; on apt, `8.0.8` is resolved to Debian's full `8.0.8+dfsg-1`. |
| **Checks eSim itself** | `esim-tm esim` reads `~/.esim/config.ini`, the workspace and `~/.nghdl/config.ini` the way eSim does and checks every path (eSim_HOME, KiCad library, NGHDL, Icarus for co-simulation). The default profile `auto` picks 2.5 or 2.6 from the installed eSim's `VERSION`, and Python packages are checked inside eSim's own virtualenv (`~/.esim/env`). |
| **eSim-specific checks** | Flags a GHDL built with the mcode backend as incompatible (it cannot link the NGHDL server), warns when the OS release is unsupported (eSim 2.6 on Ubuntu 22.04), and finds NGHDL's own ngspice build in `~/nghdl-simulator`. |
| **Updates** | `outdated` / `update` upgrade tools, but never past the range the eSim release supports and never a pinned tool. |
| **Dependency checker** | `doctor` prints the dependency tree, what is missing or incompatible, who needs it, and the fix. |
| **Configuration** | Preferred package manager per OS, custom tool locations, the Python interpreter eSim uses, version pins. |
| **PATH / environment** | `env` writes shell scripts that put every tool on `PATH` and set `ESIM_<TOOL>` variables; `--persist` makes it permanent (user scope only). |
| **Interfaces** | CLI with tables, colours, `--json` and `--dry-run` on every command; Tkinter GUI with live install output. |
| **Logging & reports** | Every action is logged; `report` produces a Markdown environment report to attach to bug reports. |
| **Tested for real** | 105 unit tests (89% line coverage, mypy-clean), plus GitHub Actions that run real installs on Ubuntu (apt + pip), Windows (Chocolatey) and macOS (Homebrew, run on demand), and one job that **installs real eSim 2.6 with FOSSEE's own installer** and requires every check to pass against it. |

## Requirements

* Python **3.8+**, with no other packages needed. The GUI needs Tkinter, which ships with Python on Windows and macOS; on Ubuntu run `sudo apt install python3-tk`.
* For installs, at least one supported package manager:
  * Linux: `apt` (Debian/Ubuntu)
  * Windows: `winget` (built into Windows 10/11) and/or Chocolatey. Chocolatey needs an Administrator terminal.
  * macOS: Homebrew
  * Python packages: `pip`

## Setup

```bash
git clone https://github.com/YENIGALLADHEERAJ/esim-tool-manager.git
cd esim-tool-manager
```

**Option A: run it directly, nothing to install (works everywhere)**

```bash
python3 -m esim_tool_manager doctor        # Windows: py -3 -m esim_tool_manager doctor
```

**Option B: install the `esim-tm` and `esim-tm-gui` commands**

| System | Command |
|---|---|
| Ubuntu 23.04+ / Debian 12+ | `sudo apt install pipx && pipx install . && pipx ensurepath` (then open a new terminal) |
| Windows, macOS, or inside a virtualenv | `pip install .` |

On Ubuntu 23.04 and later the system Python is *externally managed* (PEP 668), and a plain `pip install` is refused, so use `pipx` or Option A. The tool itself handles this too: on such a Python it installs eSim's Python packages through apt (`python3-numpy`, `python3-pyqt6`, …), the same packages eSim's installer uses, and suggests a virtualenv for the few that have no apt package.

## Quick start

```bash
esim-tm esim                      # is eSim itself installed and healthy?
esim-tm doctor                    # what does eSim need, what is missing, how to fix it
esim-tm install --missing         # install every missing required tool (asks first)
esim-tm env --persist             # put the tools on PATH permanently
esim-tm gui                       # or do all of this from the GUI
```

## GUI

`esim-tm gui` (or `esim-tm-gui` after `pip install .`) opens the window shown above:

* **Table:** every tool with installed version, required range, colour-coded status and location. Double-click a row for details (packages, dependencies, download link).
* **Install selected / Install missing / Update all:** shows the plan with the exact commands, asks for confirmation, then streams the package manager's output live into the log pane. The window stays responsive because the work runs on a background thread.
* **Check updates:** fills the *Latest* column (↑ marks an available update).
* **Doctor**, **Set up PATH**, **Save report…**, **Open logs**.
* **eSim release** drop-down switches profiles; **Dry run** previews commands without changing anything.

On Linux, apt installs started from the GUI ask for your password through the desktop's `pkexec` prompt.

## Command-line usage

### Choose your eSim release

```text
$ esim-tm profiles
PROFILE     DESCRIPTION
----------  ----------------------------------------------------------------------------------
* esim-2.5  eSim 2.5 release (PyQt5, KiCad 6-8, NGHDL-built ngspice 35)
  esim-2.6  eSim 2.6 / master (PyQt6, KiCad 8-9, ngspice 45.2, GHDL llvm backend, Verilator 5)

$ esim-tm config set profile esim-2.6     # permanent
$ esim-tm doctor --profile esim-2.6       # just this command
```

| | `esim-2.5` | `esim-2.6` |
|---|---|---|
| Source | [`installers` branch, `install-eSim-25.04.sh`](https://github.com/FOSSEE/eSim/tree/installers/Ubuntu/install-eSim-scripts) | [`master`: `Ubuntu/install-eSim.sh`, `nghdl/install-nghdl.sh`, `requirements.txt`, `windows/deps-manifest.json`](https://github.com/FOSSEE/eSim) |
| GUI toolkit | PyQt5 | PyQt6 + PyQt6-QScintilla |
| KiCad | `>=6.0,<9`, installs 8.0.8 | `>=8.0,<10`, installs 9.0.3 |
| Ngspice | `>=35` | `>=45` (45.2) |
| Verilator | `>=4` | `>=5` |
| Linux extras | xterm (required) | — |
| Unsupported OS | — | Ubuntu 22.04 (`doctor` warns) |

Both profiles install GHDL only as `ghdl-llvm`, never the `ghdl` meta-package, and flag an installed mcode build. eSim's installer explains that mcode cannot link the NGHDL socket server.

### Check the eSim installation itself

```text
$ esim-tm esim
eSim 2.6 installed at /home/user/eSim
Active profile: esim-2.6 (auto: matches installed eSim 2.6)

  - OK [eSim] eSim_HOME: /home/user/eSim
  - OK [eSim] KicadLib: /home/user/eSim/library/kicadLibrary
  - OK [eSim] virtualenv: /home/user/.esim/env/bin/python3 (eSim's Python packages are checked here)
  - INFO [workspace] workspace.txt: no workspace chosen yet; eSim asks on first start
  - OK [NGHDL] IVERILOG: /home/user/nghdl-simulator/iverilog/bin/iverilog
  - OK [NGHDL] VVP: /home/user/nghdl-simulator/iverilog/bin/vvp
  ...
Result: eSim installation looks healthy
```

This is real output from the CI job that installs eSim 2.6 from FOSSEE/eSim master. It catches a moved eSim folder, a missing KiCad library, an unwritable workspace, and broken co-simulation paths, each with the fix. `doctor` includes the problems in its summary.

### See what is installed

```text
$ esim-tm list
Profile: esim-2.5

TOOL        CATEGORY  REQUIRED  VERSION  NEEDS   STATUS   LOCATION
----------  --------  --------  -------  ------  -------  ------------------
ngspice     core      yes       42       >=35    ok       /usr/bin/ngspice
kicad       core      yes       -        >=6.0,<9 missing -
ghdl        hdl       no        4.1.0    >=1.0   ok       /usr/bin/ghdl
...
```

The exit code is 1 if a required tool is missing, so it can be used in scripts.

### Diagnose problems

```text
$ esim-tm doctor
eSim profile    : esim-2.5 - eSim 2.5 release (PyQt5, KiCad 6-8, NGHDL-built ngspice 35)
System          : ubuntu 25.04 (x86_64)
Python          : 3.13.3
Package managers: apt, pip  (preferred: apt)

Dependency tree:
  ngspice 42  [ok]
  kicad  [missing]
  matplotlib 3.8.4  [ok]
      numpy 1.26.4  [ok]

Problems:
  - MISSING kicad [REQUIRED]
      fix: esim-tm install kicad
```

`esim-tm doctor verilator` checks one tool and its dependencies (`make`, `g++`).

### Install

```bash
esim-tm install kicad                 # one tool (shows the plan, asks first)
esim-tm install verilator             # also installs make and g++ first
esim-tm install --missing             # every missing required tool
esim-tm install --missing --optional  # ...and optional ones (GHDL, Verilator, ...)
esim-tm install kicad --version 8.0.9 # exact version
esim-tm install ngspice --dry-run     # show the commands, change nothing
esim-tm install PyQt5 --yes           # no confirmation prompt
```

### Updates

```bash
esim-tm outdated          # installed vs latest for every tool
esim-tm update            # upgrade everything that has an update (within range)
esim-tm update kicad -y   # just KiCad, no prompt
```

### Configuration

```bash
esim-tm config show
esim-tm config pin kicad 8.0.9                          # keep KiCad at 8.0.9
esim-tm config unpin kicad
esim-tm config path ngspice "D:/Spice64/bin"            # tool lives outside PATH
esim-tm config set preferred_managers.windows '["choco","winget"]'
esim-tm config set python /opt/esim/venv/bin/python    # interpreter eSim uses
```

Settings are stored in `~/.esim-tool-manager/config.json`. Set `ESIM_TM_HOME` to use a different directory.

### PATH and environment variables

```bash
esim-tm env               # writes esim-env.sh and esim-env.ps1
. ~/.esim-tool-manager/esim-env.sh          # Linux/macOS: load now
. "$HOME\.esim-tool-manager\esim-env.ps1"   # PowerShell: load now
esim-tm env --persist     # permanent: ~/.bashrc line, or user PATH on Windows
```

### Logs, reports and the registry

```bash
esim-tm log -n 50                 # recent actions (install, update, config...)
esim-tm report -o my-setup.md     # Markdown environment report for bug reports
esim-tm tools                     # all known tools, dependencies and package names
```

Data is merged in layers: built-in `data/tools.json` → the active profile (`data/profiles/<name>.json`) → your own `~/.esim-tool-manager/tools.json`. To make a new profile (for example one a college lab pins for every machine), copy one into `~/.esim-tool-manager/profiles/`.

Add or override tools without editing code by creating `~/.esim-tool-manager/tools.json`:

```json
{ "tools": [
    { "name": "kicad", "version_spec": ">=8,<9" },
    { "name": "yosys", "executables": ["yosys"], "version_args": ["-V"],
      "version_regex": "Yosys\\s+(\\d+(?:\\.\\d+)*)", "required": false,
      "packages": { "apt": "yosys", "brew": "yosys" } }
] }
```

## Testing

> **CI status.** The workflows ran on every push until GitHub's free minutes for private repositories ran out (the jobs then fail to start with "recent account payments have failed or your spending limit needs to be increased", before any code runs). CI therefore runs on demand now (`gh workflow run ci.yml`). The last full run, on the code submitted here, is [run 45251623734](https://github.com/YENIGALLADHEERAJ/esim-tool-manager/actions/runs/45251623734): all 8 Ubuntu and Windows jobs passed, including the real eSim 2.6 install; only the macOS jobs did not start (see `macos.yml`).


```bash
python -m unittest discover -s tests -t tests -v      # Windows: py -3 -m unittest ...
```

* **105 unit tests**, 89% line coverage, run on any OS in about a minute. A fake command runner and filesystem stand in for real package managers, so they need no network and install nothing. A GUI smoke test opens the real window when a display is available.
* **GitHub Actions** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) on every push:
  * `ruff` lint and `mypy` static type checking; the unit tests on Ubuntu and Windows (Python 3.12, plus 3.8 as the oldest supported version), with a coverage gate of 85% on Windows, where the GUI tests also run;
  * **Ubuntu's own Python** (PEP 668, externally managed): Python packages must be installed through apt, and the README's `pipx install .` must work;
  * **real installs**: Ubuntu installs ngspice, verilator (+ make, g++), iverilog, ghdl-llvm, xterm and the Python packages with apt and pip; Windows installs ngspice with Chocolatey; macOS installs ngspice and verilator with Homebrew. The macOS jobs live in [`macos.yml`](.github/workflows/macos.yml) and run on demand: GitHub bills macOS at 10x on private repositories, and the free allowance ran out. They passed on every commit up to `005bea2` (unit tests: `7337626`). Each job then checks that `esim-tm list --json` reports every tool as `ok` with a path on disk, and publishes the environment report in the job summary.
  * **every tool at once** ([`screenshot.yml`](.github/workflows/screenshot.yml), run by hand): installs all 19 tools of the eSim 2.6 profile on Ubuntu with the tool manager itself, requires every row to be `ok`, then screenshots the GUI on a virtual display. It found that PyPI's `hdlparse` no longer builds, so the tool now installs eSim's pinned `pyhdlparser` fork from GitHub, as eSim's installer does;
  * **real eSim**: installs eSim 2.6 from FOSSEE/eSim master with eSim's own `install-eSim.sh`, then requires `esim-tm esim` to pass, the `auto` profile to match eSim's `VERSION`, and `doctor` to find every required tool. This job found a real bug: eSim keeps its pip packages in `~/.esim/env`, so they must be checked there, not in the system Python.

### Trying it safely on your own machine

Point the manager at a virtual environment so Python packages don't touch your main Python:

```bash
python -m venv /tmp/esim-venv
esim-tm config set python /tmp/esim-venv/bin/python   # Windows: ...\Scripts\python.exe
esim-tm install watchdog --yes
esim-tm list watchdog
```

Use `--dry-run` (or the GUI's *Dry run* box) to see exactly which `apt`/`winget`/`choco`/`brew` command would run.

## Project layout

```
esim_tool_manager/
  cli.py               command-line interface
  gui.py               Tkinter GUI (same ToolManager as the CLI)
  manager.py           orchestration: plan, execute, verify, updates, dependency report
  registry.py          tool definitions, profiles, dependency graph (topological sort)
  detector.py          locate binaries, read versions, reject unusable builds
  version.py           version parsing and range matching
  package_managers.py  apt / brew / choco / winget / pip adapters
  esimcheck.py         checks of the eSim installation itself
  config.py            settings
  envsetup.py          PATH and environment variables
  report.py            Markdown environment report
  actionlog.py         action history and log file
  platform_info.py     OS / distro / admin detection
  runner.py            subprocess wrapper (dry-run, timeouts, live output)
  data/tools.json      base tool registry
  data/profiles/       per-release requirements (esim-2.5, esim-2.6)
tests/                 unit tests
.github/workflows/     CI: lint, unit tests, real installs on 3 OSes
DESIGN.md              design document
```

## Notes and limitations

* The profiles reflect the FOSSEE/eSim `master` and `installers` branches as of November 2026. When eSim changes its installer, update the matching file in `data/profiles/`.
* On Ubuntu, eSim's NGHDL step builds its own ngspice (in `~/nghdl-simulator`). The manager finds that build, but installing ngspice through apt gives a separate system copy.
* Python packages are checked in, in order: the interpreter set by `config set python`, eSim's virtualenv (`~/.esim/env`) when it exists, the system Python when the tool was installed with pipx (pipx's own virtualenv is empty and never where eSim's packages live), otherwise the Python running the tool. eSim's virtualenv also sees apt's `python3-pyqt6`, so PyQt installed by eSim's installer is detected. They are installed with pip, or with apt when that Python is externally managed (PEP 668) or has no pip.
* Verilator, GHDL (LLVM) and Icarus Verilog have no winget/Chocolatey packages. On Windows the manager reports them as manual installs and points to MSYS2, which is what eSim's own Windows build uses.
* Homebrew can only install its current version of a tool, so pins are reported, not enforced, on macOS.
* winget changes to `PATH` only appear in new terminals. The manager also searches the usual install folders, so it still finds freshly installed tools.

## License

GPL-3.0-or-later, the same license as eSim.
