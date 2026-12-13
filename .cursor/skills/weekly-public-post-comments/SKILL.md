---
name: weekly-public-post-comments
description: >-
  Fallback for weekly note/Substack comments when Fly auto-comments are weak
  or missing. Primary path is Fly weekly_summary_job (article search + LLM).
  Use when docs/summaries/weekly/note or weekly/substack still has ranks+URL
  only, the user mentions Wxx comments, or a paste-ready draft needs repair.
---

# Weekly note / Substack comments

## Primary path (do not reinvent)

**Fly** `weekly_summary_job`（月曜 06:30 JST）が順位＋同週記事コメント付きの
`note/YYYY-Www.md` / `substack/YYYY-Www.md` を出す（最大3件）。人が貼るだけが本線。

**必須:** note（日本語）と Substack（英語）のホットトピックは、**全件に同週公開記事コメント**を付ける。順位＋裸URL／Wikipedia要旨だけの状態で出さない。題の差し替え・手直し後も同じ。

この skill は **自動コメントが弱い・欠けている週の救済**、またはユーザーが
明示的に直してほしいときだけ使う。

## When to run this skill

1. Newest note/substack still has ranks + bare URL (or TMDB/og blurb only).
2. User asks to fix / deepen comments for Wxx.
3. Fly job missed comments for one region.
4. Topics were swapped (e.g. exclude repeats) and replacements lack comments.

No-op when every topic already has a proper comment paragraph.

## Comment rules

Write only what that page states. Do not explain the rank from a different
story, and do not guess why it trended.

- Same ISO week as the post (Monday–Sunday JST). A publisher page for the same
  work may be older when the topic already used that page in a prior week
  (example: HUNTER×HUNTER 39 and the Shueisha contents page), or when the
  observation URL is itself the article (example: a Qiita post from earlier in
  the month). Prefer a same-week page when one exists.
- One short paragraph, then the article URL on the same line. Remove the bare
  observation URL when the comment URL replaces it.
- Japanese: `日付、媒体は、〜と書きました。〜とも書いています。 URL`
- English: `On DATE, OUTLET reported that …. URL` or one concrete fact from the
  page (who, what, when), not the boilerplate intro.
- Open the page and check the date and the sentences before writing. A title
  alone is not enough.
- Leave a topic alone when it already has a specific comment in the right form.

## Do not add

- The weekly brief list, category explainers, or an email / Gumroad pitch
- A reason that is not in the cited page
- A second comment that repeats the rank paragraph

## Do not skip

- Shipping note/Substack paste while any topic is still URL-only
- Waiting for the user to say「また分析がない」
- Leaving JP or EN hot topics without article comments after a manual edit

Spec: `docs/summaries/weekly/brief_note_substack.md`.
