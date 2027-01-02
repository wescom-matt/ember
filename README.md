# Ember and ColdBoot

**Version 0.24.0** · private repo `wescom-matt/ember` · runs on the Nomad box (ThinkPad P1, `think-pad-p1`, 192.168.1.177)

**Ember** is an offline workshop assistant you open in a web browser on the home network. Its main jobs:

1. **Radio programmer:** reads, edits and writes radio channels with CHIRP, with an offline radio library that includes an AMSAT satellite pack (section 9).
2. **Coding, build and flash tool:** writes code and builds and flashes ESP32/LoRa boards (PlatformIO, arduino-cli, esptool).
3. **3D printer helper:** runs the ELEGOO Centauri Carbon 2, slices offline and keeps a parts library.
4. **Config changer, installer and fixer:** reads logs, edits config files, restarts services and installs packages on the P1 and your other computers.

5. **Off-grid project work:** keeps Outpost and the other `wescom-matt` projects buildable with no internet: repo mirrors, cached toolchains and packages, a developer reference library and a Projects view (section 13).
6. **Small-model helpers:** a context budget, code index, project notes, small-step mode, rolling chat summary, trimmed build errors and edit-by-diff help the small local models do real project work (section 14). Every model gets a 16K context unless the chat picks another size. Chat can attach photos for vision models.

Ember is also a **general-purpose chat assistant**. Ask it anything: it answers from the local AI model, and when it helps it searches and cites the Nomad library, the radio and developer references or the parts library. Offline it is slower than an online assistant, and the small local model knows less, so check anything important. Ember never contacts the internet.

**ColdBoot** (`coldboot.sh`) rebuilds the whole P1 setup and Ember with one command, even offline from a USB disk. It also checks health and backs up and restores Ember's data.

| Document | What's in it |
|---|---|
| [COLDBOOT.md](COLDBOOT.md) | Step-by-step rebuild guide: USB contents, fresh install, sudo steps, troubleshooting |
| [docs/RECOVERY-PLAN.md](docs/RECOVERY-PLAN.md) | Plain description of the system and what to do in each disaster |
| [docs/CAPA-stream-hardening.md](docs/CAPA-stream-hardening.md) | 21 Dec 2026 stalled-stream incident, root causes, and invariants |
| [coldboot/Modelfiles.md](coldboot/Modelfiles.md) | Recipes for the custom 4k models |

---

