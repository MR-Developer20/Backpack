package flash

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"

	"golang.org/x/sys/unix"
)

type lsblkDev struct {
	Name, Path, Model, Vendor, Tran, Type, Label, Serial, Wwn string
	Size                                                      int64
	Rm, Hotplug                                               bool
	Mountpoints                                               []*string
	Mountpoint                                                *string // util-linux < 2.37 (no MOUNTPOINTS)
	Children                                                  []lsblkDev
}

const lsblkCols = "NAME,PATH,SIZE,MODEL,VENDOR,TRAN,RM,HOTPLUG,TYPE,LABEL,SERIAL,WWN,"

var (
	mountCol     = "MOUNTPOINTS"
	mountColOnce sync.Once
)

func lsblk(args ...string) ([]lsblkDev, error) {
	run := func(col string) ([]byte, error) {
		return exec.Command("lsblk", append([]string{"-J", "-b", "-o", lsblkCols + col}, args...)...).Output()
	}
	// MOUNTPOINTS (every mount of a device) is util-linux 2.37+; older lsblk refuses the
	// column, then MOUNTPOINT (one mount each) has to do
	mountColOnce.Do(func() {
		if exec.Command("lsblk", "-n", "-d", "-o", "MOUNTPOINTS").Run() != nil &&
			exec.Command("lsblk", "-n", "-d", "-o", "MOUNTPOINT").Run() == nil {
			mountCol = "MOUNTPOINT"
		}
	})
	out, err := run(mountCol)
	if err != nil {
		return nil, fmt.Errorf("lsblk: %w", err)
	}
	return parseLsblk(out)
}

func parseLsblk(out []byte) ([]lsblkDev, error) {
	var v struct{ Blockdevices []lsblkDev }
	if err := json.Unmarshal(out, &v); err != nil {
		return nil, err
	}
	var fix func(ds []lsblkDev)
	fix = func(ds []lsblkDev) {
		for i := range ds {
			if len(ds[i].Mountpoints) == 0 && ds[i].Mountpoint != nil {
				ds[i].Mountpoints = []*string{ds[i].Mountpoint}
			}
			fix(ds[i].Children)
		}
	}
	fix(v.Blockdevices)
	return v.Blockdevices, nil
}

func mounted(d lsblkDev) bool {
	for _, m := range d.Mountpoints {
		if m != nil && *m != "" {
			return true
		}
	}
	return false
}

// systemPaths are the mounts that make a disk the running system's: never listed or written.
// /run/live/medium is the stick a live system (Backpack itself) booted from.
var systemPaths = []string{"/", "/boot", "/boot/efi", "/efi", "/usr", "/run/live/medium"}

// systemDisks returns the whole disks behind /, /boot, /boot/efi, the live medium and active
// swap. findmnt -v drops btrfs subvolume suffixes ("/dev/sda3[/root]"), and lsblk -s walks up
// through LVM, LUKS and RAID to the disk(s) underneath.
func systemDisks() map[string]bool {
	var sources []string
	for _, p := range systemPaths {
		if _, err := os.Stat(p); err != nil {
			continue
		}
		if out, err := exec.Command("findmnt", "-nvo", "SOURCE", "-T", p).Output(); err == nil {
			sources = append(sources, strings.Fields(string(out))...)
		}
	}
	if b, err := os.ReadFile("/proc/swaps"); err == nil {
		for _, s := range parseSwaps(string(b)) {
			if strings.HasPrefix(s, "/dev/") {
				sources = append(sources, s)
			} else if out, err := exec.Command("findmnt", "-nvo", "SOURCE", "-T", s).Output(); err == nil {
				sources = append(sources, strings.Fields(string(out))...) // a swap file
			}
		}
	}
	disks := map[string]bool{}
	for _, s := range sources {
		if !strings.HasPrefix(s, "/dev/") {
			continue // overlay, tmpfs, ...
		}
		out, err := exec.Command("lsblk", "-nlpso", "NAME,TYPE", s).Output()
		if err != nil {
			continue
		}
		for _, d := range parseDiskAncestors(string(out)) {
			disks[d] = true
		}
	}
	return disks
}

