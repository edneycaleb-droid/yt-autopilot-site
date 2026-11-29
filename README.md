# YT Autopilot

[The watch guide on Vercel](https://yt-release-desk.vercel.app/) and [its independent GitHub Pages edition](https://edneycaleb-droid.github.io/yt-autopilot-site/release-desk/current/) feature public videos from Caleb Edney and Kerosene Hour. The [application home and policies](https://edneycaleb-droid.github.io/yt-autopilot-site/) are served at the site root.

## Publish the watch guide

Edit the static files in `examples/release-desk/`. Push the source, then run [Release desk](https://github.com/edneycaleb-droid/yt-autopilot-site/actions/workflows/release-desk.yml) with `operation=stage`. The workflow prints a SHA-256 for the complete set of named assets and serves an immutable preview at `release-desk/versions/<sha256>/`.

To promote that preview, run the same workflow with `operation=promote`, the staged revision and the expected current revision. A rollback takes `operation=rollback` and the revision being replaced. Both operations publish the change in a single Git commit. The public readback verifies each file. Independent Git hosting keeps both preview URLs available after rollback.

[Publication skill](.agents/skills/publish-static-release/SKILL.md) · [Mirror and verification skill](.agents/skills/verify-static-mirrors/SKILL.md)

## Verify both hosts

[Verify release desk](https://github.com/edneycaleb-droid/yt-autopilot-site/actions/workflows/release-desk-verify.yml) checks the immutable Pages preview and optionally the current release. [Attest Pages and Vercel release](https://github.com/edneycaleb-droid/yt-autopilot-site/actions/workflows/release-desk-attestation.yml) verifies the supplied SHA-256 on both hosts. It uses Scrapling and Crawl4AI to read the watch page, REA to hash a deterministic archive, and Craft Anything to verify its members. Each successful run saves a downloadable JSON receipt.

[Verified watch-guide release](tooling/watch-guide-attestation.json) · [Live rollback run](https://github.com/edneycaleb-droid/yt-autopilot-site/actions/runs/46288150526) · [Restored production run](https://github.com/edneycaleb-droid/yt-autopilot-site/actions/runs/46288268917)

This project serves static sites built from trusted repository files. Publishing videos to YouTube uses its own channel worker.
