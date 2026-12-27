package main

import (
	"os"
	"path/filepath"
	"testing"
	"time"

	"backpack/usbwriter/flash"
)

// The worker writes its result and exits at once: the follower must still see it.
func TestFollowReadsTheLastEvents(t *testing.T) {
	p := filepath.Join(t.TempDir(), "events.jsonl")
	f, err := os.Create(p)
	if err != nil {
		t.Fatal(err)
	}
	done, finished := make(chan struct{}), make(chan struct{})
	var got []flash.Event
	go func() { follow(p, done, func(e flash.Event) { got = append(got, e) }); close(finished) }()
	f.WriteString(`{"log":"one"}` + "\n" + `{"log":"tw`)
	time.Sleep(50 * time.Millisecond) // the follower has read this and sleeps
	f.WriteString(`o"}` + "\n" + `{"phase":"done","end":true}` + "\n")
	f.Close()
	close(done)
	<-finished
	if len(got) != 3 || got[1].Log != "two" || !got[2].End {
		t.Fatalf("got %+v", got)
	}
}
