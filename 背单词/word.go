package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"math/rand"
	"os"
	"os/signal"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode"

	"github.com/xuri/excelize/v2"
)

// WordEntry represents a single vocabulary item loaded from the workbook.
type WordEntry struct {
	Word    string
	Meaning string
}

// ProgressRecord stores learning history for a single vocabulary word.
type ProgressRecord struct {
	Word          string `json:"word"`
	Correct       int    `json:"correct"`
	Wrong         int    `json:"wrong"`
	Streak        int    `json:"streak"`
	NeedsReview   bool   `json:"needs_review"`
	LastPracticed string `json:"last_practiced"`
}

const (
	modeZh2En  = "zh2en"
	modeEn2Zh  = "en2zh"
	modeChoice = "choice"
	modeCopy   = "copy"
)

func main() {
	fileFlag := flag.String("file", "", "词表 Excel 文件路径（默认自动查找当前或可执行文件目录下的 单词本.xlsx）")
	sheetFlag := flag.String("sheet", "Sheet1", "工作表名称（若不存在则自动回退到第一个工作表）")
	modeFlag := flag.String("mode", modeZh2En, "练习模式: zh2en（看中文拼英文）、en2zh（看英文回忆释义）、choice（四选一速刷）、copy（抄写巩固）")
	limitFlag := flag.Int("limit", 0, "本次抽查词数（0 表示全部）")
	caseFlag := flag.Bool("case", false, "是否区分英文大小写")
	noReviewFlag := flag.Bool("no-review", false, "结束后跳过错题重练提示")
	progressFlag := flag.String("progress", "", "学习进度文件路径（默认与 单词本.xlsx 同目录的 .progress.json）")
	noSaveFlag := flag.Bool("no-save", false, "本次练习不保存学习进度到磁盘")
	wrongFlag := flag.Bool("wrong", false, "仅练习历史待复习错题")
	newFlag := flag.Bool("new", false, "仅练习尚未学过的新词")
	statsFlag := flag.Bool("stats", false, "显示全局学习统计并退出")
	searchFlag := flag.String("search", "", "按英文单词或中文释义关键字模糊查询词表并退出")
	resetProgressFlag := flag.Bool("reset-progress", false, "清除本地学习进度文件并退出")
	exportMdFlag := flag.String("export-md", "", "将词表导出为 Markdown 文件路径并退出")
	flag.Parse()

	if *wrongFlag && *newFlag {
		fmt.Fprintln(os.Stderr, "参数错误: -wrong 与 -new 不能同时使用。")
		os.Exit(2)
	}
	if *limitFlag < 0 {
		fmt.Fprintln(os.Stderr, "参数错误: -limit 不能为负数。")
		os.Exit(2)
	}
	if hasFlag("export-md") && strings.TrimSpace(*exportMdFlag) == "" {
		fmt.Fprintln(os.Stderr, "参数错误: -export-md 路径不能为空。")
		os.Exit(2)
	}
	if hasFlag("search") && normalizeSpace(*searchFlag) == "" {
		fmt.Fprintln(os.Stderr, "参数错误: -search 关键字不能为空。")
		os.Exit(2)
	}

	mode := strings.ToLower(strings.TrimSpace(*modeFlag))
	if mode != modeZh2En && mode != modeEn2Zh && mode != modeChoice && mode != modeCopy {
		fmt.Fprintf(os.Stderr, "不支持的模式: %s（可选: zh2en, en2zh, choice, copy）\n", *modeFlag)
		os.Exit(2)
	}

	xlsxPath, err := resolveVocabPath(*fileFlag)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}

	entries, sheetUsed, err := loadVocab(xlsxPath, *sheetFlag)
	if err != nil {
		fmt.Fprintf(os.Stderr, "加载词表失败: %v\n", err)
		os.Exit(1)
	}
	if len(entries) == 0 {
		fmt.Fprintln(os.Stderr, "词表为空，未找到有效单词。")
		os.Exit(1)
	}

	progressPath := defaultProgressPath(xlsxPath, *progressFlag)

	if *resetProgressFlag {
		if err := os.Remove(progressPath); err != nil {
			if errors.Is(err, os.ErrNotExist) {
				fmt.Printf("未找到进度文件，无需清除: %s\n", progressPath)
				return
			}
			fmt.Fprintf(os.Stderr, "清除进度失败: %v\n", err)
			os.Exit(1)
		}
		fmt.Printf("已清除学习进度文件: %s\n", progressPath)
		return
	}

	if hasFlag("export-md") {
		target := strings.TrimSpace(*exportMdFlag)
		if err := exportVocabMarkdown(entries, target); err != nil {
			fmt.Fprintf(os.Stderr, "导出 Markdown 失败: %v\n", err)
			os.Exit(1)
		}
		fmt.Printf("已导出 %d 个词条到 Markdown: %s\n", len(entries), target)
		return
	}

	if hasFlag("search") {
		matches := searchVocab(entries, *searchFlag)
		if len(matches) == 0 {
			fmt.Printf("未找到包含 %q 的词条。\n", *searchFlag)
			return
		}
		fmt.Printf("共找到 %d 条匹配 %q 的词条:\n", len(matches), *searchFlag)
		for i, item := range matches {
			fmt.Printf("  %3d. %-22s %s\n", i+1, item.Word, item.Meaning)
		}
		return
	}

	progress, err := loadProgress(progressPath)
	if err != nil {
		fmt.Fprintf(os.Stderr, "读取学习进度失败: %v\n", err)
		os.Exit(1)
	}

	if *statsFlag {
		printGlobalStats(entries, progress, progressPath)
		return
	}

	deck := filterDeck(entries, progress, *wrongFlag, *newFlag)
	if len(deck) == 0 {
		if *wrongFlag {
			fmt.Println("当前没有待复习的错题。")
		} else if *newFlag {
			fmt.Println("全部单词都已练习过，暂无新词。")
		}
		return
	}

	rng := rand.New(rand.NewSource(time.Now().UnixNano()))
	rng.Shuffle(len(deck), func(i, j int) { deck[i], deck[j] = deck[j], deck[i] })

	if *limitFlag > 0 && *limitFlag < len(deck) {
		deck = deck[:*limitFlag]
	}

	scopeLabel := "全量"
	if *wrongFlag {
		scopeLabel = "错题本"
	} else if *newFlag {
		scopeLabel = "新词"
	}

	fmt.Printf("词表: %s (Sheet: %s) | 范围: %s (%d/%d 词) | 模式: %s\n",
		xlsxPath, sheetUsed, scopeLabel, len(deck), len(entries), mode)
	if mode == modeChoice {
		fmt.Println("操作提示: 输入选项编号 1-4 作答 | '0' 或 's' 跳过并记入错题 | 'q' 提前结束")
	} else {
		fmt.Println("操作提示: 输入 '?' 或 'h' 查看提示 | '0' 或 's' 跳过并记入错题 | 'q' 提前结束")
	}

	var activeProgress map[string]*ProgressRecord
	var onUpdate func()
	if !*noSaveFlag {
		activeProgress = progress
		onUpdate = func() {
			if err := saveProgress(progressPath, progress); err != nil {
				fmt.Fprintf(os.Stderr, "警告: 保存学习进度失败: %v\n", err)
			}
		}
		sigCh := make(chan os.Signal, 1)
		signal.Notify(sigCh, os.Interrupt)
		go func() {
			<-sigCh
			fmt.Println("\n已中断练习，已保存当前学习进度。")
			_ = saveProgress(progressPath, progress)
			os.Exit(0)
		}()
	}

	scanner := bufio.NewScanner(os.Stdin)
	wrong, correctCount, answeredCount, quit := runRound(scanner, deck, mode, *caseFlag, activeProgress, entries, rng, onUpdate)
	printSummary(answeredCount, correctCount, wrong)

	for !quit && !*noReviewFlag && len(wrong) > 0 {
		fmt.Printf("\n是否立即重练这 %d 个错题？(y/n): ", len(wrong))
		ans, ok := readLine(scanner)
		if !ok {
			break
		}
		ans = strings.ToLower(ans)
		if ans != "y" && ans != "yes" {
			break
		}
		rng.Shuffle(len(wrong), func(i, j int) { wrong[i], wrong[j] = wrong[j], wrong[i] })
		wrong, correctCount, answeredCount, quit = runRound(scanner, wrong, mode, *caseFlag, activeProgress, entries, rng, onUpdate)
		printSummary(answeredCount, correctCount, wrong)
	}

	if !*noSaveFlag && len(progress) > 0 {
		if err := saveProgress(progressPath, progress); err != nil {
			fmt.Fprintf(os.Stderr, "保存学习进度失败: %v\n", err)
			os.Exit(1)
		}
	}
}

