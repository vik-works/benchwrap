// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"testing"
	"time"
)

func windows(t *testing.T, s string) []Window {
	t.Helper()
	w, err := ParseWindows(s)
	mustOK(t, err)
	return w
}

func TestClientLimits(t *testing.T) {
	c := newClock()
	l := NewLimits(windows(t, "3/10m,10/24h"), windows(t, "1000/1h"), c.now)
	for i := 0; i < 3; i++ {
		if ok, _ := l.AllowClient("203.0.113.7"); !ok {
			t.Fatalf("report %d refused", i+1)
		}
	}
	ok, wait := l.AllowClient("203.0.113.7")
	if ok || wait <= 0 || wait > 10*time.Minute {
		t.Fatalf("4th within 10 min: ok=%v wait=%v", ok, wait)
	}
	if ok, _ := l.AllowClient("198.51.100.1"); !ok {
		t.Fatal("another client is limited too")
	}
	// the day: 3 per 10 min, until 10
	n := 3
	for i := 0; i < 20; i++ {
		c.add(11 * time.Minute)
		for j := 0; j < 3; j++ {
			if ok, _ := l.AllowClient("203.0.113.7"); ok {
				n++
			}
		}
	}
	if n != 10 {
		t.Fatalf("admitted %d in a day, want 10", n)
	}
	c.add(24 * time.Hour)
	if ok, _ := l.AllowClient("203.0.113.7"); !ok {
		t.Fatal("still limited a day later")
	}
}

func TestIPv6CountsPer64(t *testing.T) {
	c := newClock()
	l := NewLimits(windows(t, "2/10m"), windows(t, "1000/1h"), c.now)
	l.AllowClient("2001:db8:1:2::1")
	l.AllowClient("2001:db8:1:2::ffff")
	if ok, _ := l.AllowClient("2001:db8:1:2:abcd::9"); ok {
		t.Fatal("same /64 not limited")
	}
	if ok, _ := l.AllowClient("2001:db8:1:3::1"); !ok {
		t.Fatal("another /64 limited")
	}
}

func TestSaltRotationForgetsClients(t *testing.T) {
	c := newClock()
	l := NewLimits(windows(t, "1/48h"), windows(t, "1000/1h"), c.now)
	l.AllowClient("203.0.113.7")
	salt := l.salt
	if ok, _ := l.AllowClient("203.0.113.7"); ok {
		t.Fatal("not limited")
	}
	c.add(24 * time.Hour)
	l.Prune()
	if l.salt == salt || len(l.clients) != 0 {
		t.Fatal("salt not rotated / clients kept")
	}
}

func TestGlobalMute(t *testing.T) {
	c := newClock()
	l := NewLimits(windows(t, "100/1h"), windows(t, "3/1h,5/24h"), c.now)
	for i := 0; i < 3; i++ {
		if ok, _, _ := l.AllowGlobal(); !ok {
			t.Fatal("refused early")
		}
		c.add(time.Minute)
	}
	ok, just, until := l.AllowGlobal()
	if ok || !just || !until.Equal(c.t.Add(-3*time.Minute+time.Hour)) {
		t.Fatalf("4th: ok=%v just=%v until=%v", ok, just, until)
	}
	ok, just, _ = l.AllowGlobal()
	if ok || just {
		t.Fatal("the mute notice would be posted twice")
	}
	c.add(time.Hour)
	if ok, _, _ := l.AllowGlobal(); !ok {
		t.Fatal("still muted after the hour")
	}
}

func TestDuplicates(t *testing.T) {
	c := newClock()
	l := NewLimits(windows(t, "100/1h"), windows(t, "100/1h"), c.now)
	l.RememberText("The diagram does not load")
	if !l.IsDup("the  diagram does\nnot load ") {
		t.Fatal("near-identical copy not caught")
	}
	if l.IsDup("The diagram does not load at all") {
		t.Fatal("different text taken for a duplicate")
	}
	c.add(25 * time.Hour)
	l.Prune() // rotates the address salt; text fingerprints keep their own key
	if l.IsDup("The diagram does not load") {
		t.Fatal("duplicate kept beyond 24 h")
	}
	l.RememberText("again")
	c.add(24*time.Hour + time.Minute)
	l.Prune()
	if len(l.dups) != 0 {
		t.Fatal("expired fingerprints kept")
	}
}

func TestClientIP(t *testing.T) {
	tr, err := ParseTrusted("127.0.0.1,::1,10.88.0.0/24")
	mustOK(t, err)
	for _, c := range []struct {
		remote string
		xff    []string
		want   string
	}{
		{"203.0.113.9:5000", []string{"1.2.3.4"}, "203.0.113.9"},                         // untrusted peer: header ignored
		{"127.0.0.1:5000", []string{"1.2.3.4, 198.51.100.5, 10.88.0.1"}, "198.51.100.5"}, // right-most untrusted
		{"127.0.0.1:5000", []string{"6.6.6.6", "198.51.100.5"}, "198.51.100.5"},          // several headers
		{"[::1]:5000", nil, "::1"},
		{"127.0.0.1:5000", []string{"10.88.0.1"}, "10.88.0.1"},
	} {
		if got := tr.ClientIP(c.remote, c.xff); got != c.want {
			t.Errorf("ClientIP(%s, %v) = %s, want %s", c.remote, c.xff, got, c.want)
		}
	}
}

func TestParseWindows(t *testing.T) {
	for _, bad := range []string{"", "3", "x/10m", "3/x", "0/1h", "3/-1m"} {
		if _, err := ParseWindows(bad); err == nil {
			t.Errorf("ParseWindows(%q) accepted", bad)
		}
	}
}
