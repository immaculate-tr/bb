# RSS AI Editor for GitHub Pages

A GitHub Actions workflow that checks RSS feeds every 30 minutes, uses a local Ollama model (no external AI API key), classifies new stories, creates Turkish titles, and publishes a single `rss.xml` containing the newest 50 items.

## Important limits

- The AI model runs locally on a GitHub-hosted runner. No OpenRouter, paid AI API, or API key is used.
- This is **not literally unlimited**: GitHub Actions has scheduling, runtime, and platform limits. Scheduled runs can be delayed.
- The bundled default model is `llama3.2:3b`. It is much smaller and less capable than Llama 3.3 70B. A 70B model is not practical on a standard GitHub-hosted runner.
- The feed processor uses content actually supplied in RSS (`content:encoded`, `content`, or `description`). If a publisher only supplies a short summary, the software cannot turn that into the missing full article without separately fetching the publisher's website. It does not scrape article pages.
- Re-publication rights are the user's responsibility. Only publish full text and media where the publisher's terms or permission allow it.

## What it does

- Checks the configured RSS feeds every 30 minutes.
- Uses the RSS-provided article body, preferring `content:encoded` / `content`.
- Classifies items into Technology, Current Affairs, Economy, Sports, Science, Health, World, Automotive, Education, Culture and Arts, or General.
- Generates a Turkish title between 50 and 60 characters after removing punctuation.
- Keeps the article body from the feed rather than replacing it with a summary.
- Centers images and makes them responsive.
- Preserves supported video embeds from YouTube, Vimeo, and Dailymotion. Direct video files remain HTML5 video because an MP4 file is not an iframe embed.
- Merges new items with the previous `rss.xml`, deduplicates by GUID/link, and keeps only the newest 50.
- Writes only `rss.xml` as the feed output. No `data/`, database, or processed-history file is created.

## Setup

1. Create a **public** GitHub repository. Public repositories are the practical choice for using standard GitHub-hosted runners without consuming private-repository included minutes, subject to GitHub's current policies.
2. Upload all files from this project to the repository root.
3. Edit `config.json`:
   - Add/remove RSS URLs in `feeds`.
   - Set `site_url` to your GitHub Pages URL, for example `https://USERNAME.github.io/REPOSITORY/`.
   - Set `feed_title` if desired.
4. In GitHub, open **Settings → Pages**:
   - Source: **Deploy from a branch**
   - Branch: `main`
   - Folder: `/ (root)`
   - Save.
5. Open **Settings → Actions → General → Workflow permissions** and select **Read and write permissions**.
6. Open **Actions**, select **RSS AI Editor**, and click **Run workflow** once.
7. Your feed will be at `https://USERNAME.github.io/REPOSITORY/rss.xml`.

## Files

- `config.json`: RSS sources and feed metadata.
- `.github/workflows/rss-update.yml`: scheduled workflow.
- `scripts/rss_editor.py`: RSS parsing, local AI title/category generation, XML output.

## Title validation

The title generator removes punctuation and validates the final title length. It retries the local model when needed and uses a deterministic fallback if the model output is invalid. The final title is always 50–60 characters and contains no Unicode punctuation characters.

## No separate history storage

The previous `rss.xml` is the only history used to avoid duplicates. When a new feed is generated, older items beyond the newest 50 are dropped. Git itself may retain prior versions in repository history; this project does not create a separate archive or data folder.

## Source URLs

The original article URL is retained in the RSS item's standard `<link>` and `<guid>` metadata so RSS readers can identify the item. It is **not printed as a visible source URL or source credit inside the article HTML**. If you want even the RSS metadata link removed, that can reduce compatibility with feed readers and Blogger importers.

## Blogger HTML

The item body is placed in `content:encoded` as Blogger-compatible HTML. RSS does not guarantee that every reader displays iframe embeds. Some platforms also block external iframes for security. Images are centered with responsive inline styles.

## Troubleshooting

- If the workflow cannot access the feed, check the URL and whether the publisher blocks automated requests.
- If a feed only contains summaries, the output will contain only the text the feed actually supplies.
- If Ollama/model download fails, the workflow stops instead of silently pretending AI processing succeeded.
- If the first run is slow, this is expected: the model must be downloaded and cached.
