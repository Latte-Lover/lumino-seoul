# Lumino Seoul

0-KRW, policy-compliant automated marketing & media pipeline for **Lumino Seoul** (`@scnd_life_forme`) — English-speaking Seoul film-toned portrait photography ([Book on Airbnb](https://www.airbnb.com/sv/lumino-seoul)).

## Live Site & Public Media CDN
- **English Portfolio:** `https://latte-lover.github.io/lumino-seoul/`
- **Simplified Chinese (2027 CNY Seoul City Walk):** `https://latte-lover.github.io/lumino-seoul/zh/`
- **Japanese Portrait Guide:** `https://latte-lover.github.io/lumino-seoul/ja/`
- **SEO Travel Guides:**
  - `https://latte-lover.github.io/lumino-seoul/guides/seoul-hidden-alley-photo-spots.html`
  - `https://latte-lover.github.io/lumino-seoul/guides/winter-seoul-photoshoot-guide.html`

## Quickstart

### 1. Render 9:16 Instagram Reels (FFmpeg + Pillow)
```bash
# Cinematic Ken Burns + crossfades (~10.7s, 1080x1920 30fps H.264 yuv420p)
python3 scripts/render_reel.py --mode cinematic \
  --images assets/photos/hanna_DSC01701.jpg assets/photos/okhap_DSC06185.jpg assets/photos/hanna_DSC01103.jpg assets/photos/okhap_DSC06079.jpg assets/photos/hanna_DSC01713.jpg \
  --output generated/reels/seoul_alleys.mp4

# Auto-render any drop folder into generated/reels/
python3 scripts/render_reel.py --mode rhythm --drop-dir /path/to/new_photos
```

### 2. Official Meta Instagram Graph API Publisher (v21.0)
See [`docs/META_SETUP.md`](docs/META_SETUP.md) for the one-time 10-minute Meta setup.
```bash
python3 scripts/ig_publish.py --list
python3 scripts/ig_publish.py --dry-run
python3 scripts/ig_publish.py --check-token
python3 scripts/ig_publish.py --next
```

### 3. Run Automated Tests
```bash
python3 -m unittest discover -s tests -v
```