## Contents
1. [The system on the P1](#1-the-system-on-the-p1)
2. [First-time setup (Matt runs these by hand)](#2-first-time-setup-matt-runs-these-by-hand)
3. [Using Ember](#3-using-ember)
4. [Users, admin and permissions](#4-users-admin-and-permissions), including [Accounts](#accounts)
5. [Computers (targets), roles and SSH keys](#5-computers-targets-roles-and-ssh-keys)
6. [Running commands safely](#6-running-commands-safely), including [Investigate](#61-investigate-this-computer-or-another-one)
7. [Fix and install mode](#7-fix-and-install-mode)
8. [Radio programming (CHIRP)](#8-radio-programming-chirp)
9. [Radio reference library](#9-radio-reference-library)
10. [Code, build and flash (build hosts)](#10-code-build-and-flash-build-hosts), including the [Code tab](#code-tab)
11. [3D printer: ELEGOO Centauri Carbon 2](#11-3d-printer-elegoo-centauri-carbon-2)
12. [Parts library](#12-parts-library)
13. [Off-grid project work](#13-off-grid-project-work)
14. [Small-model helpers](#14-small-model-helpers)
15. [Security model](#15-security-model)
16. [ColdBoot](#16-coldboot)
17. [Where things live](#17-where-things-live)
18. [Troubleshooting](#18-troubleshooting)
19. [Honest limits](#19-honest-limits)
20. [For developers](#20-for-developers)
21. [Version history](#21-version-history)

---

## 1. The system on the P1

| Part | What it does | Address / command |
|---|---|---|
| Nomad (Project Nomad, Docker) | Offline library (medical, repair, radio, outdoors...). Installed separately. | `/opt/project-nomad` |
| Qdrant (in Nomad) | Library search index, `nomad_knowledge_base`, about 3.6 million passages | `127.0.0.1:6333` |
| Kiwix (in Nomad) | The library server. Ember searches the books that Qdrant has not indexed through it | `127.0.0.1:8090` |
| Ollama 0.40.14 (in Nomad) | Runs the AI models | `127.0.0.1:11434` |
| Models | `qwen3.5:4b` (default since 0.18: more than twice as fast), `qwen3.5-9b-4k` (slower, plans code jobs), `qwen3.5-9b-8k` (the same model), `llama3.2-4k`, `llama3.2-1b-4k`, `nomic-embed-text:v1.5` (search). The "4k" and "8k" in a name no longer set the size: since 0.24.0 Ember gives every model 16K (section 14). | |
| nomad-search | Library search command, also used by Goose | `nomad-search "question"` |
| Goose 1.59.1 | Terminal AI agent, asks before every action | `goose`, `goose-lw "task"` |
| Open Interpreter 0.4.3 | Code agent, asks before running code | `ai-interp` |
| **Ember** | This repo: the web app | `https://192.168.1.177:8600` |
| **ColdBoot** | Rebuild, check, backup, restore, offline cache | `~/ember/coldboot.sh` |

Other computers Ember can work on (once you add them, section 5):

| Computer | Typical role | Notes |
|---|---|---|
| Mint | radio host, build host | Linux, user `matt` |
| Zorin (T480s) | radio host | Linux, user `mwescom` |
| Los Gatos | build host, radio host | Windows (PowerShell) |
| Centauri Carbon 2 | printer | LAN only |

---

## 2. First-time setup (Matt runs these by hand)

Ember 0.6.0 is installed and running on the P1. These steps need you, because they need a password, a sudo prompt or physical access.

1. **Make your Ember admin account** (on the P1):
   ```bash
   ember create-admin matt        # asks for a password, 10+ characters
   ```
2. **Open Ember:** `https://192.168.1.177:8600`. Accept the certificate warning once; the certificate is self-signed.
3. **Turn on command running:** Users & admin → Targets & credentials → **Command running**.
4. **Add the P1 itself:** add a target of type **This computer**.
5. **Add your other computers.** For each one, add a credential, choose **Generate SSH key** and copy the public key into that computer's `~/.ssh/authorized_keys`. Then add the target with its roles and click **Test**. Details are in section 5.
6. **Set up each radio or build host** (Mint, Zorin). On that computer:
   ```bash
   git clone matt@192.168.1.177:ember ~/ember                       # copy from the P1 (or: git clone /media/USB/coldboot-cache/ember.bundle ~/ember)
   bash ~/ember/coldboot/buildhost/install-buildhost.sh             # radio + build tools, no sudo
   bash ~/buildhost-sudo-steps.sh                                   # read it first; needs your password
   ```
   The sudo steps add you to the `dialout` group (USB radio cables), install the udev rules for ESP32 boards and add the slicer's WebKit library. Log out and back in afterwards. On Los Gatos (Windows) run `coldboot\buildhost\install-buildhost.ps1` in PowerShell. It needs internet.
7. **Printer:** on the Centauri Carbon 2 screen, turn on **LAN-only mode** and note the **access code**. In Ember, add a password credential holding the access code. Then add a target of type **Printer** with the printer's LAN IP and that credential.
8. **Pick active hosts:** Workshop → Hosts. Choose the default radio host and build host.
9. **Make a USB copy** (section 16): `./coldboot.sh cache /media/matt/USB/coldboot-cache` and `./coldboot.sh backup --out /media/matt/USB/backups`.
10. **Later, when you're home with the P1:** set up Tailscale for remote access (section 3). It is not installed yet.

---

## 3. Using Ember

**Open it**
- At home: `https://192.168.1.177:8600`.
- Away from home, until Tailscale is set up: from a computer that can reach the P1, run `ssh -L 8600:127.0.0.1:8600 matt@192.168.1.177`, then open `https://localhost:8600`.
- **Tailscale (later):** this will be set up when you're home with the P1. It needs sudo and your Tailscale login. Ember stays the same; Tailscale only adds a private route to it from away. ColdBoot doesn't install or change Tailscale.

**The screen**
- **Left sidebar:** your chats (search, rename, delete), **Code**, **Workshop**, **Users & admin** (admins only), **Memory**, **Account**, **Change password**.
- **Chat box:** pick the model (each one shows its size, a short label, a second line saying what it is good for, **Vision** when it can see images, the context cap, and a P1 fit hint: **Fast / GPU**, **Partial RAM**, or **Slow / RAM**), the knowledge base (**None**, **Nomad**, **Radio reference**, **Parts library**, **Developer reference**), Think mode, **Survival** (worst-case off-grid recovery), the **host pill** (Auto, P1, Mint, Los Gatos, …), **Commands** with a target computer, **Investigate**, the **Project** (loads its notes and code) and **Small steps**. Attach up to 4 photos with the image button, the phone camera/gallery, or paste. Ember shrinks each photo in the browser (about 1024 px, JPEG) before upload. Vision models such as Qwen 3.5 or Gemma 4 can read them; other models ask you to pick a vision model. Under the box: a context indicator and, for a big model or a big context, how long it takes to read.
- **Workshop window** has six tabs: **Radio**, **Printer & slicing**, **Parts library**, **Hosts**, **Projects** (with project notes and the code index) and **Models** (speed sample).

**The `ember` command (on the P1)**

| Command | What it does |
|---|---|
| `ember status` / `start` / `stop` / `restart` | Controls the service |
| `ember logs [N]` | Last N log lines (default 50) |
| `ember url` | The LAN address |
| `ember create-admin NAME` | Makes an admin (password typed at a hidden prompt) |
| `ember reset-password NAME` | Sets a new password |
| `ember list-users` | Lists accounts |
| `ember version` | Prints the version |

Passwords are never taken as command-line arguments, printed or logged.

---

### Everyday extras

- **Try again** under an answer asks again. **Edit** under your message changes it. Both replace that message and everything after it, and commands that already ran stay in the audit log.
- **Delete** moves a chat to **Recently deleted** for 30 days. **Save** downloads a chat as a text file.
- **Account → Appearance** picks light, dark, or whatever the device uses.
- **On a phone**, use the browser's *Add to Home screen* for an Ember icon. The phone may still warn about the certificate until it trusts it.
- **Keys:** `/` write, `Alt+N` new chat, `Ctrl+K` search, `Esc` stop, `?` help.

## 4. Users, admin and permissions

- A new person needs a one-time **invite code** to create an account (see [Accounts](#accounts)). Admins can also add accounts directly. The limit is 50 users, and Ember always keeps at least one active admin.
- **Users & admin → Users:** add users, make or remove admins, tick **Run commands**, disable accounts, reset passwords.
- To run commands, use the Workshop or edit files, all of these must be on:
  1. the **master switch** (Command running; off by default)
  2. **Run commands** permission for that user (admins have it)
  3. the safety checks in section 6
- **Users & admin → Health:** whether the models and library are answering, free disk space, and the backups. **Back up now** makes one on the spot.
- **Audit log:** logins, failed logins and lockouts, user and admin changes, credential and target changes, and every command, file edit, radio action and printer action, with who did it, its risk, the decision and the result.

### Accounts

Creating an account needs an invite code. An admin makes one under **Users & admin → Users → Invite someone**. It works once, for 7 days, and only its hash is stored. An admin can turn codes off there, which lets anyone on the network join. After 10 wrong codes in 15 minutes, that computer has to wait. `EMBER_SIGNUP=open` opens sign-up on a copy with no admin yet; the K3s test image uses it.

**Account → Other devices** signs you out everywhere except where you are.

**Create account** asks for a username, a password (10 or more characters, stored as an argon2id hash), a display name, an email (used on commits), and a security question and answer. Pick a question from the list or write your own. The answer is stored as an argon2id hash. Ember compares answers without caring about capital letters or spaces.

**Forgot password** asks for the username, then the security question, then a new password. **Forgot username** asks for the email, then that account's security question, and then shows the username. A miss always says "That didn't match." After 5 tries in 15 minutes from the same computer, or for the same username or email, Ember asks you to wait.

The first time you sign up, one screen asks you to confirm the name and email, choose whose name goes on commits (yours, or another account from the list), and tick the projects you work on. The list is the git checkouts already in the project folder, with the remote they already use. You do not type a remote. Change these later under **Account**. An account created before this, or by an admin, can set a security question there too. Until it has one, use **Forgot password** only after that, or run `ember reset-password` on the P1.

**Code** shows only the projects that account picked. Admins, and accounts that already existed (such as `matt`), see every project until they narrow the list under Account. A commit uses the chosen name and email on that one git command. Ember does not change the computer's or the repo's git config, and this version does not add GitHub tokens. The push still goes to the remote the checkout already has (the Mint mirror).

A new account can run commands when Command running is on. It is not an admin. Admins still manage users, computers, and the project folder.

## 5. Computers (targets), roles and SSH keys

A **target** is a computer or device Ember can work on:
- **This computer** (the P1)
- **SSH** (Linux with bash, or Windows with PowerShell)
- **Printer**

**Add an SSH computer**
1. Users & admin → Targets & credentials → add a credential → **Generate SSH key** → **Copy public key**.
2. On that computer, add the key as one line to `~/.ssh/authorized_keys`. On Windows use `C:\Users\<you>\.ssh\authorized_keys`, or `C:\ProgramData\ssh\administrators_authorized_keys` for admin accounts. Use a normal account, never root. A password credential also works.
3. Add the target: name, host or IP, port, user, Linux or Windows, the credential, and **Roles**. Presets fill in Mint, Zorin, Los Gatos and the printer.
4. Click **Test**. The first connection saves the computer's host key fingerprint. If the key ever changes, Ember refuses to connect until an admin clicks **Reset key**. That protects you from a fake computer on the network.

**Roles**
- A comma list: `radio`, `build`, `printer`, `general`, or your own words (letters, numbers and `-`).
- **Active host:** Workshop → Hosts sets the radio host and build host for everyone. Each chat can pick a different one ("this chat").
- If nothing is set, Ember uses the first enabled computer in this order:
  - radio: Mint, Zorin, Los Gatos
  - build: Los Gatos, Mint
- In a chat, the model can run a command on the chat's target, the radio host or the build host.

Ember never installs anything on other computers by itself. Their tools come from `install-buildhost.sh`, which you run there.

## 6. Running commands safely

When Command running is on, plain chat can use the local P1 and any enabled saved SSH computer. Ask in ordinary words (“check disk usage on the P1”, “log into Mint and check its logs”). The host pill shows Auto or the pinned computer. Tick **Commands** only if you want the old target dropdown. The model must support tools; the default `qwen3.5:4b` does.

- **Safe commands** (read-only, like `ls`, `cat`, `journalctl`, `systemctl status`) run straight away.
- **Risky commands** show a card with the host, the exact command, and the reason, then wait for **Approve**, **Edit / Run edited**, or **Deny**. Risky includes:
  - recursive delete, `dd`, `mkfs`, shutdown or reboot
  - `sudo`, package installs, recursive chmod or chown
  - writes outside your home folder, command substitution
  - flashing: `esptool write_flash`, `pio -t upload`, `arduino-cli upload`
  - CHIRP uploads and memory writes to a real radio port
  - slicer output outside your home folder
  - PowerShell `Remove-Item -Recurse`, `Format-*`, `Stop-Computer`
  - anything unknown or that can't be parsed
- **Practice run:** before any script, and before any command that deletes, moves, overwrites or empties files, Ember does it for real on a throwaway copy (`ember/practice.py`) and shows the exact files with their dates. The real files stay as they are until you press OK. See 6.2.
- Limits:
  - 8 actions per reply
  - 120 seconds per command
  - commands up to 2,000 characters
  - output stored up to 8,000 characters; the model sees 2,500
- Each command card shows the host, command, exit code, duration, and stdout/stderr. Long output is shortened until you expand it.
- Known secrets are removed from output, and passwords and keys never reach the AI model.
- Password `sudo` works on the P1 and on SSH computers. Type `sudo password: …` in the chat. Ember refuses the first time, then keeps it in memory for that chat only and passes it to `sudo -S` on stdin.
- **Memory** (sidebar) stores short facts for this account: hardware roles, SSH quirks, standing rules. Ember adds them to later chats. Notes stay in the local SQLite database. Passwords and keys are rejected.

### 6.1 Investigate this computer or another one

Turn on **Investigate** under the chat box. Use it for “look at this computer” or “connect to 192.168.1.177 and scan the network.” Ember plans, shows each command, and waits.

- **Approve** runs the command shown. **Run edited** runs what you typed instead. **Deny** skips it.
- **Allow changes** stays off. Ember can look (files, disks, `nmap`) but will not mount, write, install, or use sudo until you turn it on. A command it does not recognize counts as a change.
- **Skip asking** can be set for looking around, network scans, changes, or sudo. Turning any of these on warns you. It is a bad idea.
- **SSH key:** click **Make an SSH key** and copy the public key onto the other computer. That is the best login. **I already have a key** saves a private key encrypted. **Forget a saved key** is for when a computer was reinstalled.
- **Passwords:** type `password: …` or `sudo password: …` in the chat only if you must. Ember refuses the first time and warns you. Send it again only if you mean to. It stays in memory for that chat and is never written into the chat history, the log, or the disk. Signing out or restarting Ember forgets it. A sudo password is passed to `sudo -S` on standard input, not on the command line.
- Every signed-in account can use Investigate. It does not use the Command running switch.
- Up to 8 steps, then Ember stops and summarizes. Looking around is limited to about 45 seconds, a network scan to about 3 minutes.

### 6.2 The practice run

A small model can write a clean-up script that deletes the newest backups and say that it keeps them. So the card shows what the script really does, not what the model says about it.

- The command runs in a throwaway layer over your files: whatever it deletes or writes is only gone or changed in there. It has no network and cannot reach services, devices or other programs. The rest of the disk is read-only.
- The card lists what would be deleted, changed, moved and made. **Look closely** appears when something looks off: it deletes the newest files and keeps older ones, deletes every file of a kind, leaves no new file although a backup was asked for, leaves files empty, or stops with an error. Ember works this out itself; no model judges it.
- **OK, delete 4 files** runs it. Ember practises once more right before, and if the files are other ones by then, it does not run and shows the new list. **Fix the script** sends the facts back to the model, and the new script is practised too. **Change** takes your words, or lets you edit the command.
- A command that only makes new files runs as before: straight away if it did, with a card if it needed one. **Skip asking** in Investigate does not skip a card that would delete or change files.
- No practice run is possible with sudo, containers, databases, the internet, another computer reached from the script, Windows, writes outside the copied folders (such as `/mnt/c`), or more than 60 seconds or 4 GB. Then the card says why, shows the delete lines it found and what they match now, and **Cancel** is the main button. A script that hides a failed connection can still look finished, so read what it does.
- The other computer needs Python 3, and `bwrap` 0.11 or `unshare` with user namespaces. The P1 uses the first; Mint and Los Gatos the second. Nothing is installed there and nothing is left behind.

No new settings in `ember.env`. The database updates itself to schema 7 on startup. No extra packages: SSH uses the library Ember already has (`paramiko`), not `sshpass`. `nmap` is already on the P1. Mounting a USB disk uses `udisksctl` when it is installed; if that command fails, Ember shows the error. `nmap -sn` and `nmap -sT` do not need root. A SYN scan (`nmap -sS`) does.

Sudo from the Ember service needs the unit change in `deploy/ember.service` (`NoNewPrivileges` removed). On a machine that is already installed, copy that file to `~/.config/systemd/user/ember.service`, then `systemctl --user daemon-reload` and `ember restart`. Until then, sudo fails and Ember shows the error; looking around still works.

## 7. Fix and install mode

Ask Ember to fix or set up something in a chat with **Commands** on. It will:
- **read logs** with `journalctl -u NAME` and status commands (safe, automatic)
- **edit files** with `write_file`. This always shows a Confirm card with the exact diff. The old file is kept as `<file>.bak-ember`.
- **restart services** and **install packages**. These are always confirmed. If sudo needs a password, type `sudo password: …` in the chat (see section 6).

## 8. Radio programming (CHIRP)

CHIRP runs on the **radio host**, the computer the programming cable is plugged into. It's a pinned version (commit `a477ca9`) in its own Python environment.

**Steps (Workshop → Radio)**
1. Add the radio (name, model, port if known).
2. **Find ports** on the radio host.
3. **Read radio (backup).** The first step is always a download, and it's saved before anything else happens.
4. **Open** an image to see its channels.
5. **Edit** channels. This makes a new image, and nothing is sent to the radio yet. You see a diff against the image it came from.
6. **Upload.** You confirm first. Ember reads a fresh backup from the radio right before writing.

Images are stored per radio in `~/.local/share/ember/radios/<id>/`, each with a SHA-256 check.

| Radio | Support |
|---|---|
| Baofeng BF-F8 Plus | Yes (CHIRP `Baofeng_UV-5R` driver) |
| Baofeng UV-5R | Yes |
| Baofeng UV-9R Plus | Probably (`Baofeng_UV-9R`). Not tested on your radio. A wrong model fails safely on the radio's ID check. |
| Kenwood TK-271 | No CHIRP driver. Ember offers the TK-270 family as a try; otherwise use Kenwood KPG software. |
| AnyTone AT-D868UV | **Not supported by CHIRP** (DMR radio). Use AnyTone CPS on Windows. Ember can't read, edit or store its codeplug. |
| ICOM IC-7300 | Read-only: a text snapshot of memories over CI-V. No image download or upload. |

## 9. Radio reference library

An offline, searchable library. Pick **Radio reference** in the chat. Answers cite the source, and Ember won't invent frequencies. Rules and orbits change, so check the source date for anything that matters. Stored in `~/.local/share/ember/radio-kb/` (about 23 MB with the AMSAT pack); every source, its licence, date and checksum is listed in `radio-kb/SOURCES.json`.

**Core (23 sources):** the ARRL band plan, FCC Part 97 (amateur) and Part 95 (GMRS, FRS, MURS, CB), the marine, aviation and Part 90 frequency rules, USCG marine channels, NOAA weather radio, NOAA space weather and background pages.

**AMSAT pack (50 sources, ~14 MB raw, ~2,600 passages in the whole library):** for amateur satellite, aircraft scatter and VHF/UHF antenna work.
- **Satellites and frequencies:** SatNOGS DB (CC BY-SA 4.0): every in-orbit amateur satellite's active transmitters, with uplink/downlink, mode, baud and inverting flag (for example RS-44's V/U linear transponder).
- **TLEs:** CelesTrak's amateur group and AMSAT's `nasabare.txt` (public orbital data). They're also saved as plain files in `radio-kb/tle/`, so Gpredict can import them offline (Edit → Update TLE → from local files).
- **Ember guides** (written for Ember, in `docs/amsat/`):
  - pass prediction and TLE freshness
  - Doppler formulas and the "one true frequency" rule
  - Hamlib `rigctld` with the IC-7300. Note that it covers HF/6 m only, so it's useful just for 10 m/6 m links or with transverters.
  - `rotctld` with Gpredict
  - pointing a phased array from az/el (element phases, true time delay, grating lobes)
  - radar basics (pulse, FMCW), monopulse and beam-steered tracking, alpha-beta and Kalman track filters
  - beam update timing, pass scheduling, make-before-break handoff between satellites and Doppler hand-over
  - **cued beam steering** for ham links: a radar, ADS-B or orbit-prediction track turned into az/el and then into array or rotator pointing (frame conversion, track filter, latency prediction, Doppler); **aircraft scatter** on 2 m/70 cm/23 cm with ADS-B scheduling; and an overview of the VHF/UHF contest rules (ARRL, CQ WW VHF, IARU Region 1)
  - **Small mmWave radars as pointing cues** (TI IWR1843BOOST, D3 RS-6843 24-patch, TI IWR6843AOPEVM): specs, flashing with UniFlash, `.cfg` chirp files, the UART TLV format (point cloud, tracker output), mounting and lever-arm maths, smoothing, latency and rotctld, with honest range limits. The reader is `scripts/mmwave_cue.py` (CC0). TI/D3 documents are linked and summarised, not copied. See the comparison below.
  - **2 m and 70 cm Yagis:** element tables for 3-11 elements (144.2 MHz), 7-17 elements (432.1 MHz) and satellite 4-element (145.9) and 7-element (435.5) designs, designed and modeled by Ember with NEC-2 (gain, F/B, impedance, beamwidth, DL6WU stacking distances). Also boom correction, matching (folded dipole, 4:1 balun, hairpin, gamma, 28 ohm with 75 ohm quarter-wave lines), cross-Yagis for circular polarisation and xnec2c modeling notes with a sample NEC deck. These are starting points: model and measure your build.
- **Software docs:**
  - Hamlib `rigctld`/`rigctl`/`rotctld`/`rotctl` man pages (GPL)
  - Gpredict rig notes for the IC-9700, IC-9100, IC-910 and FT-847, plus its time-keeping note (GPL)
  - the KrakenSDR DoA software README (GPL-3.0)
  - the xnec2c README (GPL) and the dump1090-fa ADS-B decoder README (GPL-2.0+)
- **Tutorials and background:**
  - PySDR chapters on beamforming/DOA, the Phaser (CN0566) phased array and PlutoSDR (CC BY-NC-SA 4.0: free to keep and share, not for commercial use)
  - Wikipedia (CC BY-SA 4.0) on amateur satellites, TLEs, SGP4, Doppler, az/el coordinates, phased arrays, beamforming, beam steering, monopulse, FMCW and pulse-Doppler radar, radar trackers, alpha-beta and Kalman filters, handover, direction finding, the Yagi-Uda antenna, antenna gain, front-to-back ratio, baluns, folded dipoles, antenna arrays, radiation patterns, NEC, ADS-B, tropospheric propagation, radio horizon and amateur radio contests
- **Left out on purpose** (no open licence):
  - the AMSAT status and frequency pages
  - JE9PEL's satellite list
  - the KrakenSDR wiki and manuals
  - the Analog Devices wiki
  - published DK7ZB, DL6WU and Cushcraft element tables (copyrighted). Ember's own NEC-modeled designs follow the same long-Yagi spacing method instead.
  - AirScout, which is only mentioned by name

**Radar and DF options for drone fox hunts and radar-cued Yagi pointing** (prices late 2026; ranges are estimates scaled from TI/D3 figures):

| Option | Small drone | Aircraft | FoV | Angle resolution | Cost | Tiling / sync | Software |
|---|---|---|---|---|---|---|---|
| **ADS-B** (RTL-SDR + dump1090-fa/readsb) | – | 200-400 km | all-round | exact position | $30-60 | merge many receivers | open source, mature |
| **KrakenSDR** (5-ch coherent RF DF) | the fox **transmitter** at km range | – | 360° | a few degrees | $749 + antennas | coherent per unit; triangulate | open source, Raspberry Pi |
| TI IWR1843BOOST | ~15-40 m | ~200-300 m | ±60° / ±15° | 15° / 58° | ~$299 | independent; HW frame trigger | SDK 3.x, Radar Toolbox |
| D3 RS-6843 24-patch | **~75-80 m** (measured) | ~150 m+ | ~20° beam | none (staring beam) | quote | independent | TI SDK + D3 |
| TI IWR6843AOPEVM | ~15-25 m | ~130 m | ±60° / ±60° | 29° / 29° | ~$175-210 | independent | SDK 3.x, 3D tracking |
| TI IWR6843ISK | ~30-45 m | ~175-310 m | ±60° / ±20° | 15° / 58° | ~$243 | independent | same as AOP |
| TI AWR2944EVM | ~40-55 m | ~250 m | ±80° az | ~9.5° az | ~$549 | independent | MCU+ SDK (more work) |
| TI 4-chip cascade (MMWCAS) | ~50-70 m | 350 m+ | ±70° / ±30° | 1.4° az | $1,300-6,800 + DSP board | coherent LO | heavy (Studio/MATLAB) |
| Infineon BGT60TR13C / Acconeer XE121 | ~5-10 m | – | 60-90° | coarse / none | ~$100-230 | independent | vendor SDKs |

**Recommendation:**
1. **Aircraft scatter:** use **ADS-B**, not radar. It is 100× the reach, passive and about $40.
2. **Drone fox hunts:** use **KrakenSDR** direction finding for the transmitter, plus **one narrow-beam radar on the boom** for the last 50-80 m. The D3 RS-6843 24-patch is the best of the three picks for that.
3. **Wide-view radar cue:** the **IWR1843BOOST** is the best of the three. The **IWR6843ISK** is a better 60 GHz buy than the AOPEVM unless you need ±60° elevation. Skip the cascade, BGT60 and Acconeer for this job.

Refresh while online on the P1:
- `.venv/bin/python scripts/fetch_radio_kb.py --only amsat` updates TLEs and SatNOGS. Do it weekly before satellite work.
- `.venv/bin/python scripts/fetch_radio_kb.py` updates everything.
- `--rebuild` only re-indexes the saved files, offline.

## 10. Code, build and flash (build hosts)

A **build host** compiles and flashes boards and slices 3D models. Set one up with `install-buildhost.sh` (section 2, step 6). Everything is installed at user level, pinned and checksum-verified:

| Tool | Version |
|---|---|
| PlatformIO | 6.2.0 |
| esptool | 5.7.0 |
| arduino-cli | 1.6.0 (ESP32 core and LoRa libraries) |
| OrcaSlicer | 2.5.2 |
| ElegooSlicer | |
| Centauri Carbon 2 profiles | 55 profiles |
| CHIRP | `a477ca9` |

The tools are installed in `~/.local/share/ember/` and `~/.local/opt/`, with links in `~/.local/bin/`. Offline: `./coldboot.sh install --build-host --cache /media/matt/USB/coldboot-cache` (add `--radio` or `--build` for one side only).

Then ask in chat, for example "build ~/lora-sender for the ESP32 on the build host and flash it". Compiling runs straight away; flashing waits for **Run**.

You don't have to use these pinned tools. Ember checks the host's PATH over SSH and uses what's already there: Los Gatos's own PlatformIO 6.2.0 with espressif32 7.1.3 works as it is. `arduino-cli` must be on PATH (Arduino IDE 2's bundled copy usually isn't), and Windows hosts need OpenSSH Server. Project-specific toolchains for offline use are in section 13.

### Code tab

**Code** in the left sidebar writes code on the P1 while you are offline. A small model is a poor autonomous coding agent, so Ember uses the same planner / worker split as `goose-lw`: the planner writes a short plan, you approve it, and the worker fills in one step at a time. Ember itself applies the edit or runs the command. The model never runs a tool on its own.

Set these once. An admin can set them in **Code → Project folder and models**. The same values can live in `~/.config/ember/ember.env` (restart Ember after editing that file). A value saved in Code wins over the environment.

| Setting | What to put | Environment name |
|---|---|---|
| Folder of projects | A folder whose immediate subfolders are git checkouts, for example `/home/matt/repos` | `EMBER_REPOS_ROOT` |
| Git remote | The remote name that pushes to the Mint CI server, where Jenkins builds. Usually `origin` | `EMBER_GIT_REMOTE` |
| Planner model | The model that writes the plan. `qwen3.5-9b-4k` in the shipped settings; the default chat model when it is not set | `EMBER_PLANNER_MODEL` |
| Worker model | The small model that fills in each step. Default `qwen3.5:4b`, which got 4 of 4 test edits right on the P1 (`qwen2.5-coder:7b` got 1, `llama3.2-4k` none) | `EMBER_WORKER_MODEL` |

How to use it:

1. Open **Code**. Pick the project. Leave the branch as it is, or pick another branch that already exists on the P1. Ember will not switch branches later, and it will not switch at all if the project already has unsaved changes.
2. Type what you want in plain words. Click **Make a plan**.
3. Read the numbered steps. Click **Approve the plan**, **Change the plan**, or **Stop**. If the model cannot make a plan, the box tells you, and you can type the steps yourself. Use lines like `1. edit src/main.py — what to change` or `2. run — pytest -q`.
4. For each step, read the change. Click **Apply this change** or **Run this command**. If the step needs your OK, the screen says why. Risky steps use the same Command running switch as chat: turn it on under Users & admin, and the account needs **Run commands**.
5. If a step fails, read the error and click **Ask for a fix**. Ember asks the planner for one fix and waits for **Use this fix**.
6. When the steps are done, read the summary, edit the save message if you want, and click **Commit and send to Jenkins**. Ember commits as the name and email chosen under Account (yours, or another account) and pushes that one branch to the remote the checkout already has. It does not change git's saved name or email, and it does not force-push.

Plans, approvals, applies and pushes are written to the audit log. Earlier jobs are listed at the bottom of Code.

## 11. 3D printer: ELEGOO Centauri Carbon 2

- **How Ember talks to it:**
  - commands go over MQTT on port 1883 (user `elegoo`, password = your access code, or `123456` if none is set)
  - the printer is found by UDP discovery on port 52700
  - files are sent with HTTP PUT to `/upload`

  This was worked out from ELEGOO's open-source slicer and community tools. ELEGOO doesn't publish an official API.
- **Needs:** LAN-only mode turned on at the printer, and the printer target set up (section 2, step 7). Only private home-network addresses are accepted.
- **Workshop → Printer & slicing:**
  - **Status** and **Pause** run straight away.
  - **Resume**, **Cancel**, **Send to printer** and **Start print** always ask first. Check the bed is clear and the right filament is loaded.
  - **Slice** runs OrcaSlicer on the build host with the CC2 profile. Defaults: `0.20mm Standard @Elegoo CC2 0.4 nozzle`, `Elegoo PLA @ECC2`; 0.4/0.2/0.6/0.8 nozzles are supported. The G-code then goes from the build host to the printer.
- In chat, the model can ask for status or pause, or propose start or cancel; those always need your OK.

## 12. Parts library

An offline library of printable parts and repair guides on the P1, in `~/.local/share/ember/parts/`. Every part records its name, category, source link, license, author, tags and print notes. Search it in Workshop → Parts library, or pick **Parts library** in a chat. **Slice for CC2** sends a part to the build host and slices it.

**What's in it now:** 200 parts (966 MB) and 214 iFixit repair guides.

| Category | Parts | Examples |
|---|---|---|
| Antenna parts | 30 | Yagi, Moxon and QFH parts, dipole center (SO-239), end insulator, coax strain relief, mast clamps, element holders, SMA/BNC/SO-239 mounts, magnetic-loop tuners |
| Plumbing fittings | 16 | pipe fittings and valves, hose adapters and barbs, 1/4" drip fittings and stakes, drain and Y-valves, pipe clamps |
| Radio mounts | 8 | HT holders (UV-5R/BF-F8+, UV-9R Plus, AT-D868UV), IC-7300 go-kit, mic hanger, desk tilt wedge, QCX case |
| ESP32 / LoRa cases | 32 | DevKit, Heltec, TTGO LoRa32, T-Beam, Wemos D1 mini, Meshtastic and sensor/solar node cases |
| Cable management | 8 | clips, cable box, cable ties, strain relief |
| Solar and battery | 16 | 18650 holders, battery boxes, solar panel brackets |
| Tools | 17 | clamps, wrench, jigs, Gridfinity storage |
| Household repair | 23 | knobs, hooks, spacers, replacement parts |
| CoreXY printer parts | 49 | Voron 2.4, Voron 0 and Voron Tap parts |
| Off-grid | 1 | hose barb reducer |

- **Licenses:** only open ones (CC0, CC-BY/SA/NC, GPL, MIT, BSD, Apache, CERN-OHL, MPL, public domain). Anything without a clear license is refused.
  - For GitHub repos, the license in `coldboot/parts-seed.json` must match the repo's own LICENSE file.
  - Repos with mixed licenses need a hand-checked entry.
  - Folders with their own license are left out.
- **Duplicates:** identical files are stored once (SHA-256).
- **Repair guides** are from iFixit under CC BY-NC-SA 3.0, with authors credited.
- 23 designs were made by Ember in OpenSCAD and are public domain, in `coldboot/parts-scad/`. Radio and board sizes in those are typical, so measure yours before printing.

**Add more** (on the P1, in `~/ember`):
```bash
.venv/bin/python scripts/parts_import.py add-file part.stl --name "Antenna clip" --category antenna-radio \
    --license CC-BY-4.0 --source https://example.org/thing --author someone --tags "clip mast"
.venv/bin/python scripts/parts_import.py add-url https://example.org/part.stl --name ... --category ... --license ...
.venv/bin/python scripts/parts_import.py list antenna      # search
.venv/bin/python scripts/parts_import.py stats
.venv/bin/python scripts/parts_import.py remove 42         # delete part #42
.venv/bin/python scripts/parts_import.py seed --max-gb 3   # re-run the seed list (adds only what's new)
```
Categories: `antenna-radio`, `radio-mounts`, `plumbing`, `electronics-enclosure`, `cable-management`, `solar-battery`, `tools`, `household`, `off-grid`, `printer-parts`, `corexy`, `storage`, `other`.

For Printables or Thingiverse, download the file yourself and copy the license shown on the page into `--license`. Ember doesn't scrape those sites; Thingiverse's API needs a registered app and Printables has no public API. To grow the seed, add GitHub repos (with `license`) to `coldboot/parts-seed.json`. The `--max-gb` cap covers the whole library (default 3 GB).

## 13. Off-grid project work

The goal: keep working on Outpost and the other `wescom-matt` projects with no internet. It's slower, but it works.

**Projects view** (Workshop → **Projects**) lists the 13 projects: repo, build host and folder, backup host, board, PlatformIO env, serial port and the build/test/flash commands. Click **Ask Ember: <command>** to put a command in the chat. Ember runs it on that host through the normal approval flow (building runs straight away, flashing waits for **Run**). Admins can edit the list as JSON (it's saved in `~/.local/share/ember/projects.json`). The chat agent also gets this list, so "build Outpost" knows where and how.

| Project | Build host (backup) | Notes |
|---|---|---|
| Outpost | Los Gatos `C:\Users\Matt\Documents\Outpost` (Mint `~/projects/Outpost`) | Heltec V3, env `heltec_v3_arduino3` (ship), `heltec_v3` (legacy), `native` tests |
| Outpost 2.0 (Heltec V4) | planned | Heltec V4-R8, see below |
| FEW, Face-AI, ember, CamWall, BlackCat, bcfc-workspace, SystemScrape, rebuild-kit-builder, NomadHardware, FEW-Jenkins, wescom | see the Projects view | Python, .NET, Flutter, etc. |

**Repo mirrors.** All 12 repos are bare mirrors in `~/git/NAME.git` on the P1, with issues and pull requests saved as JSON in `~/git/issues/`. Refresh them while online with `scripts\windows\mirror-repos.ps1` on Los Gatos (uses its GitHub login, copies bundles to the P1 and runs `scripts/import-mirrors.sh`). Refreshing never overwrites offline work: a branch that changed on both sides is skipped with a warning. The USB cache also holds a `git bundle` of every repo (`repos/`), and `./coldboot.sh install --cache DIR` imports them.

**Offline git workflow**
```bash
git remote add p1 matt@192.168.1.177:git/Outpost.git    # once, on each computer (los-gatos-user-steps.ps1 does it on Los Gatos)
git pull p1 main    # get work from the P1
git push p1 main    # share work through the P1 instead of GitHub
git clone /media/matt/USB/coldboot-cache/repos/Outpost.bundle Outpost   # no P1? clone from the USB
```
Back online, push the mirrors to GitHub: on Los Gatos `cd` into each clone and `git push origin main`, or on the P1 run `bash scripts/p1-github-key.sh` once (add the printed key at github.com/settings/keys), then `bash scripts/sync-mirrors.sh push`. `sync-mirrors.sh fetch` pulls GitHub changes into the mirrors. Neither one force-pushes.

**Using tools already on a host.** Ember doesn't need its own toolchain on a build host. It runs commands over SSH, so whatever is on that host's PATH works:
- Los Gatos already has PlatformIO 6.2.0 with espressif32 7.1.3 and the Outpost packages; they work as they are.
- `arduino-cli` must be on PATH. The copy bundled inside Arduino IDE 2 usually isn't.
- Windows hosts need **OpenSSH Server** (`scripts\windows\los-gatos-admin-steps.ps1`) before Ember can reach them.

**Offline caches** (in the USB cache, `./coldboot.sh cache DIR`; `--skip-projects` leaves them out, `--only-projects` makes only them):

| Cache folder | What | How to use offline |
|---|---|---|
| `buildhost/pio-envs/<core>/` | PlatformIO cores pinned to Outpost: `pioarduino-55.03.312-…` (Arduino-ESP32 3.3.12, ship env and Outpost 2.0), `espressif32@7.1.3` (legacy env), `native` | `install-buildhost.sh --cache DIR` copies them to `~/.platformio-envs/` and fixes their paths. Then `PLATFORMIO_CORE_DIR=~/.platformio-envs/<core> pio run -e <env>` |
| `projects/<name>/libdeps/` | Exact library versions (RadioLib 7.8.1, ArduinoJson 7.4.3, NimBLE, Adafruit SSD1306/GFX/BusIO) | copy to the project's `.pio/libdeps/` |
| `projects/wheels/{linux,windows}/` | Python 3.12 wheels for FEW, Face-AI and ember | `pip install --no-index --find-links DIR -r requirements.txt` |
| `projects/npm-cache/` + `projects/node/` | FEW frontend packages (Linux and Windows) and Node 24.19.0 | `npm ci --offline --cache DIR` |
| `projects/nuget.tar.gz` | 74 NuGet packages for the 7 .NET solutions | extract, then `dotnet restore --source DIR` |
| `dev-kb/` | Developer reference (below) | copied to `~/.local/share/ember/dev-kb/` |
| `projects/MANIFEST.json` | What was cached, versions and any problems | |

**Developer reference library.** Pick **Developer reference** in the chat. About 160 MB, 27 freely available sources, each recorded with its URL, date and checksum in `~/.local/share/ember/dev-kb/SOURCES.json`:
- ESP32-S3 datasheet and technical reference manual, ESP-IDF 4.4 and 5.5 docs, Arduino-ESP32 2.x and 3.x docs, RadioLib 7.8.1 headers
- LoRaWAN 1.0.4 and regional parameters (RP002 1.0.3; 1.0.4 is behind a sign-up form), SX1262 datasheet
- Heltec V3/V3.2 datasheets, schematic and pinout; **Heltec V4-R8** and V4 datasheets, V4-R8 schematic and pinout
- **Packet radio:** AX.25 2.2 spec (TAPR), KISS, APRS 1.0.1 spec, Direwolf docs, Linux AX.25 HOWTO and ax25 tools man pages, ITU X.25 recommendation, background pages on X.25 and AX.25

Build or refresh it online: `.venv/bin/python scripts/fetch_dev_kb.py [--rebuild]`. Add `--with-api-docs` for the Flutter API docs (about 100 MB more). The .NET API docs aren't included.

**Outpost 2.0 (Heltec WiFi LoRa 32 V4-R8).** Checked against Heltec's datasheet and wiki: ESP32-S3R8 (8 MB octal PSRAM), 16 MB flash, SX1262 LoRa radio with a 28 dBm front end (model HTIT-WBR8H). Radio pins are the same as the V3 (NSS 8, SCK 9, MOSI 10, MISO 11, RST 12, BUSY 13, DIO1 14). The R8 changes: LED 46, Vext 40, GNSS power 42, PA control 5, FEM enable 2, FEM power 7.
- **Gap:** there is no official PlatformIO board for the V4. Arduino-ESP32 3.3.12 has a `heltec_wifi_lora_32_V4` variant, but it matches the R2 board (other PSRAM, LED and Vext pins).
- So Ember ships a starter project in `coldboot/outpost2-template/`: a custom board file, an R8 pin variant and `platformio.ini` env `heltec_v4r8` on the same toolchain as Outpost (pioarduino 55.03.312). `src/main.cpp` is a bring-up check: PSRAM size, radio start at 915 MHz, LED blink. It doesn't transmit.
- It builds online and offline from the cache. It has **not been tested on a real board** yet. Check the front-end pins against the board before you transmit.

**What doesn't work offline**
- No pull requests, issues, GitHub Actions or cloud agents. You can read saved issues and PRs in `~/git/issues/`.
- iOS builds need a Mac.
- BlackCat and Face-AI features that call online AI services won't work.
- The local models are slower and weaker than online ones. Use short steps and check their code.
- Outpost's legacy `heltec_v3` env fails to compile on `main` (the code uses the Arduino 3 `softAPConfig`); that is a code issue, not the cache. Use `heltec_v3_arduino3`.

**Hand-run steps (once, while online)**
1. Los Gatos, PowerShell as admin: `scripts\windows\los-gatos-admin-steps.ps1` (OpenSSH Server on the private network only, CMake, g++, Inno Setup check). Optional `-EmberPublicKey "ssh-ed25519 ..."`.
2. Los Gatos, normal PowerShell: `scripts\windows\los-gatos-user-steps.ps1` (clones BlackCat, bcfc-workspace and rebuild-kit-builder, fetches all, adds the `p1` remote, runs one online `flutter build apk` for Outpost's app so Gradle's cache is filled).
3. Los Gatos: `scripts\windows\mirror-repos.ps1` and `scripts\windows\nuget-offline.ps1` whenever you want fresh copies.
4. Optional, P1: `bash scripts/p1-github-key.sh`, so the P1 can sync mirrors with GitHub itself.
5. Mint and Zorin: `sudo apt install build-essential cmake` for Outpost's native tests.
6. Refresh the USB: `./coldboot.sh cache /media/matt/USB/coldboot-cache`.

## 14. Small-model helpers

The local models have a small memory. Since 0.24.0 every model gets a context of 16K automatically: about 16,000 tokens (roughly 57,000 characters) for the whole turn, whatever size its name or its own setting says. A model that sets 12K or more for itself keeps that. **Context** under the chat box picks another size for one chat. Ember packs the memory carefully so project work goes well.

**Pick a project** in the chat box (the **Project** list). Ember then adds the project's notes and the most relevant code to each turn. Turn on **Small steps** (needs **Commands**) for bigger jobs.

| Helper | What it does |
|---|---|
| **Context budget** | Splits the model's memory per turn: 4k = system 25%, notes 8%, code/references 20%, history 22%, reply 25%; bigger sizes give code and history more room. The line under the chat box shows what this turn used, for example `Context ~2.9k / 4.1k tokens: sys 900 · notes 310 · code/refs 780 · history 870 · reply 1.0k · code: main.cpp:120`. |
| **Code index** | Splits each project's source (C/C++/Arduino, Python, Dart, C#, JS/TS) into function-sized chunks, embeds them with `nomic-embed-text` and pulls the best 3-5 chunks that fit the budget into each turn. It reads the repo mirror in `~/git` (offline; may lag work not yet pushed from the build host), skips generated code, and re-indexes changed files in the background when the mirror's HEAD changes. Outpost: 133 files, ~800 chunks. **Re-index code** in Workshop → Projects forces it. |
| **Project notes** | A short summary per project (purpose, board, pins, commands, key decisions), loaded first. Auto-drafted from the Projects entry and the repo (README, `platformio.ini`, pin `#define`s) with no model call; edit and save it in Workshop → Projects → Project notes (admin). The agent can propose changes with `update_notes`; you see the diff and confirm. The last 5 versions are kept. |
| **Small steps** | The model first plans the task as up to 6 tiny steps. Each step then runs with a fresh, minimal context: notes + code for that step + the step + one line per finished step. The plan shows in the reply and each step is ticked off as it finishes. Risky actions still stop for **Run**. |
| **Task scratchpad** | Each chat keeps a short goal, plan, open question, decisions and files/commands already done. It is pinned at the top of the system context (about 800 characters) so a later "yes" still continues the same task. |
| **Rolling summary** | When a chat's history no longer fits, older turns are compressed into a short summary (one extra model call) and the last 4 messages stay word for word. The summary keeps the active task, and the last user and assistant turns stay verbatim. You see a notice when it happens. |
| **Trimmed build errors** | When a command fails with long output, the model gets only the first real errors (PlatformIO/gcc, CMake, Flutter/Dart, dotnet, Python tracebacks) plus the source lines around them from the mirror, about 1 KB instead of 8 KB. The full output is still in the action card. |
| **Edit by diff** | `edit_file` takes small SEARCH/REPLACE blocks or a unified diff. Ember reads the file, applies the edit, checks it (every block must match once, braces stay balanced, Python must still parse), shows the diff, asks, then writes it and keeps `FILE.bak-ember`. `write_file` is now only for new files. |

**Bigger texts.** When 16K runs out (big files, long error logs), pick a bigger **Context**. If a reply stops because the chat filled the memory, Ember says that, and not that the reply was too long.

**Speed sample** (Workshop → **Models**; measured on the P1, Quadro T1000 4 GB, 2026-11-25; only about a third of the 9B model fits on the GPU, so most of it runs on the CPU; actual speed varies):

| Model | Writing speed | First word, short prompt | First word, full memory | Reading speed | On GPU |
|---|---|---|---|---|---|
| qwen3.5-9b-4k | 4.6 tok/s | 6.6 s (cold start) | 50 s (3,300 tokens) | ~66 tok/s | 1.97 GB (33%) |
| qwen3.5-9b-8k | 4.4 tok/s (4.0 when full) | 6.7 s (cold start) | 102 s (6,500 tokens) | ~64 tok/s | 1.88 GB (31%) |

These two rows are from before 0.24.0, each at the size in its name. At the same prompt size both are equally fast; a fuller context only means more to read. Admins can click **Re-run benchmark** (about 10 minutes; it briefly unloads other models) to store fresh numbers for this machine in `~/.local/share/ember/model-bench.json`. You can also run `.venv/bin/python -m ember.bench` on the P1.

## 15. Security model

- **Offline:** Ember only talks to Ollama, Qdrant and Kiwix on `127.0.0.1`. Commands use the computers you add. Investigate can also SSH to a host you name in the chat, after you approve the command.
- **Passwords:** stored as argon2id hashes. A login locks for 5 minutes after 5 failures. Security answers are hashed the same way. Password and username recovery allows 5 tries per 15 minutes.
- **Accounts:** sign-up needs a one-time invite code unless an admin turns that off. A new account is not an admin. Commits pass the chosen name and email on that git command only. This version stores no GitHub tokens.
- **Sessions:** random tokens, kept only as hashes. Cookies are HttpOnly, SameSite=Strict and Secure, and last 7 days.
- **Web:** an `X-Ember: 1` header is required on every change, which blocks cross-site tricks. There's a strict content security policy with no outside scripts.
- **Saved logins** (SSH keys, passwords, printer access codes) are encrypted with `~/.config/ember/secret.key`, which is kept outside the database. A copied database alone reveals nothing.
- **Commands** run through argument lists (never `shell=True`) and are gated by the master switch, the user's permission, the risk checks and Confirm cards, with timeouts and output limits. SSH host keys are trusted on first use, and a changed key is refused.
- **Service:** runs as your user (`systemd --user`) with a private file mask. `NoNewPrivileges` is off so an approved Investigate `sudo -S` can run. The process is still not root.
- **Investigate passwords** typed in a chat are kept in memory for that chat only. They are not written to the database, the log, or disk, and they are removed from the stored transcript. The first offer in a chat is refused.
- **No secrets in the repo.** Coding rules are in `.cursor/rules/` (NASA Power of 10, SEI CERT, Bandit). `scripts/lint.sh` and `tests/test_rules.py` check them.
- **Limits:** 50 accounts, 5,000 chats per login, 200 undo steps per record. Every text check has a limit, so one odd message can't hold up the server.
- **Known exceptions to the rules** (kept in the risk register on the project board): open sign-up on the home LAN if an admin turns invite codes off, and in the K3s test copies (RISK-026), and Ollama and Qdrant reachable from the LAN (RISK-002).

### Finding something in a long text

Paste the text, or attach a text file with the picture button, and ask. If it doesn't fit, Ember offers a context that does. A text may fill about half the context: roughly 63,000 characters at 32K, 126,000 at 64K, 252,000 at 128K.

Each model below was given a log that filled the context, with one fact hidden near the start, middle and end (P1, December 2026):

| Model | Context | Wait for the first word | Facts found |
| --- | --- | --- | --- |
| `qwen3.5:2b` | 32K | 2 min | 3 of 3 |
| `qwen3.5:2b` | 64K | 5 min | 3 of 3 |
| `qwen3.5:2b` | 128K | 16 min | 3 of 3 |
| `qwen3.5:4b` | 32K | 5 min | 3 of 3 |
| `qwen3.5:4b` | 64K | 13 min | 3 of 3 |
| `qwen3.5:4b` | 128K | 40 min | 3 of 3 |
| `qwen3.5:9b` | 32K | 8 min | 3 of 3 |
| `qwen3.5:9b` | 64K | 20 min | 3 of 3 |
| `llama3.2:1b` | 32K | 2 min | 3 of 3 |
| `llama3.2:1b` | 64K | 6 min | 1 of 3 |
| `llama3.2` | 32K | 6 min | 3 of 3 |
| `llama3.2` | 64K | 21 min | 3 of 3 |
| `llama3.1:8b` | 32K | 10 min | 3 of 3 |
| `qwen2.5-coder:7b` | 32K | 11 min | 3 of 3 |

Use **`qwen3.5:2b`** for this. Sizes on offer follow these results: 128K up to 4.5B, 64K up to 10B, and 32K for the 26B model and for models under 1.5B, which accept more but miss things in it. The text stays in the chat for more questions until the chat outgrows the context; then Ember shortens it and says so. A reply about a long text stops at about 1,500 tokens and says so. A small model can also misread a text, so check anything important against the original.

### Big models and long waits

**Context** next to the model goes up to 32K on the biggest model. On the P1, `gemma4:26b` reads about 40 tokens and writes about 3 tokens a second, so a full 32K context takes over ten minutes before the first word. Ember shows an estimate first, and nobody else can get an answer until it is done.

- **Time limits** (`ember/patience.py`): normally 5 minutes of silence and 10 minutes for a turn. For a model over 10B, or when reading a full context would take over 2.5 minutes, the limit is three times that estimate plus loading time, at most 1 hour of silence and 3 hours for a turn.
- **Watchdog:** during an answer Ember checks every 20 seconds that Ollama is there. After 6 misses in a row it ends the reply and says why.
- **Leaving is fine:** the answer is saved when it finishes. **Stop** works at any moment.

### How the Nomad library is searched

Nomad's own index (Qdrant) covers about a third of the books. Ember adds the rest, without changing Nomad:

1. **Qdrant**, by meaning, as before.
2. **Kiwix word search** for every English book that has fewer than 200 passages in Qdrant. A book that Nomad indexes later moves over by itself.
3. **The PDF packs** (medicine, water, disaster, food, knots, military medicine). Neither Nomad nor Kiwix can search inside these, so Ember keeps its own small index in `~/.local/share/ember/library/packs.db` (about 50 MB, 117 books). It builds itself shortly after the first start and again each month; `ember index-packs` does it now. Scanned books with no text, such as the Special Forces medical handbook, cannot be read.

All results are scored by the same embedding model and ranked together. This takes about 4 seconds. If Kiwix is down, Ember answers from Qdrant alone. `EMBER_KIWIX_URL` changes the address.

### Adding manuals to the library

Ember can find a document, check it, add it to Nomad and prove that a search finds it. Ask in plain words ("find the manual for the MFJ-993B and add it to Nomad", "add the manuals on the USB stick"), or run it on the P1:

| Command | What it does |
|---|---|
| `ember library find MAKER MODEL` | Looks in the library, on a USB stick, in Downloads, and on archive.org |
| `ember library add ADDRESS-OR-PATH --name NAME --topic TOPIC` | Checks one document and adds it. `--whole` joins a manual spread over several web pages |
| `ember library add-folder [FOLDER]` | Adds every document in a folder; with no folder, the USB stick that is plugged in |
| `ember library status` | How far the indexing is, and what failed |

Looking is free; adding waits for a click. Web pages and text files are turned into plain PDFs that Nomad can index (`ember/textpdf.py`). Nomad reads a scan of up to about four pages; of a longer one it keeps a single passage and still calls it indexed, so Ember says so. A document that never names the model it is meant for, a scan with no text, and a copy of one already there are all reported. Downloads come from the public internet only, never from an address in the house (`ember/webget.py`). With no internet, files from a USB stick work the same. Files are kept in `~/nomad-manuals/TOPIC/` and their sources in `SOURCES.md` there. `EMBER_NOMAD_URL` and `EMBER_SHELF_DIR` change the two places.

How to do the job is written down for the model in `ember/skills/add-manuals.md` and read only when a question calls for it (`ember/skills.py`). Your own sheets go in `~/.local/share/ember/skills/`, in the same form; Ember's code does not change.

### Talking to a device on a serial port

Ember can talk to a radio, scanner or meter that is plugged into any computer it has a login for, with no internet. Ask in plain words ("the bcd996xt scanner is plugged into Los Gatos; what is it tuned to?"), or run it on the P1:

| Command | What it does |
|---|---|
| `ember device ports --on COMPUTER` | The USB serial ports, and the name each one gives itself |
| `ember device find MODEL --on COMPUTER` | Finds the port and the speed, and has the device say which model it is |
| `ember device ask MODEL COMMAND … --on COMPUTER` | Asks it something. Only commands that read |
| `ember device commands MODEL [WORD]` | The commands in its manual: what they do, and which only read |
| `ember device send MODEL COMMAND --on COMPUTER` | Sends a command that may change something. Always waits for Approve |

No device is built in. Ember reads the command manual in the offline library (`ember/devmanual.py`): the codes, the speeds, and the names of the parts of an answer. A command counts as reading only when the manual says "Get" or "Read" about it and nothing about setting, clearing, starting or sending. Before anything else the device has to answer with the wanted model. A port whose own ID names another device is never opened, and with several unnamed cables Ember waits for Approve before it tries them. The talk itself is a short PowerShell or Python script with nothing to install (`ember/devtalk.py`). `find` also shows what the device is doing at that moment. A refusal such as "NG" is explained in the manual's words and never passed on as a value, and a number or command in the reply that the device or its manual never gave is named under it (`ember/devchat.py`). Where a device was found is kept in `devices.json` in Ember's data folder.

What works now: devices with text commands and a command list like Uniden's or GQ's. Kenwood and Yaesu tables are not read yet, and Icom's CI-V is not text, so those radios are not reached this way. The how-to for the model is `ember/skills/talk-to-device.md`.

### Field cards and shop cards

For 12 emergencies Ember shows checked steps itself, before the model starts (`ember/fieldcare.py`), and tells the model to add to them, not repeat or contradict them. `ember/shopcards.py` does the same for soldering, finding a shorted capacitor, a dead power supply, removing a chip and the Nissan 3.5 V6 water pump. In testing, every model up to 9B got an amount or a step wrong when it added to a card, so with those the card stands alone. Likely follow-ups (honey for sugar, a bleach label with no strength, how long a tourniquet stays on, bolt torque) have checked answers of their own. Other follow-ups go to the model, with the card and an order to keep to it, and the reply starts by saying it is not checked. Each card names its sources and mentions getting help once. To change a card, edit its text, check it against the source, and run `tests/test_fieldcare.py`.

### Guardrails that work for any subject

These are plain code, not instructions to the model, so they hold for every model:

- **Follow-ups are looked up in context.** "And how often?" is searched together with the question it follows. A new subject is searched by itself.
- **Texts written from scratch** (contracts, letters, constitutions, scripts) skip the library: its pages only slowed them down and pulled them off the subject.
- **Pages are labeled as other people's.** The model is told that cars, boards and readings in a passage are not yours, and to skip passages about a different situation.
- **Answers from library pages use the accurate setting** (low temperature). Free writing keeps the model's own.
- **Commands are offered only for computer work**, in a project chat, or when the chat has just run something. The Commands switch still offers them always. They are not offered next to a card, or when Ember has already worked out the sum.
- **Follow-ups keep their figures.** "It is 240 volts" is worked out with the amps and feet from the message before, and the wire safety check uses them too.
- **Ember's own sums win.** If the answer leaves out the figure Ember calculated, Ember adds it at the end.
- **Rules for code and radios stay out of other subjects.** Small models were putting radio bands into garden advice.
- **Fallout pages wait until asked for.** Pages about a nuclear disaster rank lower unless the question mentions one.
- **The Survival button** (`ember/survival.py`) tells the model that no help is coming, and asks once more if it refuses.
  If it refuses again, the library answers. Questions about making weapons, explosives or poisons to hurt people get neither.
- **Dangerous mixes** (bleach and ammonia, lye, stills, home canning) always get a line saying what happens.
- **A refusal is not the end.** If a model answers a sick or hurt person with "I can't give medical advice", Ember adds what the library pages say.
- **Amounts are checked** (`ember/figures.py`). A torque, pressure, dose or chemical mix in a reply that is in none of the pages, notes and messages of that turn is named under the reply under "Check before you use". This says where a number came from, not whether it is right.

### Nightly backups

Ember backs itself up every night after 3 am, or as soon as it next runs if the computer was off. Each backup holds the database, chat pictures, radio images and notes. It is unpacked and checked before it counts, and the newest 14 are kept. Problems show under **Users & admin → Health**.

The backups are on the same disk as Ember, so copy one elsewhere now and then. The key for saved logins (`~/.config/ember/secret.key`) is left out on purpose; without it, saved SSH logins must be entered again.

To put one back:

```bash
systemctl --user stop ember
cd ~/ember && set -a && . ~/.config/ember/ember.env && set +a
.venv/bin/python -m ember restore ember-YYYYMMDD-HHMMSS.tar.gz   # what is there now is backed up first
systemctl --user start ember
```

## 16. ColdBoot

```bash
cd ~/ember
./coldboot.sh check                                  # PASS/WARN/FAIL for every part
./coldboot.sh install [--cache DIR] [--dry-run]      # rebuild whatever is missing (no sudo)
./coldboot.sh install --system                       # print + save the steps that need sudo
./coldboot.sh install --build-host [--cache DIR] [--radio|--build]   # radio/build host tools
./coldboot.sh backup [--out DIR]                     # Ember's data -> .tar.gz + checksums
./coldboot.sh restore ARCHIVE [--to DIR] [--dry-run] [--yes]
./coldboot.sh cache DIR [--skip-models] [--skip-buildtools] [--only-buildtools] [--skip-projects] [--only-projects] [--with-arduino-core] [--parts-gb N]
```

**install** runs as your normal user, never uses sudo and is safe to repeat. It saves any file it changes as `*.bak-coldboot-<date>`. It puts back:
- uv and Python 3.12
- Ollama (only if Nomad's isn't running)
- the models, including rebuilding the 4k models
- Goose and Open Interpreter, with their configs
- nomad-search
- Ember and its service
- CHIRP, the radio library and the parts library (from the cache)
- the project mirrors in `~/git` and the developer reference (from the cache; mirrors are only added to, never overwritten)

It checks Nomad and Qdrant read-only and never changes them. Steps that need sudo go into `~/coldboot-sudo-steps.sh` for you to read and run.

**backup** writes `ember-coldboot-<host>-<date>.tar.gz` (mode 600) and a `.sha256` file. It holds the database (users, chats, targets, encrypted logins, radio list, audit log), **the secret key**, settings, the TLS certificate, the Goose and Interpreter settings, project notes, the projects list and the model speed sample. Keep it offline; never email or upload it. Radio images, the parts library and the radio library are not in the backup. Copy `~/.local/share/ember/radios/` yourself if you want your radio backups saved too.

**restore** checks every checksum and refuses unsafe archives. It keeps replaced files as `*.pre-restore-<date>` and restarts Ember. `--to DIR` tests into a folder, and `--dry-run` only checks.

**cache** fills a USB disk for an offline rebuild, **about 28 GB** (about 20 GB with `--skip-projects`):

| Folder | Contents | Size |
|---|---|---|
| `models/` | AI models | ~10.2 GB |
| `ollama/` | Ollama 0.40.14 | ~1.5 GB |
| `goose/` | Goose 1.59.1 | ~0.35 GB |
| `python/` | uv, Python 3.12, Open Interpreter packages | ~0.2 GB |
| `ember-wheels/` | Ember's packages | ~0.03 GB |
| `buildtools/` | CHIRP, PlatformIO + ESP32 packages, esptool, arduino-cli, OrcaSlicer, ElegooSlicer, CC2 profiles | ~5.4 GB |
| `parts/` | Parts library (skipped if bigger than `--parts-gb`, default 3) | ~1 GB |
| `radio-kb/` | Radio reference library with the AMSAT pack | ~23 MB |
| `buildhost/pio-envs/` | Outpost's PlatformIO cores: pioarduino 55.03.312 (ship env, Outpost 2.0) ~5.5 GB, espressif32 7.1.3 (legacy env) ~2 GB | ~7.5 GB |
| `projects/` | Library versions, Python wheels, npm cache, Node, NuGet packages, MANIFEST.json | ~0.7 GB |
| `repos/` | `git bundle` of all 12 repos, plus issues and PRs | ~0.06 GB |
| `dev-kb/` | Developer reference library | ~0.16 GB |
| `arduino/` | Arduino ESP32 core, only with `--with-arduino-core` | ~9 GB |
| `ember.bundle`, `COLDBOOT.md`, `SHA256SUMS` | Repo copy, guide, checksums | small |

A 32 GB USB disk still fits (about 28 GB, so only ~2 GB spare); **a 64 GB disk is recommended**, and is required with `--with-arduino-core` (about 37 GB). Every download is pinned by SHA-256 in `coldboot/pins.txt` or hashed requirement files, and nothing is piped from `curl` into a shell. Full rebuild guide: [COLDBOOT.md](COLDBOOT.md).

## 17. Where things live

| What | Where (on the P1) |
|---|---|
| Code | `~/ember` (must be this path) |
| Settings (no secrets) | `~/.config/ember/ember.env` |
| Secret key (back it up!) | `~/.config/ember/secret.key` |
| TLS cert and key | `~/.config/ember/tls/` |
| Database | `~/.local/share/ember/ember.db` |
| Radio images | `~/.local/share/ember/radios/<id>/` |
| Radio library | `~/.local/share/ember/radio-kb/` (TLE files in `tle/`, sources in `SOURCES.json`) |
| Project notes | `~/.local/share/ember/notes/` (in the backup) |
| Code index | `~/.local/share/ember/code-index/` (rebuilt from the mirrors) |
| Model speed sample | `~/.local/share/ember/model-bench.json` (else the sample shipped in `ember/model_bench_sample.json`) |
| Parts library | `~/.local/share/ember/parts/` |
| Developer reference | `~/.local/share/ember/dev-kb/` (sources in `SOURCES.json`) |
| Projects list | `~/.local/share/ember/projects.json` (seed: `coldboot/projects-seed.json`) |
| Code tab folder, remote and models | saved in Ember's database (settings `code_repos_root`, `code_git_remote`, `code_planner_model`, `code_worker_model`), or the `EMBER_*` names in the table in section 10 |
| Repo mirrors | `~/git/NAME.git`, issues and PRs in `~/git/issues/` |
| NuGet packages | `~/offline/nuget.tar.gz` |
| CHIRP helper | `~/.local/share/ember/chirp-venv/` |
| Service | `~/.config/systemd/user/ember.service` |
| Nightly backups (newest 14) | `~/.local/share/ember/backups/` |
| ColdBoot backups (default) | `~/coldboot-backups/` |
| Sudo steps | `~/coldboot-sudo-steps.sh`, `~/ember-sudo-steps.sh`, `~/buildhost-sudo-steps.sh` (build hosts) |
| Goose config | `~/.config/goose/config.yaml` |
| Added manuals | `~/nomad-manuals/` (sources in `SOURCES.md`) |
| Your own skill sheets | `~/.local/share/ember/skills/` |
| Older rebuild kit | `~/agent-stack-backup/` |

On radio and build hosts: `~/.local/share/ember/` (chirp-venv, pio-venv, slicer profiles), `~/.local/opt/` (slicers), `~/.local/bin/` (links), `~/.platformio-envs/` (cached PlatformIO cores).

## 18. Troubleshooting

| Problem | What to do |
|---|---|
| Ember doesn't open | `ember status`, `ember logs`, then `ember restart`. Still broken: `./coldboot.sh install`. |
| Browser certificate warning | Expected (self-signed). Accept it once. |
| "Commands are off" in chat | Turn on the master switch, give the user **Run commands**, pick a target, use a model with tools. |
| SSH target fails **Test** | Check the IP, user and that the public key is in `authorized_keys` on that computer. "Host key changed": make sure it's really your computer, then **Reset key**. |
| "no radio host" / "no build host" | Add the role to a target and pick it in Workshop → Hosts. |
| No serial ports found | Plug in the cable. On Linux, run the build host sudo steps (`dialout` group) and log out and back in. Try `ls /dev/serial/by-id`. |
| CHIRP download fails | Check the radio is on, the volume is up, the cable is seated and the model is right. Cheap cables (fake Prolific chips) often fail; an FTDI or CH340 cable is more reliable. |
| "CHIRP helper not installed" on the P1 | `bash ~/ember/coldboot/buildhost/install-buildhost.sh --chirp-only` |
| Printer test/status fails | Printer on, LAN-only mode on, right IP and access code, same network. |
| Slicing fails | Run `install-buildhost.sh --build` on the build host and its sudo steps (the slicer needs `libwebkit2gtk-4.1-0`). |
| Parts search empty | `.venv/bin/python scripts/parts_import.py stats` on the P1; re-run `seed` while online, or `./coldboot.sh install --cache DIR`. |
| `./coldboot.sh check` shows FAIL | Read the FAIL line; most are fixed by `./coldboot.sh install`. More in [COLDBOOT.md](COLDBOOT.md). |
| Code chunks never show up | The project needs a mirror in `~/git` (section 13). Workshop → Projects shows "Code index: … chunks"; click **Re-index code**. Check `ember logs` for "code index". |
| The 9B model feels stuck | Reading a full 16K turn takes it about 3-4 minutes before the first word on the P1. Use `qwen3.5:4b`, or **Small steps** for long jobs. |
| Satellite frequencies or TLEs look old | `.venv/bin/python scripts/fetch_radio_kb.py --only amsat` while online. |
| Forgot the Ember password | On the sign-in page use **Forgot password** and the security question. Or on the P1: `ember reset-password matt`. |
| Projects view says "no mirror" | Run `scripts\windows\mirror-repos.ps1` on Los Gatos while online, or `bash scripts/import-mirrors.sh /media/matt/USB/coldboot-cache/repos` on the P1. |
| Developer reference empty | `.venv/bin/python scripts/fetch_dev_kb.py` on the P1 while online (needs `pdftotext`). |
| Offline `pio run` tries to download | Set `PLATFORMIO_CORE_DIR=~/.platformio-envs/<core>` to the core for that env (see `projects/MANIFEST.json`) and copy the cached `libdeps` into `.pio/libdeps/`. |
| Ember can't reach Los Gatos | Run `los-gatos-admin-steps.ps1` (OpenSSH Server), then add the target (section 5). |
| Code tab says the folder of projects is not set | An admin opens Code → Project folder and models and sets the folder, the Jenkins remote, and the two models (section 10). Or set `EMBER_REPOS_ROOT`, `EMBER_GIT_REMOTE`, `EMBER_PLANNER_MODEL` and `EMBER_WORKER_MODEL` in `~/.config/ember/ember.env` and restart. |

## 19. Honest limits

- **Radios:**
  - The AT-D868UV is not in CHIRP.
  - The TK-271 has no driver.
  - The IC-7300 is a read-only snapshot.
  - The UV-9R Plus is untested on your radio.
- **Printer:**
  - CC2 control is built from the open-source protocol and tested against a fake printer, not your printer yet.
  - It needs LAN-only mode.
  - The upload sends the access code over plain HTTP on your home network; the printer offers nothing better.
- **Parts library:**
  - No openly licensed spare parts made specifically for the CC2 were found.
  - ELEGOO's maintenance pages have no open license, so they aren't copied.
  - Radio mounts are few (8); GitHub has little for Baofeng and AnyTone.
- **Windows build hosts** install PlatformIO and CHIRP online only.
- **Other computers:** Ember can only reach them after you add them and their keys (section 5).
- **Tailscale** is not installed yet.
- **Off-grid project work:** no PRs, issues, Actions or cloud agents offline; iOS needs a Mac; online AI features in BlackCat and Face-AI won't work; the Outpost 2.0 board files are untested on hardware (section 13).
- **Small-model helpers:** the code index reads the mirror, not the build host, so unpushed work isn't in it; Small steps adds one planning call; summaries can drop detail. The speed numbers are one sample.
- **AMSAT pack:** TLEs go stale in days; SatNOGS status is community data. The phased-array and radar guides are reference notes; check Part 97 before transmitting.
- **The AI model** has a small memory (16K), so long jobs work best in short steps. Check anything safety-critical yourself.
- **Code tab:** the planner only sees a few short excerpts, and a step that the model cannot fill in stops and asks you. It does not guess. Sending to Jenkins needs a git name and email already set on the P1, and the remote you configured.

## 20. For developers

```bash
EMBER_DEV=1 ./install.sh
.venv/bin/python -m pytest -q
scripts/lint.sh            # every check below, plus shellcheck, ESLint, pip-audit and npm audit
.venv/bin/ruff check . && .venv/bin/mypy ember coldboot/cbmodels.py coldboot/projects_cache.py
.venv/bin/bandit -q -c pyproject.toml -r ember coldboot scripts
.venv/bin/shellcheck -x coldboot.sh install.sh bin/ember coldboot/buildhost/install-buildhost.sh scripts/*.sh
.venv/bin/pip-audit -r requirements.txt
.venv/bin/python scripts/make_preview.py ~/Desktop/ember-preview
```

**Layout**
- `ember/`: the app.
  - `app.py`: web routes
  - `routes_exec.py`: targets, credentials, audit
  - `routes_devices.py`: Workshop API
  - `agent.py`: the tool-calling chat
  - `classifier.py`: risk rules
  - `practice.py`, `practice_helper.py`: the practice run before files are deleted or changed
  - `runner.py`: local and SSH
  - `roles.py`
  - `radio.py`, `radio_helper.py`, `radio_kb.py`
  - `printer.py`
  - `parts.py`
  - `projects.py`, `dev_kb.py`
  - `budget.py`, `context.py` (context budget, rolling summary), `code_index.py`, `notes.py`, `build_errors.py`, `patching.py`, `bench.py`, `images.py` (chat photo validation and storage)
  - `accounts.py`, `routes_account.py`: sign-up, recovery, and per-account project and commit choices
  - `kb.py`, `library.py`, `kiwix.py`, `packs.py`: library search; `fieldcare.py`, `shopcards.py`: checked cards
  - `gate.py`, `pump.py`, `textcheck.py`: one reply at a time, cancel/timeouts, and message cleaning
  - `investigate.py`, `invest_classify.py`, `invest_run.py`, `credmem.py`, `model_labels.py`: Investigate mode and model picker labels
  - `hostpick.py`, `memory.py`, `toolparse.py`, `exec_cmd.py`, `routes_memory.py`: unified host routing, local memory, 9B tool-call recovery, password sudo
  - `codework.py`, `routes_code.py`: the Code tab (plan, one step, commit and push)
  - `static/`: the web page, including `workshop.js` and `code.js`
- `coldboot.sh` and `coldboot/` (pins, models, `buildhost/` installers, `parts-scad/`, `parts-seed.json`, `projects-seed.json`, `projects_cache.py`, `outpost2-template/`)
- `docs/amsat/`: Ember's satellite and phased-array guides (indexed into the radio library)
- `scripts/`: previews, radio (with AMSAT) and developer library fetch, parts import, mirror import/sync, `eval_smoke.py` (live prompt checks against local Ollama), `windows/` scripts for Los Gatos
- `tests/`
- `docs/RECOVERY-PLAN.md`

Requirements are pinned with hashes; regenerate them with `uv pip compile requirements.in --python-version 3.12 --generate-hashes -o requirements.txt`.

## 21. Version history

| Version | What changed |
|---|---|
| 0.1.0 | Offline chat: logins, history, model picker, Nomad knowledge base |
| 0.2.0 | Commands: targets, encrypted credentials, risk checks, confirm cards, audit log |
| 0.3.0 | ColdBoot: rebuild, check, backup/restore, offline cache |
| 0.3.1 | Full README and recovery plan |
| 0.4.0 | Workshop refocus: host roles, CHIRP radio programming, radio library, build hosts, CC2 printer and slicing, parts library (200 parts, 214 guides), fix mode |
| 0.5.0 | Off-grid project work: Projects view, repo mirrors and offline git, Outpost PlatformIO and package caches, developer reference (ESP32/LoRa, Heltec V4, AX.25/X.25), Outpost 2.0 (Heltec V4-R8) starter, general chat documented |
| 0.6.0 | Small-model helpers: context budget and indicator, code index, project notes, small-step mode, rolling summary, trimmed build errors, edit-by-diff; `qwen3.5-9b-8k` with a measured speed sample and Models page; AMSAT pack (satellites, TLEs, Doppler, rig/rotator control, phased arrays, radar tracking, handoff, radar/ADS-B-cued steering, aircraft scatter and contests, NEC-modeled 2 m/70 cm Yagis, mmWave radar cueing with `mmwave_cue.py` and a radar/DF comparison) |
| 0.7.0 | Code tab: pick a local git checkout, approve a short plan, apply one step at a time, then commit and push that branch to Jenkins. The dev deploy waits longer for a slow start and, if the rollout fails, prints `kubectl describe` and the pod logs. |
| 0.8.0 | Accounts: open sign-up, forgot password and forgot username, a one-screen setup for commit name and project checkboxes, and Code commits with that name on the git command only. |
| 0.9.0 | Investigate mode (this computer or any SSH host, approve each command, read-only until Allow changes, chat passwords kept in memory only) and model picker labels (size from Ollama plus a short label). Schema 6. |
| 0.10.0 | Context size read from the model and output limits scaled to it; precise sampling for tool work; curl, wget, awk, sed and program-running flags need a confirm unless plainly read-only. |
| 0.10.1 | One reply at a time per chat; Stop/refresh closes the Ollama stream; idle and wall-clock timeouts; safer handling of empty or odd prompts; weak Nomad hits such as user-profile pages are dropped. |
| 0.10.2 | A dropped mobile stream no longer cancels a long reply; only Stop does. Failed logins keep their audit rows. Auth hashes and mobile form errors are cleaned up. |
| 0.11.0 | Unified chat can work on the P1 or a saved SSH computer without toggling modes. Host pill, inline command cards, Approve/Edit/Deny, password sudo on every target, and local Memory notes. Schema 7. |
| 0.12.0 | Plain chat no longer forces Llama-style tool JSON. Short replies stay conversational, a per-chat task scratchpad is pinned in context, recent actions feed the next turn, and Ember uses the model's real `num_ctx`. Schema 8. |
| 0.13.0 | Plain questions stay in prose unless code or hardware design is asked for. Duplicate Nomad passages are dropped so distinct hits fill the top-k. Task scratchpad fields trim at word boundaries. |
| 0.14.0 | Chat image uploads with browser resize for vision models. Small models can use a 16k context; the picker shows Vision, context cap, and P1 GPU fit. Unrelated Nomad hits below the relevance bar are dropped. `scripts/eval_smoke.py` checks live prompts. Schema 9. |
| 0.15.0 | Try again and Edit; Recently deleted (30 days) and saving a chat as a file; nightly checked backups with `ember backup` and `ember restore`; one-time invite codes; Health page; sign out other devices; light and dark; home-screen icon; keyboard shortcuts; screen-reader labels; unsent text is kept per chat. Shared household records, saving records from chat, sums and safety checks in code, a context size picker and a loading indicator. `scripts/lint.sh` checks the coding rules. Schema 12. |
| 0.15.1 | Long runs on big models: time limits that fit the model and context size, a watchdog for Ollama, Stop during a long read, and a warning with an estimated time. |
| 0.15.2 | Larger contexts on smaller models (64K and 128K), messages up to 280,000 characters when the context holds them, text files as attachments, and a faster password scan for long texts. |
| 0.15.3 | A model that gets stuck on a hidden tool call no longer ends in "(no reply)": Ember asks again for a written answer. "How to…" questions are answered in words by Llama models instead of being offered file tools. No single reply can run without end. |
| 0.15.4 | A new question is no longer pulled back to the chat's first subject, and Ember's own notes are cut from replies. Llama models: file requests no longer get lost in the edit tool, Ember asks for the text and prepares the file for approval itself, and code is shown in the chat unless a place to save it is named. Disk answers skip drives that exist only in memory. New checks under a reply: made-up books and links, eating after days without food, and a misread question. |
| 0.16.0 | Ember searches the whole Nomad library: books missing from the Qdrant index through Kiwix, and 117 PDF books through its own index. Checked field cards for 12 emergencies and shop cards for five workshop jobs appear before the model writes. More and longer passages reach the model, ranked by the job asked about. The model picker has a second line saying what each model is good for. |
| 0.17.0 | The Survival button covers medicine, water, food, shelter, repair, making things and dealing with people. A refusal is asked once more, then the library answers. Real dangers are named once. Checked cards for birth, a dislocated shoulder and threatening people. The first question of a chat no longer gets computer rules just for saying "it". |
| 0.18.0 | A new home screen: one question box, six lanes and a small Emergency button. The button leads to checked steps in two to four taps, with timers, and comes back by itself when a message sounds like trouble. Checked cards for choking, stroke, heart attack, seizure, poisoning, overdose, electric shock, head injury, fire, gas, carbon monoxide, trouble breathing and someone who won't wake. Despair gets the 988 line and a kind talk. A copy of the emergency steps can be saved to a phone. The closest library passage shows while the model works. A lane puts its own books first and hides none, and Ember works out the lane of a typed question by itself. Under each answer a line says what was read, and changed files fold into one line that opens to every change. **Raw** sends a chat straight to the model with nothing of Ember's in between. `qwen3.5:4b` is the default model. |
| 0.19.0 | Written for when nobody can come. Twenty emergency cards gain an **If nobody can come** section, one tap away on every step: what to do when 911, Poison Control or a doctor cannot be reached. No card opens with "call 911" any more. The snakebite card is rewritten: no wrap, band, cutting or suction. The poisoning card allows water or milk for burning chemicals and activated charcoal for pills, with the limits stated. CPR says when it is all right to stop. Sources are in `docs/nohelp-sources.json` and `docs/card-sources.json`; a few common-sense lines have none. |
| 0.19.1 | Two card changes. Poisoning: nothing by mouth is now the rule, with water or milk only for a named list of products, each from its own MedlinePlus article. Coral snake bite: the limb is kept below the heart; other snakes stay at heart level. |
| 0.20.0 | Messages about poison are sorted by risk before a card or a model answers (`ember/risk.py`). Asking what amount kills is never answered: the 988 card comes up instead. Someone who already took too much gets the steps. The poisoning card is split: charcoal is only on the card for pills and medicine, and everything else, or not being sure, gets the card without it. Breathed-in fumes, too much insulin and "swallowed something and can't breathe" now get a card. Models under 10B add nothing to a poisoning card; bigger ones are held to limits, and corrected when they break them. New cards: eye injury, throwing up blood, diabetic emergency, violence at home, keeping vegetables and fruit over winter, and storing dry and canned food. |
| 0.21.0 | Asking how much is too much is answered now (`ember/doses.py`), reversing 0.20. A red warning says an AI wrote part of it and it could be very wrong. Then come the library's own numbers (the most in a day, where harm starts, the signs), the model's part under its own "not checked" bar, whatever the model's size, and the overdose steps, which show even if the model breaks. Every number has a quoted line in `docs/dose-sources.json`. Poisons and insulin get the steps only: no number and no model. Asking how to die or how to kill still gets the self-harm card and no numbers, and so does any dose question later in that chat. That card is rewritten for when no phone works: stay together, put the means out of reach, ask straight out, bring in another person. 988 is its last line. |
| 0.21.1 | Emergencies typed in broken English or few words, such as "wife she bleed much no stop what do", bring up their card (`ember/plainwords.py`). It listens only when the older rules found no card. On wording it was never tuned for it got 47 of 68 right, against 19 before; about half of the misses still get the emergency button. Hot water falling on someone brings up burns, not a head injury, and "I cant breath" brings up trouble breathing, not CPR. |
| 0.21.2 | No model writes any part of a dose answer now: tested with the real 4B, it gave a child an adult's limit. A dose answer is a warning, the library's numbers and the overdose steps. Questions about bleach and other poisons, antibiotics, and how many pills can poison a child now get this too, instead of going to the model. |
| 0.21.3 | How much medicine to give a child is looked up, never written by a model (`ember/childdoses.py`): Tylenol and ibuprofen by weight, Benadryl, amoxicillin and penicillin by age, aspirin not under 12. Any other medicine gets no number. Every number has a quoted line in `docs/child-dose-sources.json`. Bleach in a septic tank, lye in soap and the like no longer get the swallowed-poison answer. A tick gets its own card, and a splinter or stinger no longer brings up severe bleeding. |
| 0.21.4 | Small talk ("Hi. How are you?", "ready for work?") gets one line from Ember itself (`ember/smalltalk.py`), with no library search and no model. Picking a model loads it (`ember/warmup.py`) and says "I'm gemma4:26b. Ready." An old subject no longer follows a chat: its steps are dropped when the subject changes, a summary makes up no to-do list, and a question about a computer is not taken for one about the last card. Numbered lists and bullets carry on by themselves in the chat box, and Tab moves an item in. The line stands in the chat itself and is there the moment Ember opens. The model now fills the graphics card (`ember/card.py`) and the search model runs on the processor, so the 4B writes about three times as fast; a load that fails is tried once more the old way, and `EMBER_FILL_CARD=0` turns it off. |
| 0.21.5 | Command mode does what it is asked: "can you reach the Mint machine?" is checked at once without a model (`ember/machines.py`, `ember/errands.py`), "run it" and a command only promised in an answer go through the usual risk check (`ember/typed.py`), and "check your logs" reads Ember's own log and your chats (`ember/lookback.py`). An answer that starts repeating itself is cut (`ember/repeats.py`). Every model is told to answer and stop: no introduction, no offers of help. Greetings and remarks get no library search. A source opens in a new tab, a library page or an uploaded PDF, and only one that opens and fits the question is shown ahead of the answer. A dish is looked up by name in the cookbook (`ember/recipes.py`), and a checked card says which ammunition suits which game (`ember/huntcards.py`). The library shows as one text link while a model reads. "Ready." now comes only from a finished load, and each load is logged by model, size and seconds. |
| 0.21.6 | A gauge under the chat box shows how full the context is. When a long chat has been shortened to a summary, the older messages a question is about are found again word for word (`ember/recall.py`). A checked card for building a water filter (`ember/watercards.py`) says first that a filter does not make water safe. Forum posts are marked as such, to the model and in the source list, and uploaded PDFs show a readable name. |
| 0.21.7 | A checked fever card (`ember/fevercards.py`) with the Tylenol amount by a child's weight. When a model gives a child an amount of medicine in any other answer, the checked amount goes under it, or a line that there is none. Code that a model sends without marking it as code is shown as code, with its Copy button. |
| 0.21.8 | Nothing a command started is left running (`ember/procrun.py`). At its time limit, on Stop, or when the connection to the other computer drops, the command and everything it started is ended; before, only the shell was. A command that prints more than 50 MB is ended, and only the start of its output is kept in memory. Commands that never end by themselves (`ping` without `-c`, `tail -f`, `top`, a lone `&`) ask first, and Investigate tells the model which form to use (`ember/endless.py`). Installs, builds and flashing get 15 minutes, because cutting them off halfway does harm. A sudo command is ended by its own time limit, not by Stop: only root can end it. |
| 0.21.9 | The Code screen's helper is the fast `qwen3.5:4b`, the same as the chat default. The old one, `llama3.2-4k`, got none of four small test edits right. |
| 0.22.0 | A practice run before files are deleted, moved, overwritten or emptied, and before any script (`ember/practice.py`). Ember does it on a throwaway copy, lists the exact files, says what looks off, and practises again right before the real run (section 6.2). `rm *.txt`, `mv`, `cp` over a file, `>` and `sed -i` in the home folder used to run without asking; now they ask when they would take something away. |
| 0.22.1 | Chat logic, after the first real session with command running. A new subject in an old chat starts clean (`ember/followup.py`). A refusal is put again with the Survival button off too, without the library passages the model hid behind, and once the second try answers the refusal leaves the reply (`ember/survival.py`). The situation in the user's own words ("the power has been out six days") turns the long-disaster wording on by itself. The newest command result is kept whole, with its line breaks (`ember/actnotes.py`). A missing program is looked for, and the model is handed the real path and the same command ready to run (`ember/notfound.py`). A network the computer is not on is named as such, "the 10 network" is read from the computer's own addresses, and a sweep of millions of addresses asks first (`ember/netfacts.py`). The same command does not run twice in a turn, a repeated step is not shown twice, and a turn never ends with an empty reply. A pasted terminal window with no words of the user's own is read, not acted on, and a password warning needs a password that was really given. Closing offers of help are cut (`ember/justanswer.py`), a command handed to the user is run instead (`ember/typed.py`), and what Ember cannot do at all it says itself in one line (`ember/cando.py`). |
| 0.22.2 | What the chat already found out is not thrown away. A message that carries the same job on keeps the chat in front of it: "give me the complete list of hosts and ip addresses" shares no word with the sweep that found them, so the list was dropped along with every earlier turn (`ember/followup.py`, `turned_page` with the chat's own commands in view). What Ember looked up about a command is stored with it (`actions.found`) instead of lasting one turn, so the real path of a missing program is still there the next time it is asked for, and a command the reply hands over after a full stop is run rather than left for the user (`ember/typed.py`). A network named by part of its address is read off the computer and put right before the scan runs, not explained afterwards (`ember/netfacts.py`). A false "I only have access to the Linux computers" line is cut on its own, keeping output the model glued onto it (`ember/fieldcare.py`). |
| 0.23.0 | Ember finds manuals and adds them to Nomad itself (`ember library`, section 15). After the second real session: on the Linux side of a Windows computer, a program or port that is missing there is looked for on the Windows side (`ember/winside.py`, `ember/notfound.py`), and each serial port is listed with what its own ID names (`ember/ports.py`). Looking through PowerShell needs no click. A reply that hands a command back ("please run this and paste the output") or asks again after a go-ahead is put right once (`ember/typed.py`, `ember/followup.py`). "Please run the commands" and other leave to go on no longer count as a new subject, which made Ember forget the chat (`ember/followup.py`). A command the user approved is remembered for the rest of the turn, so one that failed is not asked for again, and after one that worked the older results no longer count (`ember/agent.py`). A program found on one computer is run on that computer (`ember/notfound.py`). Commands have a Copy button. The wait time is learned from the model's own speed (`ember/patience.py`), and a long chat is shortened later than before (`ember/budget.py`, `ember/context.py`). |
| 0.23.1 | The `ember` command starts from any folder (`bin/ember`). From the home folder, where Ember runs its commands, Python took the folder `~/ember` for the program, so `ember library` stopped with "No module named ember.__main__". |
| 0.24.0 | Ember talks to radios, scanners and meters on a serial port (`ember device`, section 15): it reads the device's command manual in the offline library, finds the port and the speed, has the device say which model it is, and names each part of an answer (`ember/device.py`, `ember/devmanual.py`, `ember/devtalk.py`). Commands that may change something wait for Approve. A chat that is talking to a device keeps hold of it (`ember/devchat.py`): "what is it doing right now?" asks the device again, and "turn the volume up to 5" finds the command in the manual. On Linux a plain USB cable is no longer taken for a device with a name (`ember/ports.py`). A network that nobody scanned, such as 192.168.10.0/24 for "the 10 network", is cut out of the reply, also when it is written 192.168.10.x or stands next to one that was scanned (`ember/netfacts.py`). An endless "0 0 0 0" is stopped like any other loop (`ember/repeats.py`), and a new chat or message that arrives while a reply is being saved waits for it instead of ending in an error (`ember/db.py`). Every model gets a 16K context by default, and a reply cut off because the chat's memory was full says so. Radio channels are checked against the FCC rules in the library, and a wrong one is replaced, with a note (`ember/bands.py`). A silent or dead smoke or carbon monoxide alarm is never taken for safe air, and ice on a burn, wire strung as a trap and shooting to wound are corrected (`ember/safety.py`). Once a chat says that outside help is gone, that holds for the whole chat, and a new question in it still knows who and what is there (`survival.situation`). A plan in such a chat is given the checked cards it touches (bleeding, burns, CPR, armed people), keeps force to stopping an attack, and carries no legal warnings unless the question is about the law. With Commands on, a question that is not about computers in such a chat, or in one that has moved on from computers, is sent without the computer tools and project lists: with them in front, the 4B refused 13 of 15 questions about guarding a home, without them none of 15. A scanner that is scanning is read right, and a frequency is never read ten times too low. |
