# assets/

Drop the following image files in this folder — the main `README.md`
already references them by these exact filenames.

| Filename | Used for | Suggested spec |
|---|---|---|
| `proxmox-logo.svg` | Logo row at the top of the README | Official Proxmox logo, transparent background, ~48px tall |
| `docker-logo.png` | Logo row at the top of the README | Official Docker logo, transparent background, ~48px tall |
| `claude-logo.svg` | Logo row at the top of the README | Official Claude/Anthropic logo, transparent background, ~48px tall |
| `mcp-logo.png` | Logo row at the top of the README | Model Context Protocol logo, transparent background, ~48px tall |
| `proxmox-ui-screenshot.png` | "Verifying the deployment" section | Screenshot of the Proxmox web UI with CT 901 visible and running, ~800px wide |

Notes:

- Pull the official logo files from each project's own press/brand kit
  rather than a random web search result, to make sure you're using an
  asset they're actually fine with being redistributed and that it's
  current.
- Keep logo heights consistent (all ~48px) so the top row lines up evenly.
- PNG with a transparent background works best across GitHub's light and
  dark themes; SVG also works if you'd rather swap the extension in the
  `<img>` tags in `README.md` (and in `python-script.py`'s embedded copy —
  keep both in sync).
- This folder — and everything in it — is tracked in git (unlike the
  generated `.sh` scripts), since these images are meant to be published
  with the repo.
