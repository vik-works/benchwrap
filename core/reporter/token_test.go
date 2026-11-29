// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"encoding/base64"
	"testing"
	"time"
)

// clock is a settable time for tests.
type clock struct{ t time.Time }

func (c *clock) now() time.Time      { return c.t }
func (c *clock) add(d time.Duration) { c.t = c.t.Add(d) }
func newClock() *clock               { return &clock{time.Date(2026, 11, 22, 12, 0, 0, 0, time.UTC)} }
func mustOK(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}
func mustBe(t *testing.T, got, want error) {
	t.Helper()
	if got != want {
		t.Fatalf("got %v, want %v", got, want)
	}
}

func TestTokenLifecycle(t *testing.T) {
	c := newClock()
	tk := NewTokens(3*time.Second, time.Hour, c.now)

	a := tk.Issue()
	c.add(time.Second)
	mustBe(t, tk.Check(a), errTokenFresh) // too fresh, and now spent
	c.add(5 * time.Second)
	mustBe(t, tk.Check(a), errTokenReused) // waiting does not revive it

	b := tk.Issue()
	c.add(4 * time.Second)
	mustOK(t, tk.Check(b))
	mustBe(t, tk.Check(b), errTokenReused) // once only

	old := tk.Issue()
	c.add(time.Hour + time.Second)
	mustBe(t, tk.Check(old), errTokenExpired)
}

func TestTokenForgedOrForeign(t *testing.T) {
	c := newClock()
	tk := NewTokens(3*time.Second, time.Hour, c.now)
	other := NewTokens(3*time.Second, time.Hour, c.now) // another process start: another secret
	foreign := other.Issue()
	good := tk.Issue()
	c.add(10 * time.Second)

	mustBe(t, tk.Check(foreign), errTokenInvalid)
	mustBe(t, tk.Check(""), errTokenInvalid)
	mustBe(t, tk.Check("not a token"), errTokenInvalid)
	raw, _ := base64.RawURLEncoding.DecodeString(good)
	raw[3] ^= 1 // an earlier issue time, signature unchanged
	mustBe(t, tk.Check(base64.RawURLEncoding.EncodeToString(raw)), errTokenInvalid)
	raw[3] ^= 1
	mustOK(t, tk.Check(base64.RawURLEncoding.EncodeToString(raw)))
}

func TestTokenPrune(t *testing.T) {
	c := newClock()
	tk := NewTokens(0, time.Minute, c.now)
	mustOK(t, tk.Check(tk.Issue()))
	c.add(2 * time.Minute)
	tk.Prune()
	if len(tk.used) != 0 {
		t.Fatalf("used tokens kept after expiry: %d", len(tk.used))
	}
}
