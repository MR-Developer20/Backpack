package flash

import (
	"os"
	"strings"
	"testing"
)

// TestLoopDevice writes a real block device the way a USB stick is written: unmount, exclusive
// open, partition re-read. It needs root and an attached loop device:
//
//	BACKPACK_TEST_LOOP=$(sudo losetup -f --show disk.img) sudo -E go test -run LoopDevice ./flash
func TestLoopDevice(t *testing.T) {
	dev := os.Getenv("BACKPACK_TEST_LOOP")
	if dev == "" {
		t.Skip("BACKPACK_TEST_LOOP is not set")
	}
	e2fsckPath(t)
	allowLoop = true
	defer func() { allowLoop = false }()
	iso := fakeISO(t, 40000, 0xAB)
	var log []string
	emit := func(e Event) {
		if e.Log != "" {
			log = append(log, e.Log)
		}
	}
	if err := Run(Options{ISO: iso, Device: dev, Persist: 300 << 20}, emit); err != nil {
		t.Fatalf("fresh: %v\n%s", err, strings.Join(log, "\n"))
	}
	uuid := partitionUUID(t, dev, 40960, 300<<20/512)
	if uuid == "" {
		t.Fatal("no filesystem UUID after the fresh write")
	}
	if err := Run(Options{ISO: fakeISO(t, 38000, 0xCD), Device: dev, Keep: true}, emit); err != nil {
		t.Fatalf("keep: %v\n%s", err, strings.Join(log, "\n"))
	}
	if got := partitionUUID(t, dev, 40960, 300<<20/512); got != uuid {
		t.Fatalf("persistence UUID %q after keep, was %q", got, uuid)
	}
	t.Log(strings.Join(log, "\n"))
}

func TestParseDiskAncestors(t *testing.T) {
	// lsblk -nlpso NAME,TYPE for / on LVM on LUKS, on btrfs, and on RAID1
	cases := map[string][]string{
		"/dev/mapper/vg-root lvm\n/dev/mapper/luks-1234 crypt\n/dev/nvme0n1p3 part\n/dev/nvme0n1 disk\n": {"/dev/nvme0n1"},
		"/dev/sda3 part\n/dev/sda disk\n":                                                {"/dev/sda"},
		"/dev/md0 raid1\n/dev/sda1 part\n/dev/sda disk\n/dev/sdb1 part\n/dev/sdb disk\n": {"/dev/sda", "/dev/sdb"},
		"": nil,
	}
	for in, want := range cases {
		if got := parseDiskAncestors(in); strings.Join(got, ",") != strings.Join(want, ",") {
			t.Errorf("%q: got %v, want %v", in, got, want)
		}
	}
}

func TestParseSwaps(t *testing.T) {
	in := "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n/dev/dm-1  partition\t8388604\t0\t-2\n/swap\\040file file 1024 0 -3\n"
	if got := strings.Join(parseSwaps(in), ","); got != "/dev/dm-1,/swap file" {
		t.Fatalf("got %q", got)
	}
}

func TestFilterDrivesOldLsblk(t *testing.T) {
	// util-linux < 2.37: MOUNTPOINT (one string) instead of MOUNTPOINTS
	out := `{"blockdevices":[
	 {"name":"sda","path":"/dev/sda","size":512110190592,"tran":"usb","rm":false,"hotplug":true,"type":"disk","serial":"SSD1","children":[
	   {"name":"sda1","path":"/dev/sda1","type":"part","mountpoint":"/boot/efi"}]},
	 {"name":"sdb","path":"/dev/sdb","size":32017047552,"model":"Ultra Fit","vendor":"SanDisk ","tran":"usb","rm":true,"type":"disk","serial":"4C53","children":[
	   {"name":"sdb1","path":"/dev/sdb1","type":"part","label":"persistence","mountpoint":"/media/u/persistence"}]}]}`
	devs, err := parseLsblk([]byte(out))
	if err != nil {
		t.Fatal(err)
	}
	got := filterDrives(devs, map[string]bool{"/dev/sda": true}) // sda holds /boot/efi: a system disk
	if len(got) != 1 || got[0].Path != "/dev/sdb" || got[0].ID != "4C53" || !got[0].Persistence ||
		strings.Join(got[0].Mounted, ",") != "/dev/sdb1" || got[0].Name != "SanDisk Ultra Fit" {
		t.Fatalf("got %+v", got)
	}
	if why := inUse(devs[0]); !strings.Contains(why, "/boot/efi") {
		t.Fatalf("system mount not caught: %q", why)
	}
}
