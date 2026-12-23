"""Download the pinned mihomo kernel from its official GitHub release and
verify the SHA-256 digest published by the GitHub API for that asset.

Version and asset are pinned; bump both together after reviewing the
upstream release. No shell pipelines, no unpinned 'latest'.
"""
import gzip
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

VERSION = 'v1.19.35'
ASSET = f'mihomo-linux-amd64-compatible-{VERSION}.gz'
REPO = 'MetaCubeX/mihomo'


def main():
    dest = Path(sys.argv[1] if len(sys.argv) > 1 else '.tools/mihomo')
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'vpn-radar-ci'}
    token = os.environ.get('GH_TOKEN', '')
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request(
        f'https://api.github.com/repos/{REPO}/releases/tags/{VERSION}', headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        release = json.load(resp)
    asset = next((a for a in release.get('assets', []) if a.get('name') == ASSET), None)
    if not asset:
        raise SystemExit(f'asset {ASSET} not found in {REPO} {VERSION}')
    digest = str(asset.get('digest') or '')
    if not digest.startswith('sha256:'):
        raise SystemExit('release asset has no sha256 digest; refusing unverified download')
    req = urllib.request.Request(asset['browser_download_url'],
                                 headers={'User-Agent': 'vpn-radar-ci'})
    with urllib.request.urlopen(req, timeout=300) as resp:
        payload = resp.read()
    actual = hashlib.sha256(payload).hexdigest()
    if actual != digest.split(':', 1)[1]:
        raise SystemExit(f'sha256 mismatch for {ASSET}: {actual} != {digest}')
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(gzip.decompress(payload))
    dest.chmod(0o755)
    print(f'mihomo {VERSION} verified sha256={actual} -> {dest}')


if __name__ == '__main__':
    main()
