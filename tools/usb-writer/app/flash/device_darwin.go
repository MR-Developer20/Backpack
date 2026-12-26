package flash

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"regexp"
	"strconv"
	"strings"
	"syscall"

	"golang.org/x/sys/unix"
	"howett.net/plist"
)

func diskutilPlist(v any, args ...string) error {
	out, err := exec.Command("diskutil", append(args[:1:1], append([]string{"-plist"}, args[1:]...)...)...).Output()
	if err != nil {
		return fmt.Errorf("diskutil %s: %w", args[0], err)
	}
	return unmarshalPlist(out, v)
}

func unmarshalPlist(b []byte, v any) error {
	_, err := plist.Unmarshal(b, v)
	return err
}

type duInfo struct {
	DeviceIdentifier    string
	DeviceNode          string
	MediaName           string
	IORegistryEntryName string
	BusProtocol         string
	TotalSize           int64
	Size                int64
	WholeDisk           bool
	Internal            bool
	VirtualOrPhysical   string
	ParentWholeDisk     string
	DeviceBlockSize     int
	APFSPhysicalStores  []struct{ APFSPhysicalStore string }
}

var wholeDiskRe = regexp.MustCompile(`^disk[0-9]+`)

// bootDisks returns the physical disk(s) behind / ("disk0"): the whole disk of the root
// volume, and for APFS the physical stores of its container (the container's own disk is a
// synthesized, virtual one).
func bootDisks() map[string]bool {
	out := map[string]bool{}
	var root duInfo
	if diskutilPlist(&root, "info", "/") != nil {
		return out
	}
	add := func(id string) {
		if w := wholeDiskRe.FindString(id); w != "" {
			out[w] = true
		}
	}
	add(root.ParentWholeDisk)
	add(root.DeviceIdentifier)
	for _, s := range root.APFSPhysicalStores {
		add(s.APFSPhysicalStore)
	}
	var apfs struct {
		Containers []struct {
			ContainerReference string
			PhysicalStores     []struct{ DeviceIdentifier string }
		}
	}
	// `diskutil apfs list -plist` (the subcommand has two words, so not diskutilPlist)
	if b, err := exec.Command("diskutil", "apfs", "list", "-plist").Output(); err == nil && unmarshalPlist(b, &apfs) == nil {
		for _, c := range apfs.Containers {
			if out[c.ContainerReference] {
				for _, s := range c.PhysicalStores {
					add(s.DeviceIdentifier)
				}
			}
		}
	}
	return out
}

// ListDrives returns external physical disks (USB sticks, SD cards).
func ListDrives() ([]Drive, error) {
	var list struct {
		AllDisksAndPartitions []struct {
			DeviceIdentifier string
			Size             int64
			Content          string
			MountPoint       string
			Partitions       []struct {
				DeviceIdentifier string
				Content          string
				MountPoint       string
			}
		}
	}
	if err := diskutilPlist(&list, "list", "external", "physical"); err != nil {
		return nil, err
	}
	boot := bootDisks()
	var out []Drive
	for _, d := range list.AllDisksAndPartitions {
		var info duInfo
		if err := diskutilPlist(&info, "info", d.DeviceIdentifier); err != nil || info.Internal ||
			boot[d.DeviceIdentifier] || info.VirtualOrPhysical == "Virtual" {
			continue
		}
		size := info.TotalSize
		if size == 0 {
			size = d.Size
		}
		dr := Drive{Path: "/dev/" + d.DeviceIdentifier, Display: d.DeviceIdentifier, Size: size,
			Bus: strings.ToUpper(info.BusProtocol), Mounted: []string{}}
		dr.Name = strings.TrimSpace(info.MediaName)
		if dr.Name == "" {
			dr.Name = strings.TrimSpace(info.IORegistryEntryName)
		}
		dr.ID = dr.Name // diskutil shows no serial number
		if dr.Name == "" {
			dr.Name = "External drive"
		}
		if d.MountPoint != "" {
			dr.Mounted = append(dr.Mounted, d.MountPoint)
		}
		// macOS cannot read ext labels without root, and it may show the image's Apple partition
		// map instead of the MBR that lists persistence. So a drive that looks like a Backpack
		// stick counts as one that may be updated; the writer checks the label before it writes.
		dr.Persistence = strings.EqualFold(d.Content, "Apple_partition_scheme")
		for _, p := range d.Partitions {
			if p.MountPoint != "" {
				dr.Mounted = append(dr.Mounted, p.MountPoint)
			}
			if strings.EqualFold(p.Content, "Linux") {
				dr.Persistence = true
			}
		}
		out = append(out, dr)
	}
	return out, nil
}

// diskImage: an hdiutil-attached image, which the CI smoke test writes (AllowDiskImage).
func diskImage(info duInfo) bool {
	return AllowDiskImage && info.BusProtocol == "Disk Image"
}

