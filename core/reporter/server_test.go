// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

type fakeMatrix struct {
	mu     sync.Mutex
	events []map[string]any
	paths  []string
	fail   int // answer the next n requests with 502
	srv    *httptest.Server
	t      *testing.T
}

func newFakeMatrix(t *testing.T) *fakeMatrix {
	f := &fakeMatrix{t: t}
	f.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		defer f.mu.Unlock()
		if f.fail > 0 {
			f.fail--
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		if r.Method != http.MethodPut {
			t.Errorf("method %s", r.Method)
		}
		if got := r.Header.Get("Authorization"); got != "Bearer secret-token" {
			t.Errorf("authorization %q", got)
		}
		if ct := r.Header.Get("Content-Type"); ct != "application/json" {
			t.Errorf("content type %q", ct)
		}
		f.paths = append(f.paths, r.URL.Path)
		var ev map[string]any
		body, _ := io.ReadAll(r.Body)
		if err := json.Unmarshal(body, &ev); err != nil {
			t.Errorf("body: %v", err)
		}
		f.events = append(f.events, ev)
		_, _ = w.Write([]byte(`{"event_id":"$x"}`))
	}))
	t.Cleanup(f.srv.Close)
	return f
}

func (f *fakeMatrix) got() ([]map[string]any, []string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]map[string]any(nil), f.events...), append([]string(nil), f.paths...)
}

type rig struct {
	c      *clock
	srv    *Server
	h      http.Handler
	relay  *Relay
	matrix *fakeMatrix
	stats  *Stats
}

func newRig(t *testing.T, client, global string) *rig {
	m := newFakeMatrix(t)
	c := newClock()
	stats := NewStats()
	relay := NewRelay(m.srv.URL, "!ops:test.local", "secret-token", 8, stats)
	relay.Backoff, relay.MaxBackoff = 10*time.Millisecond, 20*time.Millisecond
	trusted, _ := ParseTrusted("127.0.0.1,::1")
	s := NewServer(NewTokens(3*time.Second, time.Hour, c.now), NewLimits(windows(t, client), windows(t, global), c.now),
		relay, trusted, stats, 4, c.now)
	return &rig{c: c, srv: s, h: s.Handler(), relay: relay, matrix: m, stats: stats}
}

func (r *rig) token(t *testing.T) string {
	rec := httptest.NewRecorder()
	r.h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/token", nil))
	if rec.Code != 200 {
		t.Fatalf("token: %d", rec.Code)
	}
	var d struct{ Token string }
	mustOK(t, json.Unmarshal(rec.Body.Bytes(), &d))
	return d.Token
}

func (r *rig) post(body string, ip string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodPost, "/report", strings.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	req.RemoteAddr = "127.0.0.1:40000"
	req.Header.Set("X-Forwarded-For", ip)
	rec := httptest.NewRecorder()
	r.h.ServeHTTP(rec, req)
	return rec
}

func report(text, token, website string) string {
	b, _ := json.Marshal(map[string]any{"text": text, "token": token, "website": website,
		"context": map[string]string{"model": "ife", "view": "diagram", "version": "abc123"}})
	return string(b)
}

// drain delivers what is queued (the relay's loop, run synchronously).
func (r *rig) drain(t *testing.T) {
	for {
		select {
		case msg := <-r.relay.Queue:
			mustOK(t, r.relay.Deliver(context.Background(), msg))
		default:
			return
		}
	}
}

