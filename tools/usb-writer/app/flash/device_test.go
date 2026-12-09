package flash

import (
	"strings"
	"testing"
)

func TestCheckTarget(t *testing.T) {
	drives := []Drive{{Path: "/dev/sdb", Name: "SanDisk Ultra", Size: 32 << 30, ID: "4C530001"}}
	ok := []Expect{{}, {Size: 32 << 30}, {ID: "4C530001"}, {Size: 32 << 30, ID: "4C530001"}}
	for _, e := range ok {
		if _, err := checkTarget(drives, "/dev/sdb", e, samePath); err != nil {
			t.Errorf("%+v refused: %v", e, err)
		}
	}
	// a swapped stick (or a backup SSD that took the path) is refused
	for _, e := range []Expect{{Size: 64 << 30}, {ID: "OTHER"}, {Size: 32 << 30, ID: "OTHER"}} {
		_, err := checkTarget(drives, "/dev/sdb", e, samePath)
		if err == nil || !strings.Contains(err.Error(), "no longer the drive you chose") {
			t.Errorf("%+v accepted or wrong error: %v", e, err)
		}
	}
	// a disk the list does not offer (internal, system) is refused even without Expect
	if _, err := checkTarget(drives, "/dev/sda", Expect{}, samePath); err == nil {
		t.Error("unlisted disk accepted")
	}
	if _, err := checkTarget([]Drive{{Path: `\\.\PhysicalDrive2`}}, `\\.\physicaldrive2`, Expect{}, strings.EqualFold); err != nil {
		t.Errorf("case-insensitive path: %v", err)
	}
}