func hasFlag(name string) bool {
	found := false
	flag.Visit(func(f *flag.Flag) {
		if f.Name == name {
			found = true
		}
	})
	return found
}

func resolveVocabPath(userPath string) (string, error) {
	if strings.TrimSpace(userPath) != "" {
		if _, err := os.Stat(userPath); err != nil {
			return "", fmt.Errorf("找不到指定的词表文件 %q: %w", userPath, err)
		}
		return userPath, nil
	}

	var candidates []string
	candidates = append(candidates, "单词本.xlsx", filepath.Join("背单词", "单词本.xlsx"))
	if exe, err := os.Executable(); err == nil {
		candidates = append(candidates, filepath.Join(filepath.Dir(exe), "单词本.xlsx"))
	}

	for _, c := range candidates {
		if info, err := os.Stat(c); err == nil && !info.IsDir() {
			return c, nil
		}
	}
	return "", fmt.Errorf("未找到 单词本.xlsx，请使用 -file 指定路径（已尝试: %s）", strings.Join(candidates, ", "))
}

func defaultProgressPath(vocabPath, userProgress string) string {
	if strings.TrimSpace(userProgress) != "" {
		return userProgress
	}
	abs, err := filepath.Abs(vocabPath)
	if err != nil {
		return filepath.Join(filepath.Dir(vocabPath), ".progress.json")
	}
	return filepath.Join(filepath.Dir(abs), ".progress.json")
}

