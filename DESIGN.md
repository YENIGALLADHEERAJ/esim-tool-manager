# eSim Automated Tool Manager: Design Document

## 1. Problem

eSim relies on external programs: **Ngspice** for simulation, **KiCad** for schematics and PCBs, **GHDL** and **Verilator** for its mixed-signal HDL features (NGHDL and NgVeri), the build tools those need, and a set of **Python packages** for the GUI. Today users install all of these by hand or with a one-off shell script. That approach breaks when:

* a distribution renames or drops a package,
* a tool is installed but not on `PATH`,
* the installed version is too old or too new for eSim,
* the user is on Windows, where there is no single package manager.

The Tool Manager automates installing, detecting, version-checking, updating and configuring these tools. It works on Linux, Windows and macOS. The requirements it enforces come from eSim's own installer scripts, with one profile per eSim release (§5).

## 2. Goals and non-goals

| Goals | Non-goals (for this prototype) |
|---|---|
| Detect every tool eSim needs, with its version and location | Building tools from source |
| Install missing tools through the OS package manager, dependencies first | Shipping its own copies of binaries |
| Enforce version requirements and allow pinning exact versions | Replacing eSim's own installer |
| Check for and apply updates | GUI (the design leaves room for one; see §9) |
| Manage `PATH` and environment variables | |
| Log every action | |
| Zero third-party dependencies (stdlib only), so it runs before anything else is installed | |

### Requirement coverage

The task asks for any two of these. All five are implemented.

| Requirement | Where |
|---|---|
| Tool installation management (download/install, OS compatibility, version control) | `manager.plan_install` / `execute`, `package_managers.py`, pins in `config.py` |
| Update and upgrade system | `manager.check_updates` / `plan_update`, CLI `outdated` / `update` |
| Configuration handling (settings, paths, environment variables) | `config.py`, `envsetup.py`, CLI `config` / `env` |
| Dependency checker | `registry.resolve` (dependency graph), `manager.dependency_report`, CLI `doctor` |
| User interface + action log | `cli.py`, `actionlog.py`, CLI `list` / `log` |
| *Optional:* cross-platform, package-manager integration | apt, Homebrew, Chocolatey, winget, pip adapters |

## 3. Architecture

```mermaid
flowchart TD
    CLI["cli.py<br/>commands, tables, prompts, --json"] --> TM

    subgraph Core
        TM["manager.py<br/>ToolManager: plan, then execute"]
        REG["registry.py<br/>tool definitions + dependency graph"]
        DET["detector.py<br/>locate binaries, read versions"]
        VER["version.py<br/>parse / compare / specs"]
        PM["package_managers.py<br/>apt | brew | choco | winget | pip"]
        CFG["config.py<br/>user settings, pins, paths"]
        ENV["envsetup.py<br/>PATH + ESIM_* variables"]
        LOG["actionlog.py<br/>text log + JSONL history"]
        PLAT["platform_info.py<br/>OS, distro, admin?"]
    end

    RUN["runner.py<br/>the only place subprocesses start<br/>(dry-run, timeouts, errors)"]

    TM --> REG & DET & PM & CFG & LOG & PLAT
    CLI --> ENV
    DET --> VER
    REG --> VER
    DET --> RUN
    PM --> RUN
    REG -. reads .-> JSON[("data/tools.json<br/>+ ~/.esim-tool-manager/tools.json")]
    CFG -. reads/writes .-> CJSON[("~/.esim-tool-manager/config.json")]
    LOG -. writes .-> LOGS[("~/.esim-tool-manager/logs/")]
```

### Layers

1. **Interface:** `cli.py`. Parses arguments, renders tables or JSON, asks for confirmation. It contains no business logic, so a GUI could call the same `ToolManager` methods.
2. **Orchestration:** `manager.py`. Decides *what* should happen.
3. **Domain services:** registry, detector, version, config, envsetup, actionlog. Each has one responsibility.
4. **Adapters:** `package_managers.py`. Translate generic "install X at version V" into commands for each package manager.
5. **Execution:** `runner.py`. Every external command passes through here.

## 4. Module breakdown

| Module | Responsibility | Key types / functions |
|---|---|---|
| `registry.py` | Loads tool definitions from JSON, validates them, merges user overrides, resolves dependencies | `Tool`, `Registry.load`, `Registry.resolve` |
| `version.py` | Parses messy version strings (`ngspice-42`, `1:8.0.4+dfsg-1`) and checks specs (`>=6,<9`, `==8.*`) | `parse_version`, `compare`, `satisfies` |
| `detector.py` | Finds a tool: config override → `PATH` → known install dirs → package database. Reads its version by running it | `Detector.locate`, `Detector.status`, `ToolStatus` |
| `package_managers.py` | One adapter per package manager: build install/upgrade commands, query installed/latest version | `PackageManager`, `Apt`, `Brew`, `Choco`, `Winget`, `Pip` |
| `manager.py` | Selects a package manager, builds plans, executes them, verifies results, checks for updates | `ToolManager`, `PlanItem`, `ActionResult` |
| `config.py` | Persistent settings with defaults and dotted-key access | `Config` |
| `envsetup.py` | Generates `esim-env.sh` / `esim-env.ps1`; persists `PATH` (user scope only) | `collect`, `write_scripts`, `persist` |
| `actionlog.py` | Rotating text log + JSON-lines action history | `ActionLog.record`, `ActionLog.tail` |
| `platform_info.py` | OS, distro, architecture, admin rights | `detect`, `PlatformInfo` |
| `runner.py` | Runs commands with timeouts; dry-run for mutating commands | `Runner`, `Result` |

