---
name: publish-static-release
description: Publish a static watch guide from an immutable preview, check the current release, and roll back a promotion on GitHub Pages.
---

# Publish a static release

Use this skill for the public watch guide in `edneycaleb-droid/yt-autopilot-site`. The source is `examples/release-desk/`. The existing homepage and policy pages have their own paths.

1. Check any new watch links against the exact channel's public YouTube feed. Put public assets and their license notices under the source directory. Keep asset links relative to the document.
2. Run `python -m unittest discover -s tooling -p 'test_*.py'`. Commit the intended source to the default branch and dispatch the **Release desk** workflow with `operation=stage`.
3. Wait for the stage run to pass. Open its printed revision at `https://edneycaleb-droid.github.io/yt-autopilot-site/release-desk/versions/REVISION/`. That address identifies the same site bytes after future promotions.
4. Read `release-desk/current/release.json` on the target branch. Dispatch **Release desk** with `operation=promote`, `revision` set to the staged full SHA-256 and `expect` set to the current full SHA-256. For the first release use `none`. If another release wins the race, read the current revision and review the changes before retrying.
5. The workflow requests a Pages build and verifies the live preview and current assets. Use **Verify release desk** for a later readback. Record the revision, URL and successful run.
6. For a rollback, dispatch **Release desk** with `operation=rollback` and the revision being replaced as `expect`. The previous release must already exist. Verify its public bytes and, if mirroring to Vercel, deploy that same approved Git commit using the companion skill.

For a local rehearsal, point `--root` at a temporary empty directory in the following commands.

```sh
python tooling/release.py stage --source examples/release-desk --root release-desk
python tooling/release.py status --root release-desk
python tooling/release.py promote --root release-desk --revision "$revision" --expect "$current"
python tooling/release.py verify --root release-desk
```