func loadProgress(path string) (map[string]*ProgressRecord, error) {
	progress := make(map[string]*ProgressRecord)
	data, err := os.ReadFile(path)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return progress, nil
		}
		return nil, err
	}
	var raw map[string]*ProgressRecord
	if err := json.Unmarshal(data, &raw); err != nil {
		return nil, err
	}
	for key, rec := range raw {
		if rec == nil {
			continue
		}
		normKey := strings.ToLower(key)
		if rec.Word == "" {
			rec.Word = key
		}
		progress[normKey] = rec
	}
	return progress, nil
}

func saveProgress(path string, progress map[string]*ProgressRecord) error {
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	data, err := json.MarshalIndent(progress, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')

	tmp, err := os.CreateTemp(dir, ".progress.*.tmp")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.Remove(tmpName)
		}
	}()

	if _, err := tmp.Write(data); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	if err := os.Rename(tmpName, path); err != nil {
		return err
	}
	cleanup = false
	return nil
}

func recordAttempt(progress map[string]*ProgressRecord, entry WordEntry, passedFirstTry bool) {
	if progress == nil {
		return
	}
	key := strings.ToLower(entry.Word)
	rec, ok := progress[key]
	if !ok {
		rec = &ProgressRecord{Word: entry.Word}
		progress[key] = rec
	} else {
		rec.Word = entry.Word
	}

	if passedFirstTry {
		rec.Correct++
		rec.Streak++
		rec.NeedsReview = false
	} else {
		rec.Wrong++
		rec.Streak = 0
		rec.NeedsReview = true
	}
	rec.LastPracticed = time.Now().UTC().Format(time.RFC3339)
}

