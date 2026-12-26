package main

import (
	"math/rand"
	"path/filepath"
	"strings"
	"testing"
)

func TestLoadRealWorkbook(t *testing.T) {
	entries, sheet, err := loadVocab("单词本.xlsx", "Sheet1")
	if err != nil {
		t.Fatalf("loadVocab failed: %v", err)
	}
	if sheet != "Sheet1" {
		t.Fatalf("expected Sheet1, got %q", sheet)
	}
	if len(entries) != 224 {
		t.Fatalf("expected 224 entries, got %d", len(entries))
	}

	byWord := make(map[string]WordEntry, len(entries))
	for _, e := range entries {
		byWord[strings.ToLower(e.Word)] = e
	}
	if _, ok := byWord["基础"]; ok {
		t.Fatalf("header row should have been skipped")
	}
	if _, ok := byWord["wipe out"]; !ok {
		t.Fatalf("expected phrase 'wipe out' in workbook")
	}
	for _, dup := range []string{"prey", "respective"} {
		e, ok := byWord[dup]
		if !ok || !strings.Contains(e.Meaning, "；") {
			t.Fatalf("expected merged duplicate meanings for %q, got %+v", dup, e)
		}
	}
}

func TestMatchWordAndMaskHint(t *testing.T) {
	if !matchWord("  WIPE   out ", "wipe out", false) {
		t.Fatalf("expected case-insensitive match with normalized spaces")
	}
	if matchWord("Wipe out", "wipe out", true) {
		t.Fatalf("expected case-sensitive mismatch")
	}
	cases := []struct {
		in   string
		want string
	}{
		{"to", "**"},
		{"otter", "o___r(5)"},
		{"well-known", "w___-____n(10)"},
		{"wipe out", "w__e(4) o_t(3)"},
	}
	for _, tc := range cases {
		if got := maskHint(tc.in); got != tc.want {
			t.Fatalf("maskHint(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}
}

func TestBuildChoiceOptions(t *testing.T) {
	rng := rand.New(rand.NewSource(42))
	pool := []WordEntry{
		{Word: "alpha", Meaning: "甲"},
		{Word: "beta", Meaning: "乙"},
		{Word: "gamma", Meaning: "丙"},
		{Word: "delta", Meaning: "丁"},
		{Word: "epsilon", Meaning: "戊"},
	}
	opts, correctIdx := buildChoiceOptions(pool[0], pool, rng)
	if len(opts) != 4 {
		t.Fatalf("expected 4 options, got %d", len(opts))
	}
	if opts[correctIdx].Word != "alpha" {
		t.Fatalf("expected correct option to be alpha, got %+v", opts[correctIdx])
	}
	seen := make(map[string]bool)
	for _, opt := range opts {
		if seen[opt.Meaning] {
			t.Fatalf("duplicate option meaning found: %+v", opts)
		}
		seen[opt.Meaning] = true
	}

	smallPool := pool[:2]
	smallOpts, smallIdx := buildChoiceOptions(smallPool[0], smallPool, rng)
	if len(smallOpts) != 2 || smallOpts[smallIdx].Word != "alpha" {
		t.Fatalf("unexpected small pool result: %+v idx=%d", smallOpts, smallIdx)
	}
}

func TestProgressRoundTripAndFilterDeck(t *testing.T) {
	tmp := t.TempDir()
	path := filepath.Join(tmp, ".progress.json")

	progress, err := loadProgress(path)
	if err != nil {
		t.Fatalf("loadProgress missing file failed: %v", err)
	}
	if len(progress) != 0 {
		t.Fatalf("expected empty progress, got %d", len(progress))
	}

	entries := []WordEntry{
		{Word: "alpha", Meaning: "甲"},
		{Word: "beta", Meaning: "乙"},
	}
	recordAttempt(progress, entries[0], false)
	if err := saveProgress(path, progress); err != nil {
		t.Fatalf("saveProgress failed: %v", err)
	}

	loaded, err := loadProgress(path)
	if err != nil {
		t.Fatalf("loadProgress reload failed: %v", err)
	}
	rec := loaded["alpha"]
	if rec == nil || rec.Wrong != 1 || !rec.NeedsReview {
		t.Fatalf("unexpected progress record: %+v", rec)
	}

	wrongDeck := filterDeck(entries, loaded, true, false)
	if len(wrongDeck) != 1 || wrongDeck[0].Word != "alpha" {
		t.Fatalf("unexpected wrong deck: %+v", wrongDeck)
	}
	newDeck := filterDeck(entries, loaded, false, true)
	if len(newDeck) != 1 || newDeck[0].Word != "beta" {
		t.Fatalf("unexpected new deck: %+v", newDeck)
	}
	allDeck := filterDeck(entries, loaded, false, false)
	if len(allDeck) != 2 {
		t.Fatalf("unexpected all deck length: %d", len(allDeck))
	}
}

func TestSearchAndExportVocabMarkdown(t *testing.T) {
	entries := []WordEntry{
		{Word: "éclair", Meaning: "闪电泡芙"},
		{Word: "otter", Meaning: "水獭"},
		{Word: "pipe", Meaning: "a|b 管道"},
	}

	matches := searchVocab(entries, "水獭")
	if len(matches) != 1 || matches[0].Word != "otter" {
		t.Fatalf("unexpected search matches: %+v", matches)
	}

	md := renderVocabMarkdown(entries)
	if strings.Contains(md, "## 高频词组速查") {
		t.Fatalf("did not expect empty phrase section when no phrases exist:\n%s", md)
	}
	if !strings.Contains(md, "### #") {
		t.Fatalf("expected non-ASCII head letter 'éclair' under ### #:\n%s", md)
	}
	if !strings.Contains(md, `a\|b 管道`) {
		t.Fatalf("expected pipe character to be escaped:\n%s", md)
	}
	for _, line := range strings.Split(md, "\n") {
		if strings.HasPrefix(line, "|") && !strings.HasSuffix(line, "|") {
			t.Fatalf("unclosed markdown table row: %q", line)
		}
	}
}
