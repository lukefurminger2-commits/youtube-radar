# YouTube Radar

A daily search for Pokémon/Nintendo videos that are beating their channel's usual views, plus an idea
tester and an idea bank, all in one password-protected web page.

## How it works
- **Daily radar** (`sweep.py`, runs 08:23 UTC every day): searches YouTube, scores each video against
  its channel's median of the last 10 long videos, and saves the results.
- **Test ideas** (`test_ideas.py`): runs when you press *Run test* on the page (or Actions > Test ideas >
  Run workflow, one idea per line as `Title | search words`).
- **Web page** (`docs/index.html`): Radar, Test ideas and Ideas tabs.

## Privacy
With a `RADAR_PASSWORD` secret, everything saved here is encrypted (AES-256-GCM, key from your
password via PBKDF2-SHA256, 310,000 rounds). The page decrypts it in your browser; the password never
leaves your device. Without the password the files are unreadable, even if this repository is public.
**If you forget the password, the saved data can't be recovered** (export your ideas as CSV now and then).

## Setup (once)
1. Settings > Secrets and variables > Actions > New repository secret: `RADAR_PASSWORD`. Use a long password you'll remember.
2. Actions > Daily radar > Run workflow (creates the first encrypted results).
3. Settings > Pages: Deploy from a branch, `main`, folder `/docs`. (Free Pages need a public repo.)
4. On the page: Settings > add a fine-grained GitHub token for this repository only, with
   **Actions: read and write** and **Contents: read and write**. It's stored only on your device, encrypted.

YouTube allowance: 10,000 units a day. The radar uses about 2,100; each tested idea about 100.