func loadVocab(path, sheetName string) ([]WordEntry, string, error) {
	f, err := excelize.OpenFile(path)
	if err != nil {
		return nil, "", err
	}
	defer func() {
		_ = f.Close()
	}()

	targetSheet := sheetName
	idx, err := f.GetSheetIndex(targetSheet)
	if err != nil || idx == -1 {
		sheets := f.GetSheetList()
		if len(sheets) == 0 {
			return nil, "", fmt.Errorf("工作簿中没有任何工作表")
		}
		targetSheet = sheets[0]
	}

	rows, err := f.GetRows(targetSheet)
	if err != nil {
		return nil, "", err
	}

	var entries []WordEntry
	indexByKey := make(map[string]int)
	seenNonEmpty := false

	for _, row := range rows {
		if len(row) < 2 {
			continue
		}
		word := normalizeSpace(row[0])
		meaning := normalizeMeaning(row[1])
		if word == "" || meaning == "" {
			continue
		}
		if !seenNonEmpty {
			seenNonEmpty = true
			if isHeaderRow(word, meaning) {
				continue
			}
		}

		key := strings.ToLower(word)
		if existingIdx, exists := indexByKey[key]; exists {
			if !strings.Contains(entries[existingIdx].Meaning, meaning) {
				entries[existingIdx].Meaning += "；" + meaning
			}
			continue
		}
		indexByKey[key] = len(entries)
		entries = append(entries, WordEntry{
			Word:    word,
			Meaning: meaning,
		})
	}

	return entries, targetSheet, nil
}

func isHeaderRow(col0, col1 string) bool {
	headers := map[string]bool{
		"基础": true, "单词": true, "word": true, "english": true,
		"释义": true, "meaning": true, "chinese": true, "中文": true,
	}
	return headers[strings.ToLower(col0)] || headers[strings.ToLower(col1)]
}

func normalizeSpace(s string) string {
	return strings.Join(strings.Fields(s), " ")
}

func normalizeMeaning(s string) string {
	lines := strings.Split(strings.ReplaceAll(s, "\r\n", "\n"), "\n")
	var cleaned []string
	for _, l := range lines {
		l = normalizeSpace(l)
		if l != "" {
			cleaned = append(cleaned, l)
		}
	}
	return strings.Join(cleaned, " ")
}

func filterDeck(entries []WordEntry, progress map[string]*ProgressRecord, onlyWrong, onlyNew bool) []WordEntry {
	var deck []WordEntry
	for _, entry := range entries {
		rec := progress[strings.ToLower(entry.Word)]
		if onlyWrong {
			if rec != nil && rec.NeedsReview {
				deck = append(deck, entry)
			}
			continue
		}
		if onlyNew {
			if rec == nil || (rec.Correct == 0 && rec.Wrong == 0) {
				deck = append(deck, entry)
			}
			continue
		}
		deck = append(deck, entry)
	}
	return deck
}

func searchVocab(entries []WordEntry, keyword string) []WordEntry {
	kw := strings.ToLower(normalizeSpace(keyword))
	if kw == "" {
		return nil
	}
	var matches []WordEntry
	for _, entry := range entries {
		if strings.Contains(strings.ToLower(entry.Word), kw) ||
			strings.Contains(strings.ToLower(entry.Meaning), kw) {
			matches = append(matches, entry)
		}
	}
	return matches
}

func buildChoiceOptions(target WordEntry, pool []WordEntry, rng *rand.Rand) ([]WordEntry, int) {
	if rng == nil {
		rng = rand.New(rand.NewSource(time.Now().UnixNano()))
	}
	targetKey := strings.ToLower(target.Word)
	seenMeanings := map[string]bool{target.Meaning: true}

	var candidates []WordEntry
	for _, item := range pool {
		if strings.ToLower(item.Word) != targetKey {
			candidates = append(candidates, item)
		}
	}
	rng.Shuffle(len(candidates), func(i, j int) {
		candidates[i], candidates[j] = candidates[j], candidates[i]
	})

	options := []WordEntry{target}
	for _, item := range candidates {
		if seenMeanings[item.Meaning] {
			continue
		}
		seenMeanings[item.Meaning] = true
		options = append(options, item)
		if len(options) == 4 {
			break
		}
	}

	rng.Shuffle(len(options), func(i, j int) {
		options[i], options[j] = options[j], options[i]
	})

	correctIdx := 0
	for i, opt := range options {
		if strings.ToLower(opt.Word) == targetKey {
			correctIdx = i
			break
		}
	}
	return options, correctIdx
}

