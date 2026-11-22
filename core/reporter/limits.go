// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"fmt"
	"net"
	"net/netip"
	"strconv"
	"strings"
	"sync"
	"time"
)

// Window: at most N events per D (sliding).
type Window struct {
	N int
	D time.Duration
}

// ParseWindows reads "3/10m,10/24h".
func ParseWindows(s string) ([]Window, error) {
	var ws []Window
	for _, part := range strings.Split(s, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		n, d, ok := strings.Cut(part, "/")
		if !ok {
			return nil, fmt.Errorf("limit %q: want <count>/<duration>", part)
		}
		c, err := strconv.Atoi(n)
		if err != nil || c < 1 {
			return nil, fmt.Errorf("limit %q: bad count", part)
		}
		dur, err := time.ParseDuration(d)
		if err != nil || dur <= 0 {
			return nil, fmt.Errorf("limit %q: bad duration", part)
		}
		ws = append(ws, Window{c, dur})
	}
	if len(ws) == 0 {
		return nil, fmt.Errorf("no limits in %q", s)
	}
	return ws, nil
}

func longest(ws []Window) time.Duration {
	var m time.Duration
	for _, w := range ws {
		m = max(m, w.D)
	}
	return m
}

// admit prunes ts to the longest window and, if every window has room, records now. Otherwise it reports when the
// first event leaves the fullest window (the time it has room again).
func admit(ts []time.Time, ws []Window, now time.Time) ([]time.Time, bool, time.Time) {
	keep := ts[:0]
	horizon := now.Add(-longest(ws))
	for _, t := range ts {
		if t.After(horizon) {
			keep = append(keep, t)
		}
	}
	var until time.Time
	for _, w := range ws {
		from := now.Add(-w.D)
		in := 0
		var oldest time.Time
		for _, t := range keep { // sorted: oldest first
			if t.After(from) {
				if in == 0 {
					oldest = t
				}
				in++
			}
		}
		if in >= w.N {
			// room again when the oldest event in the window leaves it
			if free := oldest.Add(w.D); free.After(until) {
				until = free
			}
		}
	}
	if !until.IsZero() {
		return keep, false, until
	}
	return append(keep, now), true, time.Time{}
}

const maxClients = 50_000

// Limits holds everything abuse control needs, in memory only: per-client timestamps keyed by a salted hash of the
// client's address (the salt is random and replaced every SaltEvery, which also forgets every client), the global
// timestamps, the mute state, and fingerprints of the texts relayed in the last DupFor.
type Limits struct {
	Client, Global []Window
	DupFor         time.Duration
	SaltEvery      time.Duration
	now            func() time.Time

	mu         sync.Mutex
	salt       [32]byte // client addresses; rotated
	textSalt   [32]byte // text fingerprints; per process (a rotation must not forget the last 24 h of texts)
	saltAt     time.Time
	clients    map[[16]byte][]time.Time
	global     []time.Time
	mutedUntil time.Time
	dups       map[[32]byte]time.Time
}

func NewLimits(client, global []Window, now func() time.Time) *Limits {
	l := &Limits{Client: client, Global: global, DupFor: 24 * time.Hour, SaltEvery: 24 * time.Hour, now: now,
		dups: map[[32]byte]time.Time{}}
	if _, err := rand.Read(l.textSalt[:]); err != nil {
		panic(err)
	}
	l.rotateLocked(now())
	return l
}

func (l *Limits) rotateLocked(now time.Time) {
	if _, err := rand.Read(l.salt[:]); err != nil {
		panic(err)
	}
	l.saltAt = now
	l.clients = map[[16]byte][]time.Time{}
}

// clientKey: HMAC(salt, address); IPv6 addresses count per /64 (one subscriber's prefix).
func (l *Limits) clientKey(ip string) [16]byte {
	norm := ip
	if a, err := netip.ParseAddr(ip); err == nil {
		a = a.Unmap()
		if a.Is6() {
			p, _ := a.Prefix(64)
			norm = p.String()
		} else {
			norm = a.String()
		}
	}
	h := hmac.New(sha256.New, l.salt[:])
	h.Write([]byte(norm))
	var k [16]byte
	copy(k[:], h.Sum(nil))
	return k
}

func (l *Limits) maybeRotateLocked(now time.Time) {
	if now.Sub(l.saltAt) >= l.SaltEvery {
		l.rotateLocked(now)
	}
}

