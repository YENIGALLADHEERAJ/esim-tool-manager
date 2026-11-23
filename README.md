# eSim Automated Tool Manager

A command-line tool that installs, checks, updates and configures the external tools **eSim** depends on: Ngspice, KiCad, GHDL, Verilator, Icarus Verilog, build tools, and eSim's Python packages. Requirements come from eSim's own installer scripts, with a profile for each release (2.5 and 2.6). It runs on **Linux, Windows and macOS** and uses only the Python standard library.

> Screening task 5, eSim Semester Long Internship (Autumn 2026, FOSSEE).
> See [DESIGN.md](DESIGN.md) for the architecture.

## Features

| Area | What it does |
|---|---|
| **eSim release profiles** | `esim-2.5` and `esim-2.6` hold the requirements of each eSim release, taken from the official installer scripts. Switch with one setting. |
| **Installation** | Installs missing tools through apt, winget, Chocolatey, Homebrew or pip. Dependencies are installed first, the result is verified afterwards, and exact versions can be installed. |
| **Version control** | Each tool has a version requirement (`>=35`, `>=8,<10`, `==8.*`). If the package manager's latest version is outside that range (for example winget's KiCad 10 for eSim 2.6), it installs the profile's recommended version instead. You can also pin a tool to an exact version. |
| **Updates** | `outdated` shows installed and latest versions; `update` upgrades them, but never past the range the eSim release supports, and never a pinned tool. |
| **Dependency checker** | `doctor` prints the dependency tree, explains what is missing or incompatible, who needs it, and how to fix it. |
| **Configuration** | Preferred package manager per OS, custom tool locations, the Python interpreter eSim uses. |
| **PATH / environment** | `env` generates shell scripts that put every tool on `PATH` and set `ESIM_<TOOL>` variables; `--persist` makes the change permanent. |
| **Logging** | Every action is recorded; `log` shows the history. |
| **Safety** | Shows the plan and exact commands before changing anything. `--dry-run` everywhere, `--json` for scripting. |

## Requirements

* Python **3.8+**, with no other packages needed.
* For installs, at least one supported package manager:
  * Linux: `apt` (Debian/Ubuntu)
  * Windows: `winget` (built into Windows 10/11) and/or Chocolatey. Chocolatey needs an Administrator terminal.
  * macOS: Homebrew
  * Python packages: `pip`

## Setup

```bash
git clone <this-repo-url> esim-tool-manager
cd esim-tool-manager

# Option A: run directly, no install
python -m esim_tool_manager --help        # Windows: py -3 -m esim_tool_manager --help

# Option B: install the `esim-tm` command
pip install .
esim-tm --help
```

## Usage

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
| Source | [`installers` branch, `install-eSim-25.04.sh`](https://github.com/FOSSEE/eSim/tree/installers/Ubuntu/install-eSim-scripts) | [`master`: `Ubuntu/install-eSim.sh`, `requirements.txt`, `windows/deps-manifest.json`](https://github.com/FOSSEE/eSim) |
| GUI | PyQt5 | PyQt6 + PyQt6-QScintilla |
| KiCad | `>=6.0,<9`, installs 8.0.8 | `>=8.0,<10`, installs 9.0.3 |
| Ngspice | `>=35` | `>=45` (45.2) |
| Verilator | `>=4` | `>=5` |
| Linux extras | xterm (required) | — |
| Unsupported OS | — | Ubuntu 22.04 (`doctor` warns) |

Both profiles install GHDL only as `ghdl-llvm`, never the `ghdl` meta-package or the mcode build: eSim's own installer notes that mcode cannot link the NGHDL socket server.

### See what is installed

```text
$ esim-tm list
TOOL        CATEGORY  REQUIRED  VERSION  NEEDS   STATUS   LOCATION
----------  --------  --------  -------  ------  -------  ------------------
ngspice     core      yes       42       >=35    ok       /usr/bin/ngspice
kicad       core      yes       -        >=6.0   missing  -
ghdl        hdl       no        -        >=1.0   missing  -
...
```

The exit code is 1 if a required tool is missing, so it can be used in scripts.

### Diagnose problems

```text
$ esim-tm doctor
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
esim-tm install kicad                 # one tool (asks before running)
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
esim-tm update            # upgrade everything that has an update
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

### Logs and registry

```bash
esim-tm log -n 50   # recent actions (install, update, config...)
esim-tm tools       # all known tools, their dependencies and package names
```

Data is merged in layers: built-in `data/tools.json` → the active profile (`data/profiles/<name>.json`) → your own `~/.esim-tool-manager/tools.json`. To make a new profile, copy one into `~/.esim-tool-manager/profiles/`.

Add or override tools without editing code by creating `~/.esim-tool-manager/tools.json`:

```json
{ "tools": [
    { "name": "kicad", "version_spec": ">=8,<9" },
    { "name": "iverilog", "executables": ["iverilog"], "version_args": ["-V"],
      "version_regex": "version\\s+(\\d+(?:\\.\\d+)*)", "required": false,
      "packages": { "apt": "iverilog", "brew": "icarus-verilog" } }
] }
```

## Running the tests

```bash
python -m unittest discover -s tests -t tests -v      # Windows: py -3 -m unittest ...
```

The tests use a fake command runner and filesystem, so they run on any OS, need no network and install nothing.

## Trying it safely

To test real installs without touching your main Python, point the manager at a virtual environment:

```bash
python -m venv /tmp/esim-venv
esim-tm config set python /tmp/esim-venv/bin/python   # Windows: ...\Scripts\python.exe
esim-tm install watchdog --yes
esim-tm list watchdog
```

Use `--dry-run` with system tools to see exactly which `apt`/`winget`/`choco` command would run.

## Project layout

```
esim_tool_manager/
  cli.py               command-line interface
  manager.py           orchestration: plan, execute, verify, updates, dependency report
  registry.py          tool definitions + dependency graph (topological sort)
  detector.py          locate binaries, read versions
  version.py           version parsing and spec matching
  package_managers.py  apt / brew / choco / winget / pip adapters
  config.py            settings
  envsetup.py          PATH and environment variables
  actionlog.py         action history and log file
  platform_info.py     OS / distro / admin detection
  runner.py            subprocess wrapper (dry-run, timeouts)
  data/tools.json      base tool registry
  data/profiles/       per-release requirements (esim-2.5, esim-2.6)
tests/                 unit tests
DESIGN.md              design document
```

## Notes and limitations

* The profiles reflect the FOSSEE/eSim `master` and `installers` branches as of November 2026. When eSim changes its installer, update the matching file in `data/profiles/`.
* On Ubuntu, eSim's NGHDL step builds its own ngspice (in `~/nghdl-simulator`). The manager searches there as well as `PATH`, but installing ngspice through apt gives a system copy, not eSim's build.
* eSim's installer gets PyQt5/PyQt6 from apt on Ubuntu. This tool installs Python packages with pip into the interpreter set by `config set python`; a virtual environment is the safest choice.
* Verilator, GHDL (LLVM) and Icarus Verilog have no winget/Chocolatey packages. On Windows the manager reports them as manual installs and points to MSYS2, which is what eSim's own Windows build uses.
* winget changes to `PATH` only appear in new terminals. The manager also searches the usual install folders, so it can still find freshly installed tools.

## License

GPL-3.0-or-later, the same license as eSim.