func escapeMdCell(s string) string {
	s = strings.ReplaceAll(s, "|", `\|`)
	s = strings.ReplaceAll(s, "\r\n", " ")
	s = strings.ReplaceAll(s, "\n", " ")
	return s
}

func renderVocabMarkdown(entries []WordEntry) string {
	sorted := append([]WordEntry(nil), entries...)
	sort.Slice(sorted, func(i, j int) bool {
		return strings.ToLower(sorted[i].Word) < strings.ToLower(sorted[j].Word)
	})

	var phrases []WordEntry
	groups := make(map[string][]WordEntry)
	for _, entry := range sorted {
		if strings.Contains(entry.Word, " ") {
			phrases = append(phrases, entry)
		}
		runes := []rune(strings.ToUpper(entry.Word))
		letter := "#"
		if len(runes) > 0 && runes[0] >= 'A' && runes[0] <= 'Z' {
			letter = string(runes[0])
		}
		groups[letter] = append(groups[letter], entry)
	}

	var letters []string
	hasHash := false
	for k := range groups {
		if k == "#" {
			hasHash = true
			continue
		}
		letters = append(letters, k)
	}
	sort.Strings(letters)
	if hasHash {
		letters = append(letters, "#")
	}

	var navLinks []string
	for _, letter := range letters {
		navLinks = append(navLinks, fmt.Sprintf("[%s](#%s)", letter, strings.ToLower(letter)))
	}

	var b strings.Builder
	fmt.Fprintf(&b, "# 雅思单词表（共 %d 词）\n\n", len(sorted))
	b.WriteString("> 本文件由 [word.py](word.py)（或 [word.go](word.go)）从 [单词本.xlsx](单词本.xlsx) 自动导出，方便在 GitHub / 编辑器中直接检索与复习。\n\n")
	b.WriteString("## 快速导航\n\n")
	if len(phrases) > 0 {
		fmt.Fprintf(&b, "- [高频词组速查（%d 条）](#高频词组速查共-%d-条)\n", len(phrases), len(phrases))
	}
	fmt.Fprintf(&b, "- 按首字母浏览：%s\n\n", strings.Join(navLinks, " · "))

	if len(phrases) > 0 {
		fmt.Fprintf(&b, "## 高频词组速查（共 %d 条）\n\n", len(phrases))
		b.WriteString("| # | 词组 / 表达 | 中文释义 |\n| --- | --- | --- |\n")
		for i, entry := range phrases {
			fmt.Fprintf(&b, "| %d | **%s** | %s |\n", i+1, escapeMdCell(entry.Word), escapeMdCell(entry.Meaning))
		}
		b.WriteString("\n")
	}

	b.WriteString("## 完整词表（按字母分组）\n\n")
	globalIdx := 0
	for _, letter := range letters {
		fmt.Fprintf(&b, "### %s\n\n", letter)
		b.WriteString("| # | 单词 / 词组 | 中文释义 |\n| --- | --- | --- |\n")
		for _, entry := range groups[letter] {
			globalIdx++
			fmt.Fprintf(&b, "| %d | **%s** | %s |\n", globalIdx, escapeMdCell(entry.Word), escapeMdCell(entry.Meaning))
		}
		b.WriteString("\n")
	}

	return strings.TrimRight(b.String(), "\n") + "\n"
}

func exportVocabMarkdown(entries []WordEntry, outPath string) error {
	if err := os.MkdirAll(filepath.Dir(outPath), 0o755); err != nil {
		return err
	}
	return os.WriteFile(outPath, []byte(renderVocabMarkdown(entries)), 0o644)
}

