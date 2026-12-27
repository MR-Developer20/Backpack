# Backpack Live

[![ci](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

A bootable Debian 13 ("trixie") live USB for network discovery and testing — think
"Hiren's BootCD, but Linux with network tools." x86_64, BIOS and UEFI.

Two ways to use it, chosen from the boot menu:

- **GUI Mode** (default) — a full-screen, touch-friendly tile launcher (PySide6/QML under sway)
  that builds a form for each tool and streams its output. Every button shows the command it
  runs, and the line above the output is exactly what Run executes. Tools sit in tabs: **Network**
  (discovery, connectivity, capture, wireless, throughput, DNS/HTTP), **Data** (disks, recovery,
  files, transfer) and **Extra** (other software: LTris, GNOME Web, OBS Studio and the optional
  [eDEX-UI](https://github.com/GitSquared/edex-ui) sci-fi terminal; only in the **+ extras** edition,
  see below). The **Settings** button (gear, top right) holds a UI size slider (0.5–1.6×,
  applies as you drag, remembered across boots with persistence), the display **Orientation**
  (rotate 90°, 180° or 270°, touch input follows; also remembered), the **Wi-Fi** scan/connect sheet,
  the phone-style on-screen **Keyboard** and a full-screen **Terminal**, then **Load to RAM** (moves the
  running system into memory so the stick can be unplugged, no reboot), **Switch to CLI Mode**,
  Reboot and Shut down; the last three ask once more inside the sheet before acting.
  The on-screen keyboard also opens by itself when a text field is tapped with a finger or pen
  (not when it is clicked with a mouse or touchpad).
  A CPU/RAM meter in the top bar opens a system monitor with live graphs plus the CPU model,
  core count, RAM capacity and installed memory modules. The local IPv4 address sits in tiny type
  in the top-right corner.
  Top bar: the section tabs, split view (one terminal beside the launcher, or below it in portrait;
  the button becomes "Exit split"), the meter and Settings. When the launcher is narrow
  (split view, portrait, or a large UI size) the top bar collapses to icons.
- **CLI Mode** — boots to a multi-user console, no display server.

Each entry also has a **copy to RAM** (`toram`) variant that runs entirely from memory so the
USB stick can be removed after boot; the boot splash shows a progress bar while it copies.

## Screenshots

| Boot menu (UEFI) | Boot splash |
|---|---|
| ![boot menu](docs/screenshots/boot-menu-uefi.png) | ![boot splash](docs/screenshots/boot-splash.png) |

| GUI Mode — Network tab | Tool running |
|---|---|
| ![network tab](docs/screenshots/gui-network.png) | ![tool running](docs/screenshots/gui-tool-running.png) |

| Data tab | Settings |
|---|---|
| ![data tab](docs/screenshots/gui-data.png) | ![settings](docs/screenshots/gui-settings.png) |

| Wi-Fi | System monitor |
|---|---|
| ![wifi](docs/screenshots/gui-wifi.png) | ![system monitor](docs/screenshots/gui-monitor.png) |

| Portrait | eDEX-UI (Extra tab) |
|---|---|
| ![portrait](docs/screenshots/gui-portrait.png) | ![edex](docs/screenshots/edex-ui.png) |

## Tools

Discovery, connectivity, capture, wireless, throughput, and DNS/HTTP tools — nmap, arp-scan,
netdiscover, tcpdump, tshark/wireshark, iperf3, mtr, hping3, kismet, aircrack-ng, Angry IP
Scanner, and more. The full list with per-tool commands lives in
[`manifest/tools.yaml`](manifest/tools.yaml) and is installed on the image at
`/etc/backpack/tools.yaml`.

Default login: user **`user`**, password **`live`**, passwordless `sudo`.

## Build

The build runs `live-build` inside a privileged `debian:trixie` Docker container (the default),
so it works on any host with Docker. QEMU and OVMF are used from the host for testing.

There are two editions of the ISO. **Normal** has the Network and Data tools only; **+ extras**
also has the Extra tab's apps (manifest category `extra`), so it is bigger.

```bash
make build          # normal  -> build/backpack.iso   (full log: build/logs/build.log)
make build EDITION=extras    # + extras -> build/backpack-extras.iso
make build-all      # both
make test-bios      # boot the ISO in QEMU (BIOS) and wait for the in-guest self-test
make test-uefi      # same, UEFI (OVMF)
make test-persist   # persistence matrix (BIOS/UEFI x normal/toram)
make release        # staged ISO + SHA256SUMS in build/release/ (EDITION=extras for the other one)
```

The test, `mkusb` and `ventoy` targets use the ISO of `EDITION` too (e.g. `make test-bios EDITION=extras`).
The QEMU tests fail when a tool is missing, a service failed or GUI Mode does not stay up. They need
`qemu-system-x86`, `ovmf`, `xorriso`, `fdisk`, `e2fsprogs`, `socat` and `netpbm` on the host.
`sudo make test-mkusb` tests the USB writer script on image files and loop devices, without an ISO.

Build on a native Debian/Ubuntu host without Docker by passing `USE_DOCKER=0` (needs
`live-build` >= 2023 and root). On Ubuntu this will not work — its `live-build` is a dead fork.

First build pulls ~1 GB of packages and takes roughly 8-12 minutes; later builds reuse the
package cache. Every build starts from a clean tree, so changes to the manifest or to files in
`live/config` always end up in the image.

### eDEX-UI (optional)

The eDEX-UI tile in GUI Mode's Extra tab needs the `edex-ui` Debian package, built from the vendored and
modernized fork in `touchmode/edex/` (Electron 37). `make build EDITION=extras` builds it (`EDEX=0`
skips it); by hand:

```bash
make edex-deb                        # -> live/config/packages.chroot/edex-ui_*.deb
make build EDITION=extras EDEX=0     # an extras ISO with the package built above
```

Without it the image still builds and the eDEX-UI tile simply does not appear; the Extra tab
still lists the other apps (LTris, GNOME Web, OBS Studio). Release tag builds set `EDEX_REQUIRED=1`, which
makes a failed eDEX-UI build fail the extras ISO instead.

### Releases

Pushing a version tag builds everything on GitHub Actions (`.github/workflows/release.yml`) and
publishes a GitHub release with both ISOs (`backpack-live-<tag>-amd64.iso` and
`backpack-extras-<tag>-amd64.iso`), the USB writer (`.deb` + AppImage) and `SHA256SUMS`:

```bash
git tag v1.0.0 && git push origin v1.0.0
```

Running the workflow by hand (Actions → release → Run workflow) builds the ISOs and USB writers
as workflow artifacts without publishing; there is no combined `SHA256SUMS` then (the publish step
writes it), so hash the downloaded files yourself (`sha256sum *.iso`).

## Write to a USB stick

```bash
make mkusb DEV=/dev/sdX            # writes the ISO + a 5 GB persistence partition
make mkusb DEV=/dev/sdX SIZE=10G   # larger persistence
make mkusb DEV=/dev/sdX KEEP=1     # update the system only, keep the existing persistence
make mkusb-gui                     # same thing in a small GTK4 window (password via pkexec)
make usb-writer                    # package that window as build/dist/*.deb + AppImage
scripts/mkusb.sh --dry-run /dev/sdX   # print every command without touching the disk
```

`mkusb.sh` refuses disks larger than 256 GB without `--force`, refuses the running system disk,
and asks you to type the device name to confirm. **It erases the target disk.**

All the writers leave 1 GB free between the system and the persistence partition when the drive has
room for it (on an 8 GB stick: up to 5 GB of persistence), so a later, bigger release still fits
with `KEEP=1`. Sticks filled to the limit or written before this have no such gap: when a new
image is too big for one, the writer says so and changes nothing. Copy your files off, then
write the stick from scratch.

### Backpack USB Writer for Linux, Windows and macOS

Each release also carries a standalone writer, one file per system, styled like GUI Mode
(source: `tools/usb-writer/app`, Go + Wails):

| System | File | Notes |
| --- | --- | --- |
| Linux | `Backpack_USB_Writer-<ver>-linux-x86_64` | `chmod +x` and run; asks for your password (pkexec, which needs the desktop's polkit agent: on sway/i3 without one, run the shown command with `sudo`). Needs glibc 2.34+ and WebKitGTK 4.1 (`libwebkit2gtk-4.1-0`), stock on Ubuntu 22.04+ / Debian 12+ / Fedora 36+ desktops. Powers the stick off when done. |
| Windows | `Backpack_USB_Writer-<ver>-windows-x86_64.exe` | Asks for Administrator when it opens. Uses the WebView2 runtime built into Windows 10/11. |
| macOS | `Backpack_USB_Writer-<ver>-macos-universal.zip` | Unzip, then right-click the app and choose Open the first time (it is not signed). Asks for an administrator password when writing. |

It writes the ISO, then creates the `persistence` partition itself (ext3 with the same
`persistence.conf`, so it works on systems without `mkfs.ext4`), or updates the system and keeps
an existing persistence partition. The same file is also a command-line writer:

```bash
backpack-usb-writer --list
sudo backpack-usb-writer --iso backpack-live-v1.2.0-amd64.iso --size 8G /dev/sdX     # Linux
sudo backpack-usb-writer --iso backpack.iso --keep-persistence /dev/disk4            # macOS
backpack-usb-writer.exe --iso backpack.iso --size 8G \\.\PhysicalDrive2              # Windows, as Administrator
```

It checks GitHub for a newer release when it opens. **Update to vX** downloads the writer for
your system, checks it against the release's `SHA256SUMS` and replaces the program (then
**Restart to finish**); **Download vX** saves the release's normal ISO into Downloads and selects it,
**Download + Extras** the + extras one. From a terminal: `backpack-usb-writer --update` and
`backpack-usb-writer --download-iso [--extras]`.

Build it with `make usb-writer-app` (needs Go and, on Linux, `libgtk-3-dev libwebkit2gtk-4.1-dev`).

Without a checkout, you can also install the GTK **Backpack USB Writer** from a release: the `.deb`
(`sudo apt install ./backpack-usb-writer_*_all.deb`, then start it from the app menu) or the
AppImage (`chmod +x` and run). Both use the system's GTK 4 (4.10 or newer), so the AppImage needs `python3-gi`
and `gir1.2-gtk-4.0` (stock on Ubuntu 24.04+ / Debian trixie desktops).

## Stream Deck

GUI Mode can be driven from an Elgato **Stream Deck** (15-key Original/MK.2, Mini, XL, Stream
Deck + and Neo). Plug it in at any time; the keys follow what the launcher is doing:

- **Apps**: the open tab's tools as keys, plus Home, Settings, the tab (press for the next one)
  and page arrows when a tab has more tools than keys.
- **A tool or sheet is open**: arrow keys move the keyboard focus (the acid ring) between the
  controls on screen, **Select** presses the focused one (toggles a switch, picks a chip, presses a
  button). Decks with 15 or more keys also have Run, Stop, Back, the on-screen keyboard, Home and
  Settings; the + and Neo have Run (Stop while a tool runs), Home and Settings; the Mini has Home.
- **An app covers the launcher**: Home brings the launcher to the front and, from there, goes back
  to the app.
- **A dropdown** opens as soon as focus reaches it: up/down move through the list and Select picks.
- **An address or number field** (a target, host or range) turns the deck into a keypad: 0-9, `.`,
  `/`, Delete (hold to clear) and Done. The first digit replaces the field's default.

Smaller decks page their keypad (the arrow key flips pages). On the Stream Deck +, the dials move
focus (turn) and select or go back (press), and the touch strip labels them. The deck works
through the bundled python-elgato-streamdeck library and a udev rule that gives the logged-in
user the device; without a deck nothing changes.

## Ventoy

Ventoy's normal and grub2 modes cannot load this image's kernel (`error: cannot load image`);
only Ventoy's **memdisk** mode works. `make ventoy` produces `build/ventoy-dist/` with the ISO
plus a `ventoy/ventoy.json` (`auto_memdisk`) that makes Ventoy boot it in memdisk mode
automatically — copy both to the Ventoy drive. Memdisk runs from RAM, so there is no
persistence that way; use a dedicated stick (`make mkusb`) for persistence. See `CLAUDE.md`
for the full diagnosis.

## Persistence

The writer adds a 5 GB ext4 partition labelled `persistence` holding a `persistence.conf` that
unions these directories across reboots (targeted, not a full `/` overlay):

- `/home` — your files and app settings
- `/var/lib/backpack` — tool data
- `/etc/NetworkManager` — saved network connections

Persistence works with the `toram` boot entries too. Boot with the `persistence` parameter
(already set by default). To wipe persistence, reformat or relabel that partition.

## Add a tool

Everything is driven by one file, `manifest/tools.yaml`. To add a tool:

1. Add an entry (schema is documented at the top of the file). Use `packages:` for a Debian
   package, or `source: {type: upstream, ...}` for an upstream `.deb` or apt repo.
2. Regenerate the package list and the installed manifest:

   ```bash
   make manifest      # rewrites live/config/package-lists/backpack.list.chroot
   ```

   Tools in category `extra` (the Extra tab) are not in `backpack.list.chroot`: they go to
   `live/config/package-lists/extras.list.chroot`, which is only written by
   `make manifest EDITION=extras` (and removed for the normal edition), so they ship only in
   the extras ISO (`make build EDITION=extras`).

3. `make build`. For an upstream `.deb` or apt key, `make fetch` downloads and checksum-verifies
   it first (`make build` runs it automatically).

The same entry drives the GUI Mode tile, its input form, and this documentation — there is no
second place to edit.

## Boot menu entries

| Entry | Kernel parameters |
|---|---|
| GUI Mode *(default)* | `backpack.ui=touch` |
| CLI Mode | `systemd.unit=multi-user.target` |
| … copy to RAM | the above plus `toram` |

## Layout

See [`CLAUDE.md`](CLAUDE.md) for the repository layout, build internals, and notes.

## Licenses

This repository's own scripts, configuration, GUI Mode app and USB writer are licensed under the
GNU General Public License v3.0 (see [`LICENSE`](LICENSE)).
The vendored eDEX-UI fork in `touchmode/edex/` is GPL-3.0 (its `LICENSE` file). The vendored
python-elgato-streamdeck in `touchmode/backpack_touch/_vendor/StreamDeck/` is under its own
permissive licence (its `LICENSE` file). The bundled
JetBrains Mono and Fira fonts are under the SIL Open Font License 1.1 (`OFL.txt` next to them).
The built image packages Debian and third-party software under their respective licenses; their
license texts are in `/usr/share/doc/<package>/copyright` on the live system, and the source for
the Debian packages is available from Debian (https://snapshot.debian.org/ keeps every version).