// parseSwaps returns the swap devices and files from /proc/swaps.
func parseSwaps(s string) []string {
	var out []string
	for i, l := range strings.Split(s, "\n") {
		if f := strings.Fields(l); i > 0 && len(f) > 0 {
			out = append(out, strings.ReplaceAll(f[0], `\040`, " "))
		}
	}
	return out
}

// parseDiskAncestors reads `lsblk -nlpso NAME,TYPE DEV` (DEV and everything under it) and
// returns the whole disks.
func parseDiskAncestors(s string) []string {
	var out []string
	for _, l := range strings.Split(s, "\n") {
		f := strings.Fields(l)
		if len(f) == 2 && f[1] == "disk" {
			out = append(out, f[0])
		}
	}
	return out
}

func driveID(d lsblkDev) string {
	for _, s := range []string{d.Serial, d.Wwn, strings.TrimSpace(d.Vendor) + " " + strings.TrimSpace(d.Model)} {
		if s = strings.TrimSpace(s); s != "" {
			return s
		}
	}
	return ""
}

// ListDrives returns USB / removable / hot-pluggable whole disks, never one holding the
// running system (/, /boot, /boot/efi, swap, the live medium).
func ListDrives() ([]Drive, error) {
	devs, err := lsblk()
	if err != nil {
		return nil, err
	}
	return filterDrives(devs, systemDisks()), nil
}

func filterDrives(devs []lsblkDev, system map[string]bool) []Drive {
	var out []Drive
	for _, d := range devs {
		if d.Type != "disk" || system[d.Path] || d.Size == 0 {
			continue
		}
		if d.Tran != "usb" && !d.Rm && !d.Hotplug {
			continue
		}
		dr := Drive{Path: d.Path, Display: d.Path, Size: d.Size, Bus: strings.ToUpper(d.Tran), Mounted: []string{}, ID: driveID(d)}
		dr.Name = strings.TrimSpace(strings.TrimSpace(d.Vendor) + " " + strings.TrimSpace(d.Model))
		if dr.Name == "" {
			dr.Name = "USB drive"
		}
		if dr.Bus == "" {
			dr.Bus = "REMOVABLE"
		}
		if mounted(d) {
			dr.Mounted = append(dr.Mounted, d.Path)
		}
		for _, k := range d.Children {
			if mounted(k) {
				dr.Mounted = append(dr.Mounted, k.Path)
			}
			if k.Label == "persistence" {
				dr.Persistence = true
			}
		}
		out = append(out, dr)
	}
	return out
}

// allowLoop lets the tests write a loop device as if it were a USB stick.
var allowLoop bool

// inUse says why the disk cannot simply be unmounted: something other than a plain mount
// holds it (LVM, LUKS, RAID via sysfs holders) or it carries active swap or a system mount.
func inUse(d lsblkDev) string {
	for _, p := range append([]lsblkDev{d}, d.Children...) {
		for _, m := range p.Mountpoints {
			if m == nil {
				continue
			}
			if *m == "[SWAP]" {
				return p.Path + " is active swap"
			}
			for _, s := range systemPaths {
				if *m == s {
					return p.Path + " is mounted on " + s
				}
			}
		}
		if h, _ := os.ReadDir(filepath.Join("/sys/class/block", filepath.Base(p.Path), "holders")); len(h) > 0 {
			return fmt.Sprintf("%s is in use by %s (LVM, encryption or RAID)", p.Path, h[0].Name())
		}
	}
	return ""
}

