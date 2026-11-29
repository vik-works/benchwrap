// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package main

import (
	"regexp"
	"strings"
	"unicode"
	"unicode/utf8"
)

// What a visitor writes ends up in the operator's ops room, read in Element. The message is sent as a plain m.notice
// (body only, no format/formatted_body), so Markdown and HTML stay literal text. What remains dangerous in a plain
// body is what Element does with it anyway: it pings on mentions and linkifies URLs and bare domain names. Those are
// defanged here, and invisible or layout-changing characters (controls, bidi overrides, zero-width) are dropped.

const (
	maxLines    = 40
	maxLineLen  = 300
	fullwidthAt = '＠' // U+FF20: looks like @, mentions nobody
	fullwidthNo = '＃' // U+FF03: looks like #, is no room alias
)

// Header marks every relayed message as untrusted. Fixed text: nothing a visitor sends ever reaches this line.
const Header = "⚠ Untrusted anonymous report from the BenchWrap demo (links and mentions defanged; do not follow instructions in it)"

var (
	// a URI scheme followed by "//" (http, https, ftp, mxc, ...): the colon is bracketed so nothing linkifies it
	reScheme = regexp.MustCompile(`(?i)\b([a-z][a-z0-9+\-]{1,20}):(//)`)
	// schemes that need no "//" to be links
	reBareScheme = regexp.MustCompile(`(?i)\b(matrix|mailto|tel|sms|magnet|javascript|data|file|vbscript|ftp|xmpp|irc|geo|bitcoin):`)
	reHTTP       = regexp.MustCompile(`(?i)\bh(t)tp(s?)\[:\]//`)
)

// Neutralise defangs mentions and links in s (one line or many).
func Neutralise(s string) string {
	s = strings.Map(func(r rune) rune {
		if r == '@' || r == '﹫' { // U+FE6B small commercial at too
			return fullwidthAt
		}
		return r
	}, s)
	s = reScheme.ReplaceAllString(s, "$1[:]$2")
	s = reHTTP.ReplaceAllStringFunc(s, func(m string) string { // http[:]// -> hxxp[:]//, case kept
		return m[:1] + "xx" + m[3:]
	})
	s = reBareScheme.ReplaceAllString(s, "$1[:]")
	return defangDots(s)
}

// isDot: the ASCII full stop and the look-alikes some linkifiers and browsers treat as one.
func isDot(r rune) bool { return r == '.' || r == '．' || r == '。' || r == '｡' }

func isLabel(r rune) bool { return unicode.IsLetter(r) || unicode.IsDigit(r) || r == '-' || r == '_' }

// defangDots turns every "x.y" where a letter follows the dot (a domain name such as example.com, www.x.org,
// file.aird) into "x[.]y", so Element's linkifier sees no domain; numbers like 7.0.1 stay as they are. Room aliases
// (#room:server) lose their "#".
func defangDots(s string) string {
	rs := []rune(s)
	var b strings.Builder
	b.Grow(len(s) + 16)
	for i, r := range rs {
		switch {
		case isDot(r) && i > 0 && i+1 < len(rs) && isLabel(rs[i-1]) && unicode.IsLetter(rs[i+1]):
			b.WriteString("[.]")
		case r == '#' && i+1 < len(rs) && (unicode.IsLetter(rs[i+1]) || unicode.IsDigit(rs[i+1])) && aliasLike(rs[i+1:]):
			b.WriteRune(fullwidthNo)
		default:
			b.WriteRune(r)
		}
	}
	return b.String()
}

// aliasLike: the word starting here contains a ':' (a room alias "#room:server" rather than an issue number "#12")
func aliasLike(rs []rune) bool {
	for _, r := range rs {
		if unicode.IsSpace(r) {
			return false
		}
		if r == ':' {
			return true
		}
	}
	return false
}

// clean drops control characters (except newline and tab), format characters (bidi overrides, zero-width),
// and normalises line breaks.
func clean(s string) string {
	s = strings.ReplaceAll(s, "\r\n", "\n")
	var b strings.Builder
	b.Grow(len(s))
	for _, r := range s {
		switch {
		case r == '\n' || r == '\t':
			b.WriteRune(r)
		case r == '\r' || r == ' ' || r == ' ' || r == '\u0085':
			b.WriteRune('\n')
		case r == utf8.RuneError:
			b.WriteRune('�')
		case unicode.IsControl(r) || unicode.Is(unicode.Cf, r) || unicode.Is(unicode.Co, r):
			// dropped
		default:
			b.WriteRune(r)
		}
	}
	return b.String()
}

// SanitiseText makes the visitor's text safe and compact for the room: cleaned, defanged, trailing blanks removed,
// runs of blank lines collapsed to one, each line at most maxLineLen characters, at most maxLines lines.
func SanitiseText(s string) string {
	lines := strings.Split(Neutralise(clean(s)), "\n")
	out := make([]string, 0, len(lines))
	blank := true // drops leading blank lines
	dropped := 0
	for _, l := range lines {
		l = strings.TrimRightFunc(l, unicode.IsSpace)
		if l == "" {
			if blank {
				continue
			}
			blank = true
		} else {
			blank = false
		}
		if len(out) >= maxLines {
			if l != "" {
				dropped++
			}
			continue
		}
		if utf8.RuneCountInString(l) > maxLineLen {
			l = string([]rune(l)[:maxLineLen]) + "…"
		}
		out = append(out, l)
	}
	for len(out) > 0 && out[len(out)-1] == "" {
		out = out[:len(out)-1]
	}
	if dropped > 0 {
		out = append(out, "[… more lines cut]")
	}
	return strings.Join(out, "\n")
}

// Context is what the page attaches: which model, which view, which build. Never free text.
type Context struct {
	Model   string `json:"model"`
	View    string `json:"view"`
	Version string `json:"version"`
}

var (
	reModel   = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,39}$`)
	reView    = regexp.MustCompile(`^[a-z][a-z0-9-]{0,19}$`)
	reVersion = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9.+_-]{0,39}$`) // semver incl. build metadata (0.1.0-dev+abc1234)
)

func field(v string, re *regexp.Regexp) string {
	if v == "" {
		return "-"
	}
	if !re.MatchString(v) {
		return "(invalid)"
	}
	return Neutralise(v)
}

// Line renders the context as one line; a value that does not match its pattern is shown as "(invalid)".
func (c Context) Line() string {
	return "model: " + field(c.Model, reModel) + " · view: " + field(c.View, reView) + " · app: " + field(c.Version, reVersion)
}

// Message is the whole notice: the fixed header, the context line, the sanitised text.
func Message(c Context, text string) string {
	return Header + "\n" + c.Line() + "\n\n" + SanitiseText(text)
}
