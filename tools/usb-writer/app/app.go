package main

import (
	"bufio"
	"bytes"
	"context"
	"embed"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	"github.com/wailsapp/wails/v2/pkg/options/linux"
	"github.com/wailsapp/wails/v2/pkg/options/mac"
	"github.com/wailsapp/wails/v2/pkg/options/windows"
	wr "github.com/wailsapp/wails/v2/pkg/runtime"

	"backpack/usbwriter/flash"
)

//go:embed all:frontend/dist
var assets embed.FS

// appIcon is the Linux window icon (the Windows and macOS builds carry theirs in the package).
//
//go:embed build/appicon.png
var appIcon []byte

// App is bound to the window; its exported methods are callable from frontend/dist/app.js.
type App struct {
	ctx      context.Context
	mu       sync.Mutex
	running  bool
	closeMsg atomic.Bool // the "write in progress" dialog is showing
}

type Info struct {
	OS       string         `json:"os"`
	Version  string         `json:"version"`
	ISO      *flash.ISOInfo `json:"iso"`
	Elevated bool           `json:"elevated"`
}

type WriteRequest struct {
	ISO    string `json:"iso"`
	Device string `json:"device"`
	SizeGB int    `json:"sizeGB"`
	Keep   bool   `json:"keep"`
	// the chosen drive as the list showed it: the writer refuses a disk that no longer matches
	ExpectSize int64  `json:"expectSize"`
	ExpectID   string `json:"expectId"`
}

func (r WriteRequest) expect() flash.Expect { return flash.Expect{Size: r.ExpectSize, ID: r.ExpectID} }

// writing says whether a write job runs.
func (a *App) writing() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.running
}

// beforeClose keeps the window open while a write runs: closing it would kill the write
// (in-process on Windows and macOS) and leave a half-written drive.
func (a *App) beforeClose(ctx context.Context) (prevent bool) {
	if !a.writing() {
		return false
	}
	if a.closeMsg.CompareAndSwap(false, true) {
		go func() { // not on the UI thread that asked to close
			defer a.closeMsg.Store(false)
			wr.MessageDialog(ctx, wr.MessageDialogOptions{Type: wr.WarningDialog, Title: "Writing the drive",
				Message: "The drive is still being written. Wait until the write finishes, then close the window."})
		}()
	}
	return true
}

func (a *App) startup(ctx context.Context) { a.ctx = ctx }

func (a *App) Info() Info {
	return Info{OS: osName(), Version: version, ISO: findDefaultISO(), Elevated: elevated()}
}

func (a *App) Drives() ([]flash.Drive, error) {
	d, err := flash.ListDrives()
	if d == nil {
		d = []flash.Drive{}
	}
	return d, err
}

func (a *App) PickISO() (*flash.ISOInfo, error) {
	p, err := wr.OpenFileDialog(a.ctx, wr.OpenDialogOptions{
		Title: "Choose the Backpack ISO image",
		Filters: []wr.FileFilter{
			{DisplayName: "ISO images (*.iso)", Pattern: "*.iso"},
			{DisplayName: "All files", Pattern: "*"},
		},
	})
	if err != nil || p == "" {
		return nil, err
	}
	info := flash.InspectISO(p)
	return &info, nil
}

func (a *App) Inspect(path string) flash.ISOInfo { return flash.InspectISO(path) }

// args is the command line for r; withExpect adds the chosen drive's identity (the worker's
// copy; the command shown to the user stays short and is checked against the drive list).
func (a *App) args(r WriteRequest, withExpect bool) []string {
	args := []string{"--iso", r.ISO}
	if withExpect && r.ExpectSize > 0 {
		args = append(args, "--expect-size", strconv.FormatInt(r.ExpectSize, 10))
	}
	if withExpect && r.ExpectID != "" {
		args = append(args, "--expect-id", r.ExpectID)
	}
	if r.Keep {
		args = append(args, "--keep-persistence")
	} else {
		args = append(args, "--size", fmt.Sprintf("%dG", r.SizeGB))
	}
	return append(args, r.Device)
}

// Command is the equivalent command line, shown in the Run row.
func (a *App) Command(r WriteRequest) string {
	parts := []string{"backpack-usb-writer"}
	for _, s := range a.args(r, false) {
		parts = append(parts, shellQuote(s))
	}
	return strings.Join(parts, " ")
}

func shellQuote(s string) string {
	if s != "" && !strings.ContainsAny(s, " '\"$`\\!*?&;|<>()[]{}#~") || runtime.GOOS == "windows" && !strings.ContainsAny(s, " ") {
		return s
	}
	if runtime.GOOS == "windows" {
		return `"` + s + `"`
	}
	return "'" + strings.ReplaceAll(s, "'", `'\''`) + "'"
}

func (a *App) emit(e flash.Event) { wr.EventsEmit(a.ctx, "job", e) }