func runRound(
	scanner *bufio.Scanner,
	deck []WordEntry,
	mode string,
	caseSensitive bool,
	progress map[string]*ProgressRecord,
	pool []WordEntry,
	rng *rand.Rand,
	onUpdate func(),
) ([]WordEntry, int, int, bool) {
	var wrong []WordEntry
	correctCount := 0
	answeredCount := 0
	optionPool := pool
	if len(optionPool) == 0 {
		optionPool = deck
	}

	for i, item := range deck {
		fmt.Printf("\n[%d/%d] ", i+1, len(deck))
		switch mode {
		case modeZh2En:
			fmt.Printf("释义: %s\n", item.Meaning)
		case modeCopy:
			fmt.Printf("%s | %s\n", item.Word, item.Meaning)
		case modeChoice:
			fmt.Printf("单词: %s\n", item.Word)
			options, correctIdx := buildChoiceOptions(item, optionPool, rng)
			for idx, opt := range options {
				fmt.Printf("  %d. %s\n", idx+1, opt.Meaning)
			}
			for {
				fmt.Printf("请选择 1-%d（'0'/'s' 跳过，'q' 退出）: ", len(options))
				raw, ok := readLine(scanner)
				if !ok {
					return wrong, correctCount, answeredCount, true
				}
				cleaned := normalizeSpace(raw)
				lower := strings.ToLower(cleaned)
				if lower == "q" {
					return wrong, correctCount, answeredCount, true
				}
				if lower == "0" || lower == "s" {
					fmt.Printf("已跳过，正确选项: %d. %s\n", correctIdx+1, item.Meaning)
					answeredCount++
					wrong = append(wrong, item)
					recordAttempt(progress, item, false)
					if onUpdate != nil {
						onUpdate()
					}
					break
				}
				num, err := strconv.Atoi(cleaned)
				if err != nil || num < 1 || num > len(options) {
					fmt.Printf("请输入有效选项 1-%d（'0' 跳过，'q' 退出）。\n", len(options))
					continue
				}
				answeredCount++
				if num-1 == correctIdx {
					fmt.Println("正确!")
					correctCount++
					recordAttempt(progress, item, true)
				} else {
					fmt.Printf("选错了，正确选项是 %d. %s（已记入错题）。\n", correctIdx+1, item.Meaning)
					wrong = append(wrong, item)
					recordAttempt(progress, item, false)
				}
				if onUpdate != nil {
					onUpdate()
				}
				break
			}
			continue
		case modeEn2Zh:
			fmt.Printf("单词: %s\n", item.Word)
			fmt.Print("请先回忆释义，按回车查看答案（输入 'q' 退出）: ")
			line, ok := readLine(scanner)
			if !ok || strings.ToLower(line) == "q" {
				return wrong, correctCount, answeredCount, true
			}
			fmt.Printf("参考释义: %s\n", item.Meaning)
			fmt.Print("记住了吗？(回车/y 记住，n 未记住，q 退出): ")
			mark, ok := readLine(scanner)
			if !ok || strings.ToLower(mark) == "q" {
				return wrong, correctCount, answeredCount, true
			}
			answeredCount++
			m := strings.ToLower(mark)
			remembered := m == "" || m == "y" || m == "yes" || m == "1"
			if remembered {
				correctCount++
			} else {
				wrong = append(wrong, item)
			}
			recordAttempt(progress, item, remembered)
			if onUpdate != nil {
				onUpdate()
			}
			continue
		}

		firstTry := true
		for {
			if mode == modeCopy {
				fmt.Print("请抄写英文: ")
			} else {
				fmt.Print("请输入英文: ")
			}
			raw, ok := readLine(scanner)
			if !ok {
				return wrong, correctCount, answeredCount, true
			}
			input := normalizeSpace(raw)
			if input == "" {
				fmt.Println("输入不能为空，请重新输入（输入 '?' 看提示，'0' 跳过，'q' 退出）。")
				continue
			}
			lower := strings.ToLower(input)

			switch lower {
			case "q":
				return wrong, correctCount, answeredCount, true
			case "?", "h":
				fmt.Printf("提示: %s\n", maskHint(item.Word))
				continue
			case "0", "s":
				fmt.Printf("已跳过，正确答案: %s\n", item.Word)
				answeredCount++
				wrong = append(wrong, item)
				recordAttempt(progress, item, false)
				if onUpdate != nil {
					onUpdate()
				}
				goto nextWord
			}

			if matchWord(input, item.Word, caseSensitive) {
				fmt.Println("正确!")
				answeredCount++
				if firstTry {
					correctCount++
				} else {
					wrong = append(wrong, item)
				}
				recordAttempt(progress, item, firstTry)
				if onUpdate != nil {
					onUpdate()
				}
				break
			}

			firstTry = false
			fmt.Println("拼写有误，请重试（输入 '?' 看提示，'0' 跳过，'q' 退出）。")
		}
	nextWord:
	}

	return wrong, correctCount, answeredCount, false
}

