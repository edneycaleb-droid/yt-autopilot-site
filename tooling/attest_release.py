#!/usr/bin/env python3
"""Attest one release as served by the project's Pages and Vercel deployments."""

import argparse
from datetime import datetime, timezone
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator
from scrapling import Selector

from release import MARKER, MAX_FILE, MAX_FILES, MAX_MARKER, MAX_TOTAL, digest, parse_marker, require, sha

PAGES = "https://edneycaleb-droid.github.io/yt-autopilot-site/release-desk/"
VERCEL = "https://yt-release-desk.vercel.app/"
REA_COMMIT = "72c0f5caf2b3c19144c6bc8c50a7361a76f2c103"
REA_ENTRY_SHA = "a7fd6fa0e516dff67d89da4278a90604bc82945d9946f3a2d63eff4c6a71ccef"
CRAFT_RELEASE = "v0.6.1"
CRAFT_BIN_SHA = "48272fc45ba816c773eaf3d4bf82105d3157c3a61f53be640d949d95ddccf99b"
PYTHON_SOURCES = {
    "scrapling": ("D4Vinci/Scrapling", "3a4bb5b0a008233c85269a0a38a6d08edd4ce329"),
    "crawl4ai": ("unclecode/crawl4ai", "7fc14a5a715636cebb0cb1620be55b292f3db910"),
}


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, connection, code, message, headers, url):
        return None


def check_urls(pages_url, vercel_url, revision):
    release_dirs = ("current/", f"versions/{revision}/")
    require(pages_url in {PAGES + path for path in release_dirs}, "unexpected Pages release URL")
    vercel_paths = {"", *release_dirs, *("release-desk/" + path for path in release_dirs)}
    require(vercel_url in {VERCEL + path for path in vercel_paths}, "unexpected Vercel release URL")


def bounded_fetch(client, url, limit):
    request = Request(url, headers={"User-Agent": "release-desk-attestation/1", "Accept-Encoding": "identity",
                                    "Cache-Control": "no-cache"})
    with client.open(request, timeout=30) as response:
        require(response.status == 200 and response.geturl() == url, f"unexpected response for {url}")
        require(response.headers.get("Content-Encoding", "identity") == "identity", f"encoded response at {url}")
        size = response.headers.get("Content-Length")
        if size is not None:
            require(0 <= int(size) <= limit, f"size limit exceeded at {url}")
        data = response.read(limit + 1)
        require(len(data) <= limit and (size is None or len(data) == int(size)), f"invalid size at {url}")
        return data


def inspect_index(data, base_url, files):
    doc = Selector(data, url=base_url)
    urls = []
    for attr in ("href", "src"):
        urls.extend(doc.css(f"[{attr}]::attr({attr})").getall())
    linked_assets = set()
    for value in urls:
        linked = urljoin(base_url, value).split("?", 1)[0].split("#", 1)[0]
        if linked.startswith(base_url) and linked[len(base_url):] in files:
            linked_assets.add(linked[len(base_url):])
    body = doc.css("main") or doc.css("body") or [doc]
    markdown = DefaultMarkdownGenerator().generate_markdown(body[0].get(), base_url=base_url).raw_markdown
    return {"scrapling_linked_assets": sorted(linked_assets), "crawl4ai_markdown_sha256": sha(markdown.encode()),
            "crawl4ai_markdown_characters": len(markdown)}


def add_member(archive, members, path, data):
    archive.writestr(zipfile.ZipInfo(path), data)
    members[path] = sha(data)


def capture(client, base_url, revision, label, archive, members):
    raw = bounded_fetch(client, base_url + MARKER, MAX_MARKER)
    if base_url.endswith("/current/"):
        target = "current"
    elif "/versions/" in urlsplit(base_url).path:
        target = "preview"
    else:
        target = "current" if "transition" in json.loads(raw) else "preview"
    manifest = parse_marker(raw, target, revision)
    add_member(archive, members, f"manifests/{label}.json", raw)
    total = 0
    for path, expected in sorted(manifest["files"].items()):
        data = bounded_fetch(client, base_url + path, min(MAX_FILE, MAX_TOTAL - total))
        require(sha(data) == expected, f"asset digest mismatch at {base_url}{path}")
        total += len(data)
        if label == "pages":
            add_member(archive, members, "assets/" + path, data)
        else:
            require(members.get("assets/" + path) == expected, f"host disagreement at {path}")
        if path == "index.html":
            content = inspect_index(data, base_url, manifest["files"])
    default_document_sha256 = sha(bounded_fetch(client, base_url, MAX_FILE))
    require(default_document_sha256 == manifest["files"]["index.html"],
            f"default document differs from index.html at {base_url}")
    # A current alias may change during the multiple requests above.
    recheck_url = base_url + MARKER + "?attest=" + secrets.token_hex(12)
    require(bounded_fetch(client, recheck_url, MAX_MARKER) == raw, f"release changed at {base_url}")
    return {"url": base_url, "target": target, "release_json_sha256": sha(raw), "verified_files": len(manifest["files"]),
            "verified_bytes": total, "default_document_sha256": default_document_sha256, "page": content}