// Write starts the job; progress arrives as "job" events. Without root/Administrator the
// work runs in a second, elevated copy of this program (pkexec on Linux, the macOS password
// prompt), which reports through a JSON-lines file this process follows.
func (a *App) Write(r WriteRequest) error {
	a.mu.Lock()
	if a.running {
		a.mu.Unlock()
		return errors.New("a write is already running")
	}
	a.running = true
	a.mu.Unlock()
	if r.SizeGB < 1 {
		r.SizeGB = 5
	}
	go func() {
		defer func() { a.mu.Lock(); a.running = false; a.mu.Unlock() }()
		if inProcess() {
			flash.Run(flash.Options{ISO: r.ISO, Device: r.Device, Persist: int64(r.SizeGB) << 30, Keep: r.Keep, Expect: r.expect()}, a.emit)
			return
		}
		a.runElevated(r)
	}()
	return nil
}

func (a *App) runElevated(r WriteRequest) {
	// /tmp, not the per-user $TMPDIR under /var/folders: the root worker must create and
	// append to files here whatever the user's temp folder allows it
	base := ""
	if runtime.GOOS == "darwin" {
		base = "/tmp"
	}
	dir, err := os.MkdirTemp(base, "backpack-usb-writer-")
	if err != nil {
		a.emit(flash.Event{Error: err.Error(), End: true})
		return
	}
	defer os.RemoveAll(dir)
	// Both files exist before the worker starts and are world-writable, so a root worker with
	// a strict umask still appends to files this process can read.
	os.Chmod(dir, 0o755)
	status := filepath.Join(dir, "events.jsonl")
	output := filepath.Join(dir, "output.log")
	for _, p := range []string{status, output} {
		if err := os.WriteFile(p, nil, 0o666); err != nil {
			a.emit(flash.Event{Error: err.Error(), End: true})
			return
		}
		os.Chmod(p, 0o666)
	}
	exe, err := os.Executable()
	if err != nil {
		a.emit(flash.Event{Error: err.Error(), End: true})
		return
	}
	args := append([]string{"--yes", "--json", status}, a.args(r, true)...)
	a.emit(flash.Event{Phase: "auth", Log: "Asking for your password"})

	done := make(chan struct{})
	ended := false
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		follow(status, done, func(e flash.Event) { ended = ended || e.End; a.emit(e) })
	}()
	cancelled, err := elevate(exe, args, output)
	close(done)
	wg.Wait()
	switch {
	case ended:
	case cancelled:
		a.emit(flash.Event{Error: "Authentication was cancelled. Nothing was written.", End: true})
	default:
		// the worker ended without a result: show what it printed and how it exited
		msg := "the writer stopped without reporting a result"
		if b, rerr := os.ReadFile(output); rerr != nil {
			a.emit(flash.Event{Log: "worker output unreadable: " + rerr.Error()})
		} else if len(bytes.TrimSpace(b)) > 0 {
			for _, l := range strings.Split(strings.TrimSpace(string(b)), "\n") {
				a.emit(flash.Event{Log: "worker: " + l})
			}
		}
		if err != nil && err.Error() != "" {
			msg += " (" + err.Error() + ")"
		}
		a.emit(flash.Event{Error: msg, End: true})
	}
}

// follow passes on the events the worker appends to the status file, until done is closed and
// everything written before that is read: the worker's last events carry the result.
func follow(path string, done <-chan struct{}, emit func(flash.Event)) {
	f, err := os.Open(path)
	if err != nil {
		return
	}
	defer f.Close()
	rd := bufio.NewReader(f)
	part, finished := "", false
	for {
		line, err := rd.ReadString('\n')
		part += line
		if err == nil {
			var e flash.Event
			if json.Unmarshal([]byte(part), &e) == nil {
				emit(e)
			}
			part = ""
			continue
		}
		if finished {
			return
		}
		select {
		case <-done:
			finished = true // read once more: its last events may have come in since the read above
		case <-time.After(150 * time.Millisecond):
		}
	}
}

func osName() string {
	switch runtime.GOOS {
	case "darwin":
		return "macOS"
	case "windows":
		return "Windows"
	}
	return "Linux"
}

func runGUI() error {
	app := &App{}
	// Windows and macOS get a dark title bar below; GTK takes its dark variant from the theme
	// name. A theme the user chose explicitly is kept.
	if runtime.GOOS == "linux" && os.Getenv("GTK_THEME") == "" {
		os.Setenv("GTK_THEME", "Adwaita:dark")
	}
	return wails.Run(&options.App{
		Title:            "Backpack USB Writer",
		Width:            560,
		Height:           780,
		MinWidth:         480,
		MinHeight:        660,
		BackgroundColour: &options.RGBA{R: 7, G: 9, B: 10, A: 255},
		AssetServer:      &assetserver.Options{Assets: assets},
		OnStartup:        app.startup,
		OnBeforeClose:    app.beforeClose,
		Bind:             []interface{}{app},
		DragAndDrop:      &options.DragAndDrop{EnableFileDrop: true},
		Windows:          &windows.Options{Theme: windows.Dark},
		Mac: &mac.Options{
			Appearance: mac.NSAppearanceNameDarkAqua,
			About:      &mac.AboutInfo{Title: "Backpack USB Writer", Message: "Writes Backpack Live to a USB drive. " + version},
		},
		Linux: &linux.Options{ProgramName: "backpack-usb-writer", Icon: appIcon},
	})
}