// AllowClient counts one attempt of the client at ip; false (and when to try again) beyond its limits.
func (l *Limits) AllowClient(ip string) (bool, time.Duration) {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.now()
	l.maybeRotateLocked(now)
	k := l.clientKey(ip)
	ts, known := l.clients[k]
	if !known && len(l.clients) >= maxClients {
		l.pruneClientsLocked(now)
		if len(l.clients) >= maxClients {
			return false, time.Minute
		}
	}
	ts, ok, until := admit(ts, l.Client, now)
	l.clients[k] = ts
	if !ok {
		return false, until.Sub(now)
	}
	return true, 0
}

// textKey: a keyed fingerprint of the text, normalised (case, whitespace), so trivially varied copies match too.
func (l *Limits) textKey(text string) [32]byte {
	norm := strings.Join(strings.Fields(strings.ToLower(text)), " ")
	h := hmac.New(sha256.New, l.textSalt[:])
	h.Write([]byte("text\x00" + norm))
	var k [32]byte
	copy(k[:], h.Sum(nil))
	return k
}

// IsDup: the same text was relayed in the last DupFor.
func (l *Limits) IsDup(text string) bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	exp, ok := l.dups[l.textKey(text)]
	return ok && l.now().Before(exp)
}

// RememberText records a relayed text for the duplicate check.
func (l *Limits) RememberText(text string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.dups[l.textKey(text)] = l.now().Add(l.DupFor)
}

// AllowGlobal counts one report towards the room's budget. Beyond it the reporter is muted until the budget has
// room again; justMuted is true for the one call that crossed the line (it posts the notice).
func (l *Limits) AllowGlobal() (ok, justMuted bool, until time.Time) {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.now()
	if now.Before(l.mutedUntil) {
		return false, false, l.mutedUntil
	}
	var admitted bool
	l.global, admitted, until = admit(l.global, l.Global, now)
	if admitted {
		return true, false, time.Time{}
	}
	l.mutedUntil = until
	return false, true, until
}

func (l *Limits) pruneClientsLocked(now time.Time) {
	horizon := now.Add(-longest(l.Client))
	for k, ts := range l.clients {
		if len(ts) == 0 || !ts[len(ts)-1].After(horizon) {
			delete(l.clients, k)
		}
	}
}

// Prune forgets what no limit needs any more (and rotates the salt when it is due).
func (l *Limits) Prune() {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.now()
	l.maybeRotateLocked(now)
	l.pruneClientsLocked(now)
	for k, exp := range l.dups {
		if !now.Before(exp) {
			delete(l.dups, k)
		}
	}
}

// Trusted is the list of proxies whose X-Forwarded-For is believed.
type Trusted []netip.Prefix

func ParseTrusted(s string) (Trusted, error) {
	var t Trusted
	for _, p := range strings.Split(s, ",") {
		p = strings.TrimSpace(p)
		if p == "" {
			continue
		}
		if !strings.Contains(p, "/") {
			a, err := netip.ParseAddr(p)
			if err != nil {
				return nil, fmt.Errorf("trusted proxy %q: %w", p, err)
			}
			t = append(t, netip.PrefixFrom(a.Unmap(), a.Unmap().BitLen()))
			continue
		}
		pre, err := netip.ParsePrefix(p)
		if err != nil {
			return nil, fmt.Errorf("trusted proxy %q: %w", p, err)
		}
		t = append(t, pre.Masked())
	}
	return t, nil
}

func (t Trusted) has(ip string) bool {
	a, err := netip.ParseAddr(strings.TrimSpace(ip))
	if err != nil {
		return false
	}
	a = a.Unmap()
	for _, p := range t {
		if p.Contains(a) {
			return true
		}
	}
	return false
}

// ClientIP: the peer, or, when the peer is a trusted proxy, the right-most X-Forwarded-For hop that is not trusted
// (the same rule as the lobby's).
func (t Trusted) ClientIP(remoteAddr string, xff []string) string {
	peer, _, err := net.SplitHostPort(remoteAddr)
	if err != nil {
		peer = remoteAddr
	}
	if !t.has(peer) {
		return peer
	}
	var hops []string
	for _, h := range strings.Split(strings.Join(xff, ","), ",") {
		if h = strings.TrimSpace(h); h != "" {
			hops = append(hops, h)
		}
	}
	for i := len(hops) - 1; i >= 0; i-- {
		if !t.has(hops[i]) {
			return hops[i]
		}
	}
	if len(hops) > 0 {
		return hops[0]
	}
	return peer
}
