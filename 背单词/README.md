# 背单词 CLI 工具

用于读取 [单词本.xlsx](单词本.xlsx) 并进行命令行单词记忆练习，支持**本地进度持久化与错题本复习**，提供 **Python 3（零依赖）** 与 **Go** 两个等价实现。

> 如需直接在网页或编辑器中检索、背诵全部 224 个词条，可直接浏览自动生成的在线单词表：[单词表.md](单词表.md)。

## 快速开始

### Python 版（推荐，无需额外安装依赖）

```bash
cd 背单词
python3 word.py
```

### Go 版

```bash
cd 背单词
go mod tidy
go run .
# 或编译为本地可执行文件（已加入 .gitignore，不会污染 Git）
go build -o vocab .
```

## 常用参数

| Go 参数 | Python 参数 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `-file` | `--file` | 自动查找 `单词本.xlsx` | 指定 Excel 词表路径 |
| `-sheet` | `--sheet` | `Sheet1` | 工作表名（不存在时自动使用第一个工作表） |
| `-mode` | `--mode` | `zh2en` | `zh2en` 看中文拼英文 / `en2zh` 看英文回忆释义 / `choice` 四选一速刷 / `copy` 抄写巩固 |
| `-limit` | `--limit` | `0`（全部） | 本次随机抽查的单词数量 |
| `-case` | `--case` | `false` | 是否区分英文大小写 |
| `-no-review` | `--no-review` | `false` | 本轮结束后跳过错题重练询问 |
| `-progress` | `--progress` | 同目录 `.progress.json` | 自定义本地学习进度文件路径 |
| `-no-save` | `--no-save` | `false` | 本次练习不将结果写入进度文件 |
| `-wrong` | `--wrong` | `false` | 仅练习历史待复习错题（与 `-new`/`--new` 互斥） |
| `-new` | `--new` | `false` | 仅练习尚未学过的新词 |
| `-stats` | `--stats` | `false` | 查看全局学习统计、覆盖率与待复习错题清单 |
| `-search` | `--search` | — | 按英文或中文关键字模糊查询词表并退出 |
| `-export-md` | `--export-md` | — | 将词表导出为按字母分组的 Markdown 单词表 |
| `-reset-progress` | `--reset-progress` | `false` | 清除本地学习进度文件并退出 |

## 典型使用场景

```bash
# 1. 随机抽 20 个尚未学过的新词，看中文拼英文
python3 word.py --new --mode zh2en --limit 20

# 2. 四选一速刷模式（从全量词表抽取干扰项）
python3 word.py --mode choice --limit 20

# 3. 集中复习历史错题（首试答对后会自动移出错题本）
python3 word.py --wrong

# 4. 查看整体学习进度、正确率与错题清单
python3 word.py --stats

# 5. 查询单词或中文释义
python3 word.py --search otter
python3 word.py --search 消灭

# 6. 重新生成在线单词表 Markdown
python3 word.py --export-md 单词表.md

# 7. 运行单元测试（Python / Go）
python3 -m unittest discover -s . -v
go test -v ./...
```

## 练习快捷键

- `?` 或 `h`：显示首尾字母与词长提示（如 `w__e o_t` / `i________l(10)`）
- `0` 或 `s`：跳过当前词并记入错题本
- `q`：提前结束、保存当前进度并打印本轮统计与错题列表

## 词表格式与进度文件说明

- 默认读取工作表的第 1 列（英文单词/词组）与第 2 列（中文释义），自动跳过首行表头（如 `基础` / `单词`）与空行，支持带空格词组及重复词条自动合并释义。
- 学习进度默认保存在与 `单词本.xlsx` 同目录的 `.progress.json`（已加入 `.gitignore`，Python 与 Go 版本格式完全互通，不会提交到 Git）。