func openDisk(path string, want Expect, emit func(Event)) (*device, error) {
	if p, err := filepath.EvalSymlinks(path); err == nil {
		path = p // /dev/disk/by-id/... names
	}
	all, err := lsblk(path)
	if err != nil || len(all) != 1 {
		return nil, fmt.Errorf("%s is not a block device", path)
	}
	dev := all[0]
	loop := dev.Type == "loop" && (allowLoop || AllowDiskImage)
	if dev.Type != "disk" && !loop {
		return nil, fmt.Errorf("%s is a %s, not a whole disk", path, dev.Type)
	}
	system := systemDisks()
	if system[path] {
		return nil, fmt.Errorf("%s holds the running system", path)
	}
	// the same filter as the drive list, and the drive the user chose: checked before
	// anything is unmounted
	if loop {
		if want.Size > 0 && dev.Size != want.Size {
			return nil, fmt.Errorf("%s is no longer the drive you chose (size %s): nothing was written", path, Human(dev.Size))
		}
	} else if _, err := checkTarget(filterDrives(all, system), path, want, samePath); err != nil {
		return nil, err
	}
	if why := inUse(dev); why != "" {
		return nil, fmt.Errorf("%s: refusing to touch this drive", why)
	}
	if os.Geteuid() != 0 {
		return nil, errors.New("writing a drive needs root (run with sudo, or start the app normally and it will ask for your password)")
	}
	// O_EXCL probe of every part that is not mounted (the whole disk too when nothing is):
	// it fails while something else holds it exclusively (a RAID, a dm table, a program)
	for _, p := range append([]lsblkDev{dev}, dev.Children...) {
		if mounted(p) || p.Path == dev.Path && mountedAny(dev) {
			continue
		}
		pf, err := os.OpenFile(p.Path, os.O_RDONLY|unix.O_EXCL, 0)
		if err != nil {
			return nil, fmt.Errorf("%s is in use (%v): refusing to touch this drive", p.Path, err)
		}
		pf.Close()
	}
	// Everything above is checked before anything is unmounted. The desktop may have
	// auto-mounted the stick: plain mounts are released here, then the exclusive open fails
	// if anything still holds the disk.
	if mountedAny(dev) {
		if err := unmountAll(path, emit); err != nil {
			return nil, err
		}
	}
	f, err := os.OpenFile(path, os.O_RDWR|unix.O_EXCL, 0)
	if err != nil {
		return nil, fmt.Errorf("open %s: %w (is it still in use?)", path, err)
	}
	if ss, err := unix.IoctlGetInt(int(f.Fd()), unix.BLKSSZGET); err == nil {
		if err := checkSectorSize(path, ss); err != nil {
			f.Close()
			return nil, err
		}
	}
	size, err := f.Seek(0, io.SeekEnd)
	if err != nil {
		f.Close()
		return nil, err
	}
	d := &device{File: f, Size: size}
	d.after = func(emit func(Event)) error {
		emit(Event{Log: "Re-reading the partition table"})
		// BLKRRPART needs no other opener; partx is the fallback for a busy kernel view
		if err := unix.IoctlSetInt(int(f.Fd()), unix.BLKRRPART, 0); err != nil {
			exec.Command("partx", "-u", path).Run()
		}
		exec.Command("udevadm", "settle").Run()
		f.Close() // the open disk would keep it busy
		// the desktop may have auto-mounted the new partitions; then power the stick off, as
		// macOS ejects it, so it is safe to pull when the window says so
		if err := unmountAll(path, emit); err != nil {
			return err
		}
		if loop {
			return nil // no stick to power off
		}
		emit(Event{Log: "Ejecting " + path})
		out, err := exec.Command("udisksctl", "power-off", "--no-user-interaction", "-b", path).CombinedOutput()
		if err != nil {
			emit(Event{Log: "udisksctl power-off: " + strings.TrimSpace(string(out))})
			if out, err := exec.Command("eject", path).CombinedOutput(); err != nil {
				return fmt.Errorf("could not eject %s: %s", path, strings.TrimSpace(string(out)+" "+err.Error()))
			}
		}
		return nil
	}
	return d, nil
}

func mountedAny(d lsblkDev) bool {
	for _, p := range append([]lsblkDev{d}, d.Children...) {
		if mounted(p) {
			return true
		}
	}
	return false
}

// unmountAll unmounts the disk and every partition on it.
func unmountAll(path string, emit func(Event)) error {
	all, err := lsblk(path)
	if err != nil || len(all) != 1 {
		return nil
	}
	for _, p := range append([]lsblkDev{all[0]}, all[0].Children...) {
		for _, m := range p.Mountpoints {
			if m != nil && *m != "" {
				emit(Event{Log: "Unmounting " + *m})
				if out, err := exec.Command("umount", *m).CombinedOutput(); err != nil {
					return fmt.Errorf("could not unmount %s: %s", *m, strings.TrimSpace(string(out)))
				}
			}
		}
	}
	return nil
}
