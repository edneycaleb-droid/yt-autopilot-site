---
name: verify-static-mirrors
description: Deploy a specific public watch-guide revision on Vercel and compare the bytes served by Vercel and GitHub Pages.
---

# Mirror and verify a release

Use the authenticated Vercel connection for the dedicated project `yt-release-desk` in team `edneycaleb-8608s-projects`. The source repository is the public `edneycaleb-droid/yt-autopilot-site`. The release root directory is `release-desk/current`.

1. Fetch the Git commit produced by the successful Pages promotion or rollback. Read `release-desk/current/release.json` **at that commit** and check its revision against the intended SHA-256. Use only trusted public site assets.
2. In the Vercel connector, create a deployment in `yt-release-desk` with Git source type `github`, repository ID `1433782141`, and `ref` equal to that full Git commit. Select the existing static project root above. For a production update set `target` to `production`. A preview deployment can be made by omitting the target.
3. Poll the returned deployment ID until ready, then read its deployment-specific URL and the production alias. Record the actual production URL and commit. A build submission, project name, or HTTP 200 alone cannot establish a revision.
4. Fetch the marker and every named asset from the production alias and the Pages current URL. Check the expected release digest and each asset's SHA-256. Check the immutable Pages preview separately. A fresh read of the previously published revision after a rollback confirms that the stable URL moved.
5. Dispatch **Attest Pages and Vercel release** with the expected revision and both public production URLs. Download the resulting release-attestation artifact. This workflow runs the cross-host attestation helper for REA, Craft Anything, Scrapling and Crawl4AI evidence. Record the public source commit, manifest SHA-256 revision, verification receipt and watch-guide links together. On a mismatch, identify the host and path, then recheck the deployment and its alias before a new promotion.

```sh
python tooling/release.py verify-live \
  --base-url https://edneycaleb-droid.github.io/yt-autopilot-site/release-desk/ \
  --revision "$revision"
```