func TestEndToEndOneNotice(t *testing.T) {
	r := newRig(t, "3/10m", "30/1h")
	tok := r.token(t)
	r.c.add(5 * time.Second)
	rec := r.post(report("The diagram is blank. @room see https://evil.example <b>x</b>", tok, ""), "198.51.100.5")
	if rec.Code != http.StatusAccepted {
		t.Fatalf("status %d: %s", rec.Code, rec.Body)
	}
	r.drain(t)
	evs, paths := r.matrix.got()
	if len(evs) != 1 {
		t.Fatalf("%d events", len(evs))
	}
	if !strings.HasPrefix(paths[0], "/_matrix/client/v3/rooms/!ops:test.local/send/m.room.message/bwr-") {
		t.Errorf("path %s", paths[0])
	}
	ev := evs[0]
	if len(ev) != 3 || ev["msgtype"] != "m.notice" {
		t.Errorf("event keys: %v", ev)
	}
	if m, ok := ev["m.mentions"].(map[string]any); !ok || len(m) != 0 {
		t.Errorf("m.mentions not empty: %v", ev["m.mentions"])
	}
	if _, has := ev["format"]; has {
		t.Error("format set")
	}
	body := ev["body"].(string)
	want := Header + "\nmodel: ife · view: diagram · app: abc123\n\nThe diagram is blank. ＠room see hxxps[:]//evil[.]example <b>x</b>"
	if body != want {
		t.Errorf("body:\n%s\nwant:\n%s", body, want)
	}
}

func TestRetryKeepsTxnID(t *testing.T) {
	r := newRig(t, "3/10m", "30/1h")
	r.matrix.fail = 2
	mustOK(t, r.relay.Deliver(context.Background(), "hello"))
	evs, _ := r.matrix.got()
	if len(evs) != 1 {
		t.Fatalf("%d events after retries", len(evs))
	}
}

func TestPermanentFailureStops(t *testing.T) {
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		calls++
		w.WriteHeader(http.StatusForbidden)
		_, _ = w.Write([]byte(`{"errcode":"M_FORBIDDEN"}`))
	}))
	defer srv.Close()
	rl := NewRelay(srv.URL, "!r:x", "t", 1, NewStats())
	rl.Backoff = time.Millisecond
	err := rl.Deliver(context.Background(), "x")
	if err == nil || calls != 1 || !strings.Contains(err.Error(), "M_FORBIDDEN") || strings.Contains(err.Error(), "Bearer") {
		t.Fatalf("calls=%d err=%v", calls, err)
	}
}

func TestSilentDrops(t *testing.T) {
	r := newRig(t, "100/10m", "100/1h")
	text := "Something is wrong with the tree"

	// honeypot
	tok := r.token(t)
	r.c.add(5 * time.Second)
	if rec := r.post(report(text, tok, "http://spam"), "198.51.100.5"); rec.Code != 202 {
		t.Fatalf("honeypot: %d", rec.Code)
	}
	// too fresh
	tok = r.token(t)
	r.c.add(time.Second)
	if rec := r.post(report(text, tok, ""), "198.51.100.5"); rec.Code != 202 {
		t.Fatalf("fresh: %d", rec.Code)
	}
	// no / forged token
	if rec := r.post(report(text, "", ""), "198.51.100.5"); rec.Code != 202 {
		t.Fatalf("no token: %d", rec.Code)
	}
	r.drain(t)
	if evs, _ := r.matrix.got(); len(evs) != 0 {
		t.Fatalf("relayed %d bot reports", len(evs))
	}
	// a real one, then its duplicate (fresh token, other address)
	tok = r.token(t)
	r.c.add(5 * time.Second)
	r.post(report(text, tok, ""), "198.51.100.5")
	tok = r.token(t)
	r.c.add(5 * time.Second)
	if rec := r.post(report("  something is WRONG with the tree ", tok, ""), "203.0.113.1"); rec.Code != 202 {
		t.Fatalf("dup: %d", rec.Code)
	}
	r.drain(t)
	if evs, _ := r.matrix.got(); len(evs) != 1 {
		t.Fatalf("relayed %d, want 1", len(evs))
	}
	n := r.stats.Take()
	if n["dropped-bot-honeypot"] != 1 || n["dropped-bot-token-too-fresh"] != 1 || n["dropped-bot-token-invalid"] != 1 ||
		n["dropped-dup"] != 1 || n["accepted"] != 1 {
		t.Fatalf("stats: %v", n)
	}
}

