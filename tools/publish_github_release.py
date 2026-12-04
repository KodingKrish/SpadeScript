#!/usr/bin/env python3
"""
Creates (or updates) a GitHub Release for KodingKrish/SpadeScript and uploads
packaged OS and language release archives from dist/releases/.
"""

import argparse
import json
import mimetypes
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request


def api_request(method: str, url: str, token: str, body: bytes | None = None, content_type: str = "application/json") -> tuple[int, dict | list | str]:
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "SpadeScript-Release-Tool")
    if body is not None:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, raw


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish compiled OS & language artifacts to a GitHub Release.")
    parser.add_argument("--repo", default="KodingKrish/SpadeScript", help="owner/repo (default: KodingKrish/SpadeScript)")
    parser.add_argument("--tag", required=True, help="Release tag, e.g. v0.1.0-build-20261204")
    parser.add_argument("--title", default="", help="Release title (defaults to tag)")
    parser.add_argument("--notes", default="Automated OS and language target release bundle.", help="Release notes")
    parser.add_argument("--assets-dir", default="/home/root1/SpadeScript/dist/releases", help="Directory with release archives")
    parser.add_argument("--token-env", default="GH_PAT", help="Environment variable holding GitHub PAT (default: GH_PAT)")
    args = parser.parse_args()

    token = os.environ.get(args.token_env) or os.environ.get("GITHUB_TOKEN") or ""
    if not token:
        print(f"Error: set {args.token_env} (or GITHUB_TOKEN) before publishing release.", file=sys.stderr)
        return 1

    assets_dir = pathlib.Path(args.assets_dir)
    files = sorted([p for p in assets_dir.iterdir() if p.is_file()]) if assets_dir.is_dir() else []
    if not files:
        print(f"Error: no release assets found in {assets_dir}", file=sys.stderr)
        return 1

    base_api = f"https://api.github.com/repos/{args.repo}"
    rel_url = f"{base_api}/releases/tags/{urllib.parse.quote(args.tag)}"
    status, payload = api_request("GET", rel_url, token)

    if status == 200 and isinstance(payload, dict):
        release = payload
        print(f"Using existing release {args.tag} (id={release.get('id')})")
    else:
        create_body = json.dumps(
            {
                "tag_name": args.tag,
                "name": args.title or args.tag,
                "body": args.notes,
                "draft": False,
                "prerelease": False,
            }
        ).encode("utf-8")
        c_status, c_payload = api_request("POST", f"{base_api}/releases", token, body=create_body)
        if c_status not in (200, 201) or not isinstance(c_payload, dict):
            print(f"Error creating release ({c_status}): {c_payload}", file=sys.stderr)
            return 1
        release = c_payload
        print(f"Created release {args.tag} (id={release.get('id')})")

    upload_template = str(release.get("upload_url", "")).split("{", 1)[0]
    if not upload_template:
        print("Error: missing upload_url on release payload.", file=sys.stderr)
        return 1

    existing_assets = {
        a.get("name"): a.get("id")
        for a in (release.get("assets") or [])
        if isinstance(a, dict) and a.get("name")
    }

    for asset_path in files:
        if asset_path.name in existing_assets:
            asset_id = existing_assets[asset_path.name]
            api_request("DELETE", f"{base_api}/releases/assets/{asset_id}", token)
            print(f"Replaced existing asset: {asset_path.name}")

        q_name = urllib.parse.quote(asset_path.name)
        up_url = f"{upload_template}?name={q_name}"
        ctype, _ = mimetypes.guess_type(str(asset_path))
        up_status, up_payload = api_request(
            "POST",
            up_url,
            token,
            body=asset_path.read_bytes(),
            content_type=ctype or "application/gzip",
        )
        if up_status not in (200, 201):
            print(f"Failed uploading {asset_path.name} ({up_status}): {up_payload}", file=sys.stderr)
            return 1
        size_kb = asset_path.stat().st_size / 1024.0
        print(f"Uploaded asset: {asset_path.name} ({size_kb:.1f} KB)")

    html_url = release.get("html_url", f"https://github.com/{args.repo}/releases")
    print(f"Release ready: {html_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
