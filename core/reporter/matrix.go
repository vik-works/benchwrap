// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
)

// notice is the whole event content: a plain-text m.notice (no format, no formatted_body, so nothing is rendered as
// HTML or Markdown) with an empty m.mentions. The empty m.mentions is the explicit "this mentions nobody": clients
// and servers with intentional mentions (Matrix 1.7+) then skip the legacy body-keyword push rules (display name,
// user name, @room), so a visitor's text cannot ping anyone even with a name the defanging does not know about.
type notice struct {
	MsgType  string   `json:"msgtype"`
	Body     string   `json:"body"`
	Mentions mentions `json:"m.mentions"`
}

type mentions struct{}

// Relay posts messages to one room, one at a time, from a bounded queue (full: dropped). Each message keeps its
// transaction id across retries, so a retry after a lost answer does not post twice.
type Relay struct {
	Homeserver string
	Room       string
	token      string
	Client     *http.Client
	Queue      chan string
	MaxTries   int
	Backoff    time.Duration // first retry delay; doubles, at most MaxBackoff
	MaxBackoff time.Duration
	stats      *Stats
}

func NewRelay(homeserver, room, token string, queue int, stats *Stats) *Relay {
	return &Relay{
		Homeserver: strings.TrimRight(homeserver, "/"),
		Room:       room,
		token:      token,
		Client: &http.Client{
			Timeout: 15 * time.Second,
			// never follow a redirect: the token is for this homeserver only
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
		Queue:      make(chan string, queue),
		MaxTries:   6,
		Backoff:    2 * time.Second,
		MaxBackoff: 2 * time.Minute,
		stats:      stats,
	}
}

// Enqueue hands a message to the sender; false when the queue is full (the message is dropped).
func (r *Relay) Enqueue(msg string) bool {
	select {
	case r.Queue <- msg:
		return true
	default:
		return false
	}
}

// Run sends queued messages until ctx ends.
func (r *Relay) Run(ctx context.Context) {
	for {
		select {
		case <-ctx.Done():
			return
		case msg := <-r.Queue:
			if err := r.Deliver(ctx, msg); err != nil {
				r.stats.Add("relay-failed")
				logf("relay failed: %v", err)
			} else {
				r.stats.Add("relayed")
			}
		}
	}
}

type permanent struct{ error }

// Deliver posts one message, retrying transient failures (network, 5xx, 429 with its retry_after_ms).
func (r *Relay) Deliver(ctx context.Context, msg string) error {
	var txn [16]byte
	if _, err := rand.Read(txn[:]); err != nil {
		return err
	}
	txnID := "bwr-" + hex.EncodeToString(txn[:])
	wait := r.Backoff
	var err error
	for try := 1; try <= r.MaxTries; try++ {
		var retryAfter time.Duration
		retryAfter, err = r.send(ctx, txnID, msg)
		if err == nil {
			return nil
		}
		if _, ok := err.(permanent); ok || try == r.MaxTries {
			break
		}
		d := max(wait, retryAfter)
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(d):
		}
		wait = min(wait*2, r.MaxBackoff)
	}
	return err
}

func (r *Relay) send(ctx context.Context, txnID, msg string) (time.Duration, error) {
	body, _ := json.Marshal(notice{MsgType: "m.notice", Body: msg})
	u := r.Homeserver + "/_matrix/client/v3/rooms/" + url.PathEscape(r.Room) + "/send/m.room.message/" + url.PathEscape(txnID)
	req, err := http.NewRequestWithContext(ctx, http.MethodPut, u, bytes.NewReader(body))
	if err != nil {
		return 0, permanent{fmt.Errorf("request: %w", err)}
	}
	req.Header.Set("Authorization", "Bearer "+r.token)
	req.Header.Set("Content-Type", "application/json")
	resp, err := r.Client.Do(req)
	if err != nil {
		// the error text carries the URL (homeserver, room), never the token (a header)
		return 0, fmt.Errorf("homeserver unreachable: %w", err)
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
	if resp.StatusCode/100 == 2 {
		return 0, nil
	}
	var e struct {
		ErrCode      string `json:"errcode"`
		RetryAfterMs int64  `json:"retry_after_ms"`
	}
	_ = json.Unmarshal(data, &e)
	status := "HTTP " + strconv.Itoa(resp.StatusCode)
	if e.ErrCode != "" {
		status += " " + e.ErrCode
	}
	switch {
	case resp.StatusCode == http.StatusTooManyRequests:
		ra := time.Duration(e.RetryAfterMs) * time.Millisecond
		if s, err := strconv.Atoi(resp.Header.Get("Retry-After")); err == nil {
			ra = max(ra, time.Duration(s)*time.Second)
		}
		return min(ra, 10*time.Minute), fmt.Errorf("%s", status)
	case resp.StatusCode >= 500:
		return 0, fmt.Errorf("%s", status)
	default: // 401 (token revoked), 403 (not in the room), 404, ...: retrying does not help
		return 0, permanent{fmt.Errorf("%s", status)}
	}
}
