// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

// benchwrap-reporter: the demo's anonymous "Report an issue" relay. It takes short reports from the web page and
// posts them, defanged and rate-limited, as plain notices to one Matrix room. Standard library only.
//
//	GET  /token   a form token (valid from REPORTER_TOKEN_MIN_AGE to REPORTER_TOKEN_MAX_AGE after issue, once)
//	POST /report  {"text", "context": {"model", "view", "version"}, "token", "website"} -> 202 {"ok": true}
//
// Configuration (environment):
//
//	REPORTER_LISTEN           127.0.0.1:8793
//	REPORTER_HOMESERVER       http://127.0.0.1:8008
//	REPORTER_ROOM             the room id (!xxxx:server), required
//	REPORTER_TOKEN_FILE       file with the bot's access token; default $CREDENTIALS_DIRECTORY/matrix-token
//	REPORTER_TRUSTED_PROXIES  127.0.0.1,::1 (IPs or CIDRs whose X-Forwarded-For is believed)
//	REPORTER_CLIENT_LIMITS    3/10m,10/24h (per client address)
//	REPORTER_GLOBAL_LIMITS    30/1h,200/24h (everything; beyond: muted, one notice)
//	REPORTER_TOKEN_MIN_AGE    3s
//	REPORTER_TOKEN_MAX_AGE    1h
//	REPORTER_QUEUE            32 (messages waiting for the homeserver; beyond: dropped)
//	REPORTER_CONCURRENCY      16 (requests in flight; beyond: 503)
//	REPORTER_STATS_EVERY      10m (how often the counts are logged)
package main

import (
	"context"
	"errors"
	"fmt"
	"log"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func env(k, def string) string {
	if v := strings.TrimSpace(os.Getenv(k)); v != "" {
		return v
	}
	return def
}

func envDur(k, def string) (time.Duration, error) {
	d, err := time.ParseDuration(env(k, def))
	if err != nil || d <= 0 {
		return 0, fmt.Errorf("%s: bad duration", k)
	}
	return d, nil
}

func envInt(k string, def int) (int, error) {
	n, err := strconv.Atoi(env(k, strconv.Itoa(def)))
	if err != nil || n < 1 {
		return 0, fmt.Errorf("%s: bad number", k)
	}
	return n, nil
}

type config struct {
	listen, homeserver, room, tokenFile string
	trusted                             Trusted
	client, global                      []Window
	minAge, maxAge, statsEvery          time.Duration
	queue, concurrency                  int
}

func loadConfig() (config, error) {
	var c config
	var err error
	c.listen = env("REPORTER_LISTEN", "127.0.0.1:8793")
	c.homeserver = env("REPORTER_HOMESERVER", "http://127.0.0.1:8008")
	if u, e := url.Parse(c.homeserver); e != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		return c, errors.New("REPORTER_HOMESERVER: want http(s)://host[:port]")
	}
	c.room = env("REPORTER_ROOM", "")
	// a room id: "!opaque:server", or just "!opaque" in room version 12 and later (no server part); never "#alias"
	if len(c.room) < 2 || !strings.HasPrefix(c.room, "!") || strings.ContainsAny(c.room, " /?#") {
		return c, errors.New("REPORTER_ROOM: want a room id (!xxxx or !xxxx:server), not an alias")
	}
	c.tokenFile = env("REPORTER_TOKEN_FILE", "")
	if c.tokenFile == "" {
		if d := os.Getenv("CREDENTIALS_DIRECTORY"); d != "" {
			c.tokenFile = filepath.Join(d, "matrix-token")
		} else {
			return c, errors.New("REPORTER_TOKEN_FILE (or a systemd credential matrix-token) is required")
		}
	}
	if c.trusted, err = ParseTrusted(env("REPORTER_TRUSTED_PROXIES", "127.0.0.1,::1")); err != nil {
		return c, err
	}
	if c.client, err = ParseWindows(env("REPORTER_CLIENT_LIMITS", "3/10m,10/24h")); err != nil {
		return c, fmt.Errorf("REPORTER_CLIENT_LIMITS: %w", err)
	}
	if c.global, err = ParseWindows(env("REPORTER_GLOBAL_LIMITS", "30/1h,200/24h")); err != nil {
		return c, fmt.Errorf("REPORTER_GLOBAL_LIMITS: %w", err)
	}
	if c.minAge, err = envDur("REPORTER_TOKEN_MIN_AGE", "3s"); err != nil {
		return c, err
	}
	if c.maxAge, err = envDur("REPORTER_TOKEN_MAX_AGE", "1h"); err != nil {
		return c, err
	}
	if c.statsEvery, err = envDur("REPORTER_STATS_EVERY", "10m"); err != nil {
		return c, err
	}
	if c.queue, err = envInt("REPORTER_QUEUE", 32); err != nil {
		return c, err
	}
	if c.concurrency, err = envInt("REPORTER_CONCURRENCY", 16); err != nil {
		return c, err
	}
	return c, nil
}

func readToken(path string) (string, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return "", fmt.Errorf("access token: %w", err)
	}
	t := strings.TrimSpace(string(b))
	if t == "" || strings.ContainsAny(t, " \t\r\n") {
		return "", errors.New("access token: the file must hold exactly one token")
	}
	return t, nil
}

func main() {
	log.SetFlags(0) // journald adds the time
	c, err := loadConfig()
	if err != nil {
		log.Fatal(err)
	}
	token, err := readToken(c.tokenFile)
	if err != nil {
		log.Fatal(err)
	}
	now := time.Now
	stats := NewStats()
	relay := NewRelay(c.homeserver, c.room, token, c.queue, stats)
	tokens := NewTokens(c.minAge, c.maxAge, now)
	limits := NewLimits(c.client, c.global, now)
	srv := NewServer(tokens, limits, relay, c.trusted, stats, c.concurrency, now)

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()
	go relay.Run(ctx)
	go func() {
		t := time.NewTicker(c.statsEvery)
		prune := time.NewTicker(time.Minute)
		for {
			select {
			case <-ctx.Done():
				return
			case <-prune.C:
				tokens.Prune()
				limits.Prune()
			case <-t.C:
				if n := stats.Take(); len(n) > 0 {
					logf("last %s: %s", c.statsEvery, stats.Line(n))
				}
			}
		}
	}()

	hs := &http.Server{
		Addr:              c.listen,
		Handler:           srv.Handler(),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       10 * time.Second,
		WriteTimeout:      10 * time.Second,
		IdleTimeout:       60 * time.Second,
		MaxHeaderBytes:    16 << 10,
		ErrorLog:          log.New(discard{}, "", 0), // per-connection noise (TLS probes, resets) is not logged
	}
	go func() {
		<-ctx.Done()
		sctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = hs.Shutdown(sctx)
	}()
	logf("benchwrap-reporter on %s, relaying to %s (limits: client %v, global %v)", c.listen, c.homeserver, c.client, c.global)
	if err := hs.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
	if n := stats.Take(); len(n) > 0 {
		logf("at exit: %s", stats.Line(n))
	}
}

type discard struct{}

func (discard) Write(p []byte) (int, error) { return len(p), nil }
