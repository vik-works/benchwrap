// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"sync"
	"time"
)

// Form tokens: the page fetches one when the dialog opens and sends it with the report. A token is
// issue time (ms) | 8 random bytes | HMAC-SHA256(secret, first 16 bytes)[:16], base64url. The secret is random per
// process start (a restart invalidates open dialogs; the page fetches a new token then). A report is relayed only
// with a token issued between MinAge and MaxAge ago, and each token works once.

var (
	errTokenInvalid = errors.New("invalid")
	errTokenFresh   = errors.New("too fresh")
	errTokenExpired = errors.New("expired")
	errTokenReused  = errors.New("reused")
)

const maxUsedTokens = 100_000

type Tokens struct {
	MinAge, MaxAge time.Duration
	now            func() time.Time
	key            [32]byte
	mu             sync.Mutex
	used           map[[8]byte]time.Time // nonce -> when it expires anyway
}

func NewTokens(minAge, maxAge time.Duration, now func() time.Time) *Tokens {
	t := &Tokens{MinAge: minAge, MaxAge: maxAge, now: now, used: map[[8]byte]time.Time{}}
	if _, err := rand.Read(t.key[:]); err != nil {
		panic(err)
	}
	return t
}

func (t *Tokens) mac(b []byte) []byte {
	h := hmac.New(sha256.New, t.key[:])
	h.Write(b)
	return h.Sum(nil)[:16]
}

func (t *Tokens) Issue() string {
	var raw [32]byte
	binary.BigEndian.PutUint64(raw[:8], uint64(t.now().UnixMilli()))
	if _, err := rand.Read(raw[8:16]); err != nil {
		panic(err)
	}
	copy(raw[16:], t.mac(raw[:16]))
	return base64.RawURLEncoding.EncodeToString(raw[:])
}

// Check validates a token and uses it up: a token with a valid signature is spent even when it is too fresh,
// so a bot cannot simply wait and retry with the same one.
func (t *Tokens) Check(s string) error {
	if len(s) != 43 {
		return errTokenInvalid
	}
	raw, err := base64.RawURLEncoding.DecodeString(s)
	if err != nil || len(raw) != 32 || !hmac.Equal(raw[16:], t.mac(raw[:16])) {
		return errTokenInvalid
	}
	now := t.now()
	issued := time.UnixMilli(int64(binary.BigEndian.Uint64(raw[:8])))
	age := now.Sub(issued)
	if age > t.MaxAge || age < -time.Second {
		return errTokenExpired
	}
	var nonce [8]byte
	copy(nonce[:], raw[8:16])
	t.mu.Lock()
	defer t.mu.Unlock()
	if _, seen := t.used[nonce]; seen {
		return errTokenReused
	}
	if len(t.used) >= maxUsedTokens {
		t.pruneLocked(now)
		if len(t.used) >= maxUsedTokens {
			return errTokenInvalid // flooded: refuse rather than grow
		}
	}
	t.used[nonce] = issued.Add(t.MaxAge)
	if age < t.MinAge {
		return errTokenFresh
	}
	return nil
}

func (t *Tokens) pruneLocked(now time.Time) {
	for k, exp := range t.used {
		if now.After(exp) {
			delete(t.used, k)
		}
	}
}

func (t *Tokens) Prune() {
	t.mu.Lock()
	t.pruneLocked(t.now())
	t.mu.Unlock()
}
