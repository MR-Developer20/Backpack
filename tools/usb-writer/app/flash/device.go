package flash

import (
	"fmt"
	"os"
)

// device is an open write target: a whole disk, or a regular file (disk image, used by tests
// and by `--image`-style runs).
type device struct {
	*os.File
	Size    int64
	release func()                       // undo platform locks (Windows volume locks)
	after   func(emit func(Event)) error // platform step after writing (re-read partitions, eject)
	sync    func() error                 // platform flush, when File.Sync does not fit the device
}

func (d *device) Sync() error {
	if d.sync != nil {
		return d.sync()
	}
	return d.File.Sync()
}

func (d *device) Close() error {
	err := d.File.Close()
	if d.release != nil {
		d.release()
	}
	return err
}

// finish runs the platform step after writing; an error means the drive is written but could
// not be unmounted or ejected, so it is not yet safe to pull.
func (d *device) finish(emit func(Event)) error {
	if d.after != nil {
		return d.after(emit)
	}
	return nil
}

// Expect identifies the drive the user chose (from ListDrives). openDisk refuses a disk at
// that path that no longer matches: the stick was swapped, or another disk took its name.
type Expect struct {
	Size int64  // Drive.Size in bytes; 0 = not checked
	ID   string // Drive.ID; "" = not checked
}

// AllowDiskImage lets openDisk take an attached disk image (Linux loop device, macOS hdiutil
// disk) as if it were a USB stick. Only the tests and the CI smoke test set it.
var AllowDiskImage bool

func openDevice(path string, want Expect, emit func(Event)) (*device, error) {
	if st, err := os.Stat(path); err == nil && st.Mode().IsRegular() {
		f, err := os.OpenFile(path, os.O_RDWR, 0)
		if err != nil {
			return nil, err
		}
		return &device{File: f, Size: st.Size()}, nil
	}
	return openDisk(path, want, emit)
}

// checkTarget finds path among the drives ListDrives offers and compares it with what the
// user chose. A disk that is not listed (internal, system, boot, unplugged) is refused even
// without an Expect, so the command line gets the same protection as the window.
func checkTarget(drives []Drive, path string, want Expect, same func(a, b string) bool) (Drive, error) {
	for _, d := range drives {
		if !same(d.Path, path) {
			continue
		}
		if want.Size > 0 && d.Size != want.Size || want.ID != "" && d.ID != want.ID {
			return d, fmt.Errorf("%s is no longer the drive you chose (it is now %s, %s): nothing was written; refresh the drive list and choose again",
				path, describe(d), Human(d.Size))
		}
		return d, nil
	}
	return Drive{}, fmt.Errorf("%s is not a USB or removable drive this writer may use (an internal or system disk, or unplugged): nothing was written", path)
}

func describe(d Drive) string {
	if d.Name != "" {
		return d.Name
	}
	return "an unnamed drive"
}

func samePath(a, b string) bool { return a == b }