## 5. Data model

### Tool registry (`data/tools.json`)

Tools are described as **data, not code**. Adding a tool means adding a JSON entry, with no Python changes:

```json
{
  "name": "kicad",
  "kind": "system",                       // or "python" (pip package)
  "required": true,
  "executables": ["kicad-cli"],
  "version_args": ["--version"],
  "version_regex": "(\\d+\\.\\d+(?:\\.\\d+)?)",
  "version_spec": ">=6.0",
  "packages": {"apt": "kicad", "brew": "kicad", "choco": "kicad", "winget": "KiCad.KiCad"},
  "search_paths": {"windows": ["C:/Program Files/KiCad/*/bin"]},
  "manual_url": "https://www.kicad.org/download/",
  "depends_on": []
}
```

Two more optional fields: `platforms` (for example xterm is `["linux"]` only) and `recommended_version` (see §6, Install).

### Release profiles (`data/profiles/*.json`)

Different eSim releases need different tools. The requirements below were read from eSim's own installer scripts in the FOSSEE/eSim repository:

| | `esim-2.5` (`installers` branch, `install-eSim-25.04.sh`) | `esim-2.6` (`master`: `install-eSim.sh`, `install-nghdl.sh`, `requirements.txt`, `windows/deps-manifest.json`) |
|---|---|---|
| GUI | PyQt5 | PyQt6 + PyQt6-QScintilla |
| KiCad | `>=6.0,<9`, recommended 8.0.8 | `>=8.0,<10`, recommended 9.0.3 |
| Ngspice | `>=35` | `>=45`, recommended 45.2 |
| Verilator | `>=4` | `>=5` |
| Unsupported | — | Ubuntu 22.04 |

A profile is a list of partial tool entries plus metadata (`description`, `source`, `unsupported`). Data is merged in three layers, later layers winning field by field:

```
data/tools.json  →  data/profiles/<profile>.json  →  ~/.esim-tool-manager/tools.json
   (what exists)        (what this release needs)        (local overrides)
```

The active profile is a config setting (`config set profile esim-2.6`) and can be overridden per command (`--profile`). Users can add their own profiles in `~/.esim-tool-manager/profiles/`, for example a college lab could pin exact versions for every machine.

One requirement is enforced in the base registry for every profile: GHDL is only ever installed as `ghdl-llvm`. eSim's installer warns that the `ghdl` meta-package resolves to the mcode backend, and mcode cannot link the NGHDL socket server.

Users can override any field, or add tools, in `~/.esim-tool-manager/tools.json`. Entries are merged by name, so overriding `version_spec` keeps the rest of the default entry.

### Dependency graph

`depends_on` forms a directed graph (for example `verilator → make, g++`, `matplotlib → numpy`). `Registry.resolve` does a **depth-first topological sort**. Dependencies always come before the tools that need them, each tool appears once, and cycles are rejected with the full path (`a -> b -> a`). The graph is validated when the registry loads, so a bad user file fails early with a clear message.

### Tool state

```
missing ──install──▶ ok
   ▲                 │ version no longer satisfies spec / pin
   │                 ▼
   └──────────── incompatible ──install (target version)──▶ ok
installed but version unreadable ──▶ unknown-version
```

## 6. Key flows

### Install

```mermaid
sequenceDiagram
    participant U as User
    participant C as CLI
    participant M as ToolManager
    participant R as Registry
    participant D as Detector
    participant P as PackageManager
    participant X as Runner

    U->>C: esim-tm install verilator
    C->>M: plan_install(["verilator"])
    M->>R: resolve → [make, g++, verilator]
    loop each tool
        M->>D: status(tool)
        D->>X: which / "<tool> --version"
        M->>M: pick first available manager from preferred_managers
        M->>P: install_cmd(package, pinned version?)
    end
    M-->>C: plan (skip / install / manual / blocked)
    C->>U: show plan + exact commands, ask "Proceed?"
    U->>C: y
    C->>M: execute(plan)
    loop each item
        M->>X: run(cmd, mutating=True)
        M->>D: re-detect to verify
        M->>M: log result; skip dependents if a dependency failed
    end
    M-->>C: results table
```

Design points:

