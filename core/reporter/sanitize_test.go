// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"strings"
	"testing"
)

func TestNeutraliseMentions(t *testing.T) {
	for in, want := range map[string]string{
		"@room please look":          "＠room please look",
		"hey @here":                  "hey ＠here",
		"ping @admin:vik.works now":  "ping ＠admin:vik[.]works now",
		"mail me: a@b.example":       "mail me: a＠b[.]example",
		"small at ﹫room":             "small at ＠room",
		"join #ops:comms.vik.works!": "join ＃ops:comms[.]vik[.]works!",
		"issue #12 again":            "issue #12 again",
	} {
		if got := Neutralise(in); got != want {
			t.Errorf("Neutralise(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestNeutraliseLinks(t *testing.T) {
	for in, want := range map[string]string{
		"see https://evil.example/x?y=1": "see hxxps[:]//evil[.]example/x?y=1",
		"HTTP://EVIL.COM":                "HxxP[:]//EVIL[.]COM",
		"www.example.org":                "www[.]example[.]org",
		"bare evil.com link":             "bare evil[.]com link",
		"ftp://x.y":                      "ftp[:]//x[.]y",
		"mxc://srv/abc":                  "mxc[:]//srv/abc",
		"javascript:alert(1)":            "javascript[:]alert(1)",
		"matrix:r/room:srv":              "matrix[:]r/room:srv",
		"fullwidth evil．com":             "fullwidth evil[.]com",
		"Capella 7.0.1 crashed":          "Capella 7.0.1 crashed",
		"It broke. Then":                 "It broke. Then",
	} {
		if got := Neutralise(in); got != want {
			t.Errorf("Neutralise(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestCleanControlAndFormatChars(t *testing.T) {
	in := "a\x00b\x07c\x1b[31mred‮evil​zw\tok\r\nnext\rthird fourth"
	got := SanitiseText(in)
	want := "abc[31mredevilzw\tok\nnext\nthird\nfourth"
	if got != want {
		t.Errorf("got %q, want %q", got, want)
	}
}

func TestHTMLAndMarkdownStayLiteral(t *testing.T) {
	in := "<b>bold</b> <img src=x onerror=alert(1)> **md** [link](x) `code`"
	if got := SanitiseText(in); got != in {
		t.Errorf("text was changed: %q", got)
	}
}

func TestBlankLinesAndCaps(t *testing.T) {
	got := SanitiseText("\n\n first  \n\n\n\nsecond\n\n\n")
	if got != " first\n\nsecond" {
		t.Errorf("blank lines: %q", got)
	}
	long := strings.Repeat("x", 500)
	if got := SanitiseText(long); got != strings.Repeat("x", maxLineLen)+"…" {
		t.Errorf("long line not cut: %d", len(got))
	}
	many := strings.Repeat("line\n", 100)
	lines := strings.Split(SanitiseText(many), "\n")
	if len(lines) != maxLines+1 || lines[maxLines] != "[… more lines cut]" {
		t.Errorf("lines: %d, last %q", len(lines), lines[len(lines)-1])
	}
}

func TestContextLine(t *testing.T) {
	c := Context{Model: "ife", View: "diagram", Version: "B1xQ_7z-"}
	if got := c.Line(); got != "model: ife · view: diagram · app: B1xQ_7z-" {
		t.Errorf("context: %q", got)
	}
	bad := Context{Model: "IFE <script>", View: "@room", Version: "https://x.y"}
	if got := bad.Line(); got != "model: (invalid) · view: (invalid) · app: (invalid)" {
		t.Errorf("invalid context: %q", got)
	}
	if got := (Context{}).Line(); got != "model: - · view: - · app: -" {
		t.Errorf("empty context: %q", got)
	}
	if got := (Context{Version: "v1.beta"}).Line(); !strings.HasSuffix(got, "app: v1[.]beta") {
		t.Errorf("version with a domain-like dot: %q", got)
	}
}

func TestMessage(t *testing.T) {
	m := Message(Context{Model: "ife", View: "lobby"}, "Diagram @room broken, see https://x.example")
	lines := strings.Split(m, "\n")
	if lines[0] != Header || lines[1] != "model: ife · view: lobby · app: -" || lines[2] != "" ||
		lines[3] != "Diagram ＠room broken, see hxxps[:]//x[.]example" {
		t.Errorf("message: %q", m)
	}
}