func TestRateAndMute(t *testing.T) {
	r := newRig(t, "2/10m", "3/1h")
	send := func(i int, ip string) int {
		tok := r.token(t)
		r.c.add(4 * time.Second)
		return r.post(report("report number "+strings.Repeat("x", i), tok, ""), ip).Code
	}
	if a, b, c := send(1, "198.51.100.5"), send(2, "198.51.100.5"), send(3, "198.51.100.5"); a != 202 || b != 202 || c != 429 {
		t.Fatalf("per client: %d %d %d", a, b, c)
	}
	if a, b := send(4, "203.0.113.1"), send(5, "203.0.113.1"); a != 202 || b != 429 {
		t.Fatalf("global: %d %d", a, b)
	}
	send(6, "203.0.113.2")
	r.drain(t)
	evs, _ := r.matrix.got()
	if len(evs) != 4 { // three reports + one mute notice
		t.Fatalf("%d events", len(evs))
	}
	if b := evs[3]["body"].(string); !strings.Contains(b, "Reporter muted until") {
		t.Fatalf("no mute notice: %q", b)
	}
}

func TestStrictInput(t *testing.T) {
	r := newRig(t, "100/10m", "100/1h")
	tok := r.token(t)
	r.c.add(5 * time.Second)
	for name, c := range map[string]struct {
		method, ct, body string
		want             int
	}{
		"get":          {"GET", "", "", 405},
		"form":         {"POST", "application/x-www-form-urlencoded", "text=hello+world+x", 415},
		"unknown key":  {"POST", "application/json", `{"text":"hello world!","token":"","website":"","context":{},"name":"Ada"}`, 400},
		"nested key":   {"POST", "application/json", `{"text":"hello world!","context":{"email":"a@b.c"}}`, 400},
		"two values":   {"POST", "application/json", `{"text":"hello world!"}{"text":"x"}`, 400},
		"not json":     {"POST", "application/json", `hello`, 400},
		"too short":    {"POST", "application/json", report("   short   ", tok, ""), 400},
		"too long":     {"POST", "application/json", report(strings.Repeat("é", 2001), tok, ""), 413}, // > 4 KB too
		"long text":    {"POST", "application/json", report(strings.Repeat("a", 2001), tok, ""), 400},
		"oversized":    {"POST", "application/json", `{"text":"` + strings.Repeat("a", 5000) + `"}`, 413},
		"unknown path": {"GET", "", "/x", 404},
	} {
		path := "/report"
		if name == "unknown path" {
			path = "/x"
		}
		req := httptest.NewRequest(c.method, path, strings.NewReader(c.body))
		if c.ct != "" {
			req.Header.Set("Content-Type", c.ct)
		}
		rec := httptest.NewRecorder()
		r.h.ServeHTTP(rec, req)
		if rec.Code != c.want {
			t.Errorf("%s: %d, want %d (%s)", name, rec.Code, c.want, rec.Body)
		}
	}
	r.drain(t)
	if evs, _ := r.matrix.got(); len(evs) != 0 {
		t.Fatalf("relayed %d", len(evs))
	}
}

func TestQueueFullDrops(t *testing.T) {
	r := newRig(t, "100/10m", "100/1h")
	for i := 0; i < 12; i++ { // queue holds 8, nothing drains it
		tok := r.token(t)
		r.c.add(4 * time.Second)
		if rec := r.post(report("a distinct report "+strings.Repeat("y", i), tok, ""), "198.51.100.5"); rec.Code != 202 {
			t.Fatalf("%d: %d", i, rec.Code)
		}
	}
	if n := r.stats.Take(); n["accepted"] != 8 || n["dropped-queue-full"] != 4 {
		t.Fatalf("stats %v", n)
	}
}