* **Plan, then execute.** Planning is read-only. The user sees the exact commands before anything runs. `--dry-run` runs the whole pipeline without mutating commands, and `--json` exposes the plan to scripts.
* **Verification.** After installing, the tool is detected again. Exit code 0 alone is not trusted.
* **Failure isolation.** If `make` fails, `verilator` is skipped with the reason "dependency failed: make". Independent tools still install.
* **Privilege awareness.** On Windows, Chocolatey needs an elevated shell. The plan marks those items `blocked` up front instead of failing halfway. On Linux, apt commands are prefixed with `sudo` when not running as root.
* **Manager selection.** `preferred_managers` in the config sets the order per OS (default Windows: winget then choco). The first manager that is installed *and* has a package for the tool wins. If there is none, the item is `manual` with a download URL.
* **Choosing a version that fits.** OS package managers install "latest" and cannot take a range. If the spec has an upper bound, the planner first asks for the latest version. If that version is outside the range (winget offers KiCad 10.0.8 while eSim 2.6 needs `<10`), it installs the profile's `recommended_version` (9.0.3) instead. If no recommended version exists, the plan says so and suggests `config pin`. pip *can* take ranges, so Python packages are installed as `volare>=0.20.6,<0.21` directly.
* **Precedence:** explicit `--version` > config pin > recommended version (only when needed) > latest.

### Update

`check_updates` asks each tool's package manager for the latest version (`apt-cache policy`, `winget show`, `choco search`, `brew info`, `pip index`) and compares it with the installed version. Pinned tools are never upgraded; they are reported as "pinned to X". A newer version outside the profile's range is also not offered (for example KiCad 9 → 10 under eSim 2.6), so `update` can never break a working eSim setup. `update` turns the result into a plan and reuses the same execute path.

### Dependency check (`doctor`)

This builds the dependency tree for all required tools (or the tools named), detects each node, and reports every missing or incompatible tool. For each problem it shows *who needs it* and a fix command. The exit code is non-zero when a required tool has a problem, so it can gate CI or an eSim launcher script.

### Configuration and environment

* `config pin kicad 8.0.9` changes the effective requirement to `==8.0.9`. It is passed to the package manager (`--version 8.0.9`, `kicad=8.0.9`) and blocks upgrades.
* `config path ngspice D:/Spice64/bin` covers non-standard install locations.
* `env` writes `esim-env.sh` and `esim-env.ps1`. Each puts every detected tool directory on `PATH` and exports `ESIM_NGSPICE=/path/to/ngspice` and similar. `env --persist` adds one `source` line to `~/.bashrc` / `~/.zshrc`, or on Windows appends to the **user** `PATH` in the registry and broadcasts `WM_SETTINGCHANGE`. It never touches the system-wide `PATH`.

## 7. Error handling and safety

| Situation | Behaviour |
|---|---|
| Program missing / hangs / not executable | `Runner` returns exit code 127 / 124 / 126 with a message; nothing raises |
| Unknown tool name, bad spec, bad JSON | Clear `error:` message, exit code 2 |
| Package manager command fails | Item marked `failed` with stderr; dependents skipped; logged |
| Not admin on Windows for choco | Item `blocked` before running |
| Non-interactive shell without `--yes` | Refuses to change anything |
| Config write | Written to a temp file then atomically renamed |

Every action (install, update, config change, update check) is appended to `logs/history.jsonl` and to a rotating `logs/tool-manager.log`.

## 8. Testing strategy

* `runner.py` is the only subprocess boundary, and `Detector` takes `which`, `isfile` and `glob` as parameters. Tests swap in a `FakeRunner` and a fake filesystem, so the **whole stack runs on any OS without installing anything**.
* 50 unit tests cover version parsing and specs, dependency ordering and cycle detection, registry overrides, profiles (loading, merging, user profiles, unsupported-OS detection), detection (PATH, config override, package-database fallback), planning (skips, dependencies, manual, blocked, pins, manager preference, range-aware version choice), execution (verification, failure propagation, dry-run), update checks (pins, never leaving the supported range), parsing of apt/winget/choco output, config round-trip, environment scripts and the CLI.

## 9. Extensibility and future work

* **New tool:** add a JSON entry.
* **New package manager** (dnf, pacman, MSYS2): one `PackageManager` subclass registered in `MANAGERS`.
* **GUI:** `ToolManager` returns plain dataclasses, so a PyQt5 front end (eSim already depends on PyQt5) can reuse it unchanged.
* **Direct downloads** for tools with no package (for example Ngspice on Windows without Chocolatey), with SHA-256 checksum verification.
* **eSim integration:** run `doctor --json` at eSim startup and offer to fix problems.
* **Per-distro profiles:** eSim 2.6's installer uses a different minimum KiCad major for each Ubuntu release (8 on 25.04, 9 on 24.04 and 26.04). Profiles could gain an `overrides_by_distro` section for this.
* **apt-provided Python packages:** on Ubuntu, eSim takes PyQt6 and matplotlib from apt (`python3-pyqt6`), not pip. A `python_apt` package mapping would mirror that exactly.
* **MSYS2 adapter** for the HDL toolchain on Windows (eSim's own Windows build installs `mingw-w64-x86_64-{verilator,ghdl-llvm}` through MSYS2's pacman).
