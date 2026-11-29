// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"mime"
	"net/http"
	"sort"
	"strings"
	"sync"
	"time"
	"unicode/utf8"
)

const (
	MaxBody = 4096
	MinText = 10
	MaxText = 2000
)

func logf(format string, args ...any) { log.Printf(format, args...) }

// Stats counts outcomes by reason. Logged as counts only: never an address, a hash or a text.
type Stats struct {
	mu sync.Mutex
	n  map[string]int
}

func NewStats() *Stats { return &Stats{n: map[string]int{}} }

func (s *Stats) Add(reason string) {
	s.mu.Lock()
	s.n[reason]++
	s.mu.Unlock()
}

// Take returns the counts so far and resets them.
func (s *Stats) Take() map[string]int {
	s.mu.Lock()
	defer s.mu.Unlock()
	n := s.n
	s.n = map[string]int{}
	return n
}

func (s *Stats) Line(n map[string]int) string {
	keys := make([]string, 0, len(n))
	for k := range n {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	parts := make([]string, len(keys))
	for i, k := range keys {
		parts[i] = fmt.Sprintf("%s=%d", k, n[k])
	}
	return strings.Join(parts, " ")
}

type Server struct {
	Tokens  *Tokens
	Limits  *Limits
	Relay   *Relay
	Trusted Trusted
	Stats   *Stats
	slots   chan struct{}
	now     func() time.Time
}

func NewServer(t *Tokens, l *Limits, r *Relay, trusted Trusted, stats *Stats, concurrency int, now func() time.Time) *Server {
	return &Server{Tokens: t, Limits: l, Relay: r, Trusted: trusted, Stats: stats, slots: make(chan struct{}, concurrency), now: now}
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

type apiError struct {
	Error   string `json:"error"`
	Message string `json:"message,omitempty"`
}

func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/token", only("GET", s.token))
	mux.HandleFunc("/report", only("POST", s.report))
	mux.HandleFunc("/", func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, http.StatusNotFound, apiError{Error: "not-found"})
	})
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := w.Header()
		h.Set("Cache-Control", "no-store")
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
		h.Set("Referrer-Policy", "no-referrer")
		select {
		case s.slots <- struct{}{}:
			defer func() { <-s.slots }()
			mux.ServeHTTP(w, r)
		default:
			s.Stats.Add("dropped-busy")
			w.Header().Set("Retry-After", "5")
			writeJSON(w, http.StatusServiceUnavailable, apiError{Error: "busy", Message: "Too busy right now, please try again in a moment."})
		}
	})
}

// only: one method per route, 405 for the others (a "GET /x" mux pattern would let "/" answer them with 404)
func only(method string, h http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if r.Method != method && !(method == "GET" && r.Method == "HEAD") {
			w.Header().Set("Allow", method)
			writeJSON(w, http.StatusMethodNotAllowed, apiError{Error: "method"})
			return
		}
		h(w, r)
	}
}

func (s *Server) token(w http.ResponseWriter, _ *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"token":     s.Tokens.Issue(),
		"minAgeMs":  s.Tokens.MinAge.Milliseconds(),
		"maxAgeMs":  s.Tokens.MaxAge.Milliseconds(),
		"maxLength": MaxText,
		"minLength": MinText,
	})
}

type reportIn struct {
	Text    string  `json:"text"`
	Context Context `json:"context"`
	Token   string  `json:"token"`
	Website string  `json:"website"` // the honeypot: a hidden field no person fills in
}

var accepted = map[string]bool{"ok": true}

func (s *Server) report(w http.ResponseWriter, r *http.Request) {
	if mt, _, err := mime.ParseMediaType(r.Header.Get("Content-Type")); err != nil || mt != "application/json" {
		writeJSON(w, http.StatusUnsupportedMediaType, apiError{Error: "content-type"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, MaxBody)
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	var in reportIn
	err := dec.Decode(&in)
	if err == nil {
		if _, e := dec.Token(); e != io.EOF { // exactly one JSON value
			err = errors.New("trailing data")
		}
	}
	if err != nil {
		var tooBig *http.MaxBytesError
		if errors.As(err, &tooBig) {
			s.Stats.Add("rejected-too-large")
			writeJSON(w, http.StatusRequestEntityTooLarge, apiError{Error: "too-large", Message: "That is too long."})
			return
		}
		s.Stats.Add("rejected-malformed")
		writeJSON(w, http.StatusBadRequest, apiError{Error: "malformed"})
		return
	}
	text := strings.TrimSpace(in.Text)
	if n := utf8.RuneCountInString(text); n < MinText || n > MaxText {
		s.Stats.Add("rejected-length")
		writeJSON(w, http.StatusBadRequest, apiError{Error: "length", Message: fmt.Sprintf("Please write between %d and %d characters.", MinText, MaxText)})
		return
	}
	// bots: the same answer as success, so there is nothing to learn from it
	if in.Website != "" {
		s.Stats.Add("dropped-bot-honeypot")
		writeJSON(w, http.StatusAccepted, accepted)
		return
	}
	if err := s.Tokens.Check(in.Token); err != nil {
		s.Stats.Add("dropped-bot-token-" + strings.ReplaceAll(err.Error(), " ", "-"))
		writeJSON(w, http.StatusAccepted, accepted)
		return
	}
	ip := s.Trusted.ClientIP(r.RemoteAddr, r.Header.Values("X-Forwarded-For"))
	if ok, wait := s.Limits.AllowClient(ip); !ok {
		s.Stats.Add("dropped-rate")
		w.Header().Set("Retry-After", fmt.Sprint(int(wait.Seconds())+1))
		writeJSON(w, http.StatusTooManyRequests, apiError{Error: "rate", Message: "You have sent several reports just now. Thank you! Please try again later."})
		return
	}
	if s.Limits.IsDup(text) {
		s.Stats.Add("dropped-dup")
		writeJSON(w, http.StatusAccepted, accepted)
		return
	}
	ok, justMuted, until := s.Limits.AllowGlobal()
	if !ok {
		s.Stats.Add("dropped-muted")
		if justMuted {
			logf("global limit reached: muted until %s", until.UTC().Format(time.RFC3339))
			s.Relay.Enqueue(Header + "\nReporter muted until " + until.UTC().Format("2006-01-02 15:04 UTC") +
				": the global limit of reports was reached; further reports are dropped until then.")
		}
		writeJSON(w, http.StatusTooManyRequests, apiError{Error: "muted", Message: "Reports are paused for a while (too many at once). Please try again later."})
		return
	}
	s.Limits.RememberText(text)
	if !s.Relay.Enqueue(Message(in.Context, text)) {
		s.Stats.Add("dropped-queue-full")
	} else {
		s.Stats.Add("accepted")
	}
	writeJSON(w, http.StatusAccepted, accepted)
}