func readLine(scanner *bufio.Scanner) (string, bool) {
	if !scanner.Scan() {
		return "", false
	}
	return strings.TrimSpace(scanner.Text()), true
}

func matchWord(input, target string, caseSensitive bool) bool {
	a := normalizeSpace(input)
	b := normalizeSpace(target)
	if !caseSensitive {
		return strings.EqualFold(a, b)
	}
	return a == b
}

func maskHint(word string) string {
	parts := strings.Fields(word)
	var masked []string
	for _, p := range parts {
		runes := []rune(p)
		n := len(runes)
		if n <= 2 {
			masked = append(masked, strings.Repeat("*", n))
			continue
		}
		var b strings.Builder
		b.WriteRune(runes[0])
		for i := 1; i < n-1; i++ {
			if unicode.IsLetter(runes[i]) || unicode.IsDigit(runes[i]) {
				b.WriteRune('_')
			} else {
				b.WriteRune(runes[i])
			}
		}
		b.WriteRune(runes[n-1])
		masked = append(masked, fmt.Sprintf("%s(%d)", b.String(), n))
	}
	return strings.Join(masked, " ")
}

func printSummary(answered, correct int, wrong []WordEntry) {
	fmt.Println("\n========== 本轮统计 ==========")
	if answered == 0 {
		fmt.Println("本次尚未完成任何单词。")
		return
	}
	acc := float64(correct) * 100 / float64(answered)
	fmt.Printf("已完成: %d 词 | 一次答对: %d 词 | 准确率: %.1f%%\n", answered, correct, acc)
	if len(wrong) > 0 {
		fmt.Printf("需巩固词条 (%d):\n", len(wrong))
		for _, w := range wrong {
			fmt.Printf("  - %-20s %s\n", w.Word, w.Meaning)
		}
	} else {
		fmt.Println("全部掌握，表现很棒!")
	}
}

func printGlobalStats(entries []WordEntry, progress map[string]*ProgressRecord, progressPath string) {
	totalWords := len(entries)
	learned := 0
	totalCorrect := 0
	totalWrong := 0

	type reviewItem struct {
		entry WordEntry
		rec   *ProgressRecord
	}
	var reviewList []reviewItem

	for _, entry := range entries {
		rec := progress[strings.ToLower(entry.Word)]
		if rec == nil {
			continue
		}
		if rec.Correct > 0 || rec.Wrong > 0 {
			learned++
		}
		totalCorrect += rec.Correct
		totalWrong += rec.Wrong
		if rec.NeedsReview {
			reviewList = append(reviewList, reviewItem{entry: entry, rec: rec})
		}
	}

	totalAttempts := totalCorrect + totalWrong
	coverage := 0.0
	if totalWords > 0 {
		coverage = float64(learned) * 100 / float64(totalWords)
	}
	acc := 0.0
	if totalAttempts > 0 {
		acc = float64(totalCorrect) * 100 / float64(totalAttempts)
	}

	fmt.Println("========== 全局学习统计 ==========")
	fmt.Printf("进度文件: %s\n", progressPath)
	fmt.Printf("词表总词数: %d\n", totalWords)
	fmt.Printf("已学词数: %d (%.1f%%) | 未学新词: %d\n", learned, coverage, totalWords-learned)
	fmt.Printf("累计作答: %d 次 | 答对: %d | 答错: %d | 历史正确率: %.1f%%\n",
		totalAttempts, totalCorrect, totalWrong, acc)
	fmt.Printf("待复习错题: %d 词\n", len(reviewList))
	if len(reviewList) > 0 {
		sort.Slice(reviewList, func(i, j int) bool {
			return strings.ToLower(reviewList[i].entry.Word) < strings.ToLower(reviewList[j].entry.Word)
		})
		for _, item := range reviewList {
			fmt.Printf("  - %-20s (错 %d / 对 %d) %s\n",
				item.entry.Word, item.rec.Wrong, item.rec.Correct, item.entry.Meaning)
		}
	}
}
