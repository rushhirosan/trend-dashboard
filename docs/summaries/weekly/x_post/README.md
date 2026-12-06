# X（旧Twitter）週次ポスト案

週次 note / Substack のホットトピック3件だけを、文字数を抑えた投稿案にする場所。

| パス | 内容 |
|------|------|
| `YYYY-Www.md` | その週の **日本語ポスト** と **英語ポスト**（各1本） |

## 生成

**note / Substack を書いたあと**に自動生成する（Fly `weekly_summary_job` および `generate_ai_weekly_summary.py --write`）。  
実装: `services/summary/weekly_x_post.py`。貼り付けは手動。

## 書き方

- トピックは **最大3つ**。順位の入れ替わり・記事コメントは書かない
- ソース表記の括弧は **半角** `(Qiita)`（全角 `（）` は使わない・文字数節約）
- 貼り付け用は短題＋ソース＋URL（空白行なし・無料枠280字目安）
- Markdown ハイパーリンクはファイル下部の参照用
- 末尾にダッシュボードへのリンク（`utm_source=x&utm_medium=weekly&utm_campaign=YYYY-Www`）
- JP → `https://trends-dashboard.com/` ／ EN → `https://trends-dashboard.com/us`

正本の題・URL は同週の `../note/YYYY-Www.md`（JP）と `../substack/YYYY-Www.md`（EN）。