func openDisk(path string, want Expect, emit func(Event)) (*device, error) {
	id := strings.TrimPrefix(strings.TrimPrefix(path, "/dev/"), "r")
	var info duInfo
	if err := diskutilPlist(&info, "info", id); err != nil {
		return nil, fmt.Errorf("%s is not a disk", path)
	}
	if !info.WholeDisk {
		return nil, fmt.Errorf("%s is a partition, not a whole disk", path)
	}
	if info.Internal {
		return nil, fmt.Errorf("%s is an internal disk", path)
	}
	if bootDisks()[id] {
		return nil, fmt.Errorf("%s holds the running system", path)
	}
	// the same filter as the drive list, and the drive the user chose: checked before
	// anything is unmounted
	if diskImage(info) {
		if want.Size > 0 && info.TotalSize != want.Size && info.Size != want.Size {
			return nil, fmt.Errorf("%s is no longer the drive you chose: nothing was written", path)
		}
	} else {
		if info.VirtualOrPhysical == "Virtual" {
			return nil, fmt.Errorf("%s is a virtual disk (APFS container or disk image), not a USB drive", path)
		}
		drives, err := ListDrives()
		if err != nil {
			return nil, err
		}
		if _, err := checkTarget(drives, "/dev/"+id, want, samePath); err != nil {
			return nil, err
		}
	}
	if err := checkSectorSize(path, info.DeviceBlockSize); err != nil {
		return nil, err
	}
	emit(Event{Log: "Unmounting " + id})
	if out, err := exec.Command("diskutil", "unmountDisk", "force", "/dev/"+id).CombinedOutput(); err != nil {
		return nil, fmt.Errorf("could not unmount %s: %s", id, strings.TrimSpace(string(out)))
	}
	// the raw node (rdisk) skips the buffer cache and is many times faster
	f, err := os.OpenFile("/dev/r"+id, os.O_RDWR, 0)
	if errors.Is(err, os.ErrPermission) {
		// not root, or root that macOS privacy protection keeps off removable drives
		// (a root process started through osascript's password prompt): authopen asks
		emit(Event{Phase: "auth", Log: "Asking for your password"})
		f, err = authOpen("/dev/r" + id)
	}
	if err != nil {
		return nil, fmt.Errorf("open /dev/r%s: %w", id, err)
	}
	size := info.TotalSize
	if size == 0 {
		size = info.Size
	}
	d := &device{File: f, Size: size}
	// File.Sync is fcntl(F_FULLFSYNC), which a raw disk node refuses with ENOTTY. Writes to
	// rdisk bypass the buffer cache; fsync is the most the node takes, and may refuse too.
	d.sync = func() error {
		err := syscall.Fsync(int(f.Fd()))
		if errors.Is(err, syscall.ENOTTY) || errors.Is(err, syscall.ENOTSUP) {
			return nil
		}
		return err
	}
	d.after = func(emit func(Event)) error {
		f.Close() // the open rdisk would keep the disk busy
		emit(Event{Log: "Ejecting " + id})
		if out, err := exec.Command("diskutil", "eject", "/dev/"+id).CombinedOutput(); err != nil {
			return fmt.Errorf("could not eject %s: %s", id, strings.TrimSpace(string(out)))
		}
		return nil
	}
	return d, nil
}

// authOpen opens path read-write through /usr/libexec/authopen, which asks for an
// administrator password in macOS's own dialog and passes the open descriptor back over a
// socket. The descriptor is not subject to the removable-drive privacy check, and the caller
// keeps its own access to the user's files (Downloads): no root process is needed.
func authOpen(path string) (*os.File, error) {
	fds, err := unix.Socketpair(unix.AF_UNIX, unix.SOCK_STREAM, 0)
	if err != nil {
		return nil, err
	}
	defer unix.Close(fds[0])
	child := os.NewFile(uintptr(fds[1]), "authopen")
	cmd := exec.Command("/usr/libexec/authopen", "-stdoutpipe", "-o", strconv.Itoa(unix.O_RDWR), path)
	var stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = child, &stderr
	err = cmd.Start()
	child.Close()
	if err != nil {
		return nil, err
	}
	fd := -1
	buf, oob := make([]byte, 64), make([]byte, unix.CmsgSpace(4))
	for fd < 0 {
		n, oobn, _, _, rerr := unix.Recvmsg(fds[0], buf, oob, 0)
		if rerr != nil || n == 0 && oobn == 0 {
			break
		}
		msgs, _ := unix.ParseSocketControlMessage(oob[:oobn])
		for _, m := range msgs {
			if rights, err := unix.ParseUnixRights(&m); err == nil && len(rights) > 0 {
				fd = rights[0]
			}
		}
	}
	werr := cmd.Wait()
	if fd < 0 {
		msg := strings.TrimSpace(stderr.String())
		if msg == "" && werr != nil {
			msg = werr.Error()
		}
		return nil, fmt.Errorf("no access to the drive (password cancelled or refused): %s", msg)
	}
	return os.NewFile(uintptr(fd), path), nil
}
