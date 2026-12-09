# The README example image

`docs/example-brief.png` is a screenshot of the page that `scripts/render_brief.py` makes from a snapshot and a brief.

## Keep the inputs

Every time the image is made or changed, save these outside the repo, in `~/.fpl-brief/example-image/<date>-<what>/` on the maintainer's machine. Snapshots come from live FPL data for a real team, so they stay out of the repo.

- The snapshot JSON.
- The exact brief JSON used. It can differ from `examples/brief.json`: the image's note line does.
- The renderer's commit, and the Chrome version.
- The screenshot command and crop, and any edits such as the team name shown as "Example XI".

Without these the image can't be re-rendered faithfully. The 22 Nov 2026 snapshot wasn't kept, so on 9 Dec 2026 only the heading could be re-rendered (to London time). Its inputs are in `~/.fpl-brief/example-image/2026-12-09-london-heading/`.

## How it is made

- Light theme. Headless Chrome otherwise follows the computer's dark mode.
- 540 CSS px page at 2× (1,080 px wide), with the real fonts the page loads.
- The page keeps the browser's default 8 px body margin. So render a 556 px window and crop 16 px (8 CSS px) off each edge.

```bash
chrome --headless=new --disable-gpu --no-first-run --hide-scrollbars \
  --force-device-scale-factor=2 --blink-settings=preferredColorScheme=1 \
  --window-size=556,<height + 16> --virtual-time-budget=8000 \
  --run-all-compositor-stages-before-draw --screenshot=shot.png file:///path/to/brief.html
# then crop (16, 16, 1096, height*2 + 16)
```

Times on the example are London time.