def check_tools(rea_entry, craft_bin):
    require(sha(rea_entry.read_bytes()) == REA_ENTRY_SHA, "unexpected REA entry script")
    require(sha(craft_bin.read_bytes()) == CRAFT_BIN_SHA, "unexpected Craft Anything executable")
    pins = {"rea": REA_COMMIT, "craft_anything": CRAFT_RELEASE}
    for name, (repo, commit) in PYTHON_SOURCES.items():
        meta = json.loads(distribution(name).read_text("direct_url.json") or "{}")
        require(meta.get("url", "").removesuffix(".git").lower() == ("https://github.com/" + repo).lower()
                and meta.get("vcs_info", {}).get("commit_id") == commit, f"unexpected {name} installation")
        pins[name] = commit
    return pins


def inspect_archive(archive_path, members, rea_entry, craft_bin):
    def invoke(args):
        result = subprocess.run(args, capture_output=True, timeout=180, check=True)
        return json.loads(result.stdout)

    checksum = sha(archive_path.read_bytes())
    rea = invoke(["node", str(rea_entry), "inspect-artifact", str(archive_path), "--detail", "complete", "--json"])
    require(rea["subject"]["identity"]["sha256"] == checksum, "REA archive digest mismatch")
    craft = invoke([str(craft_bin), "--deep", "core-archive-show", "--path", str(archive_path),
                    "--max-depth", "0", "--limit", str(MAX_FILES + 2), "--max-entries", str(MAX_FILES + 2),
                    "--max-total-bytes", str(MAX_TOTAL + MAX_MARKER * 2)])
    entries = craft["result"]["entries"]
    require(craft["coverage"]["status"] == "complete" and not craft["result"]["contradictions"],
            "incomplete Craft Anything archive verification")
    require(len(entries) == len(members) and {i["path"]: i["sha256"] for i in entries} == members,
            "Craft Anything archive members differ from public files")
    return {"sha256": checksum, "members_verified": len(entries), "rea_evidence_id": rea["evidence_id"],
            "craft_anything_evidence_id": craft["id"]}


def attest(revision, pages_url, vercel_url, rea_entry, craft_bin):
    digest(revision)
    check_urls(pages_url, vercel_url, revision)
    pins = check_tools(rea_entry, craft_bin)
    client = build_opener(NoRedirects())
    members = {}
    with tempfile.TemporaryDirectory(prefix="release-desk-attestation-") as directory:
        path = Path(directory) / "release.zip"
        with zipfile.ZipFile(path, "w") as archive:
            hosts = {name: capture(client, url, revision, name, archive, members)
                     for name, url in (("pages", pages_url), ("vercel", vercel_url))}
        evidence = inspect_archive(path, members, rea_entry, craft_bin)
    return {"verified_at": datetime.now(timezone.utc).isoformat(), "revision": revision,
            "tools": pins, "hosts": hosts, "archive": evidence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--pages-url", default=PAGES + "current/")
    parser.add_argument("--vercel-url", default=VERCEL)
    parser.add_argument("--rea-entry", type=Path, default=os.getenv("REA_ENTRY"), required=not os.getenv("REA_ENTRY"))
    parser.add_argument("--craft-bin", type=Path, default=os.getenv("CRAFT_BIN"), required=not os.getenv("CRAFT_BIN"))
    args = parser.parse_args()
    proof = attest(args.revision, args.pages_url, args.vercel_url, args.rea_entry.resolve(), args.craft_bin.resolve())
    print(json.dumps(proof, indent=2, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RecursionError, subprocess.SubprocessError) as error:
        sys.exit(f"attestation: {error}")
