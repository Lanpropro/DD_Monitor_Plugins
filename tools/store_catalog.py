"""Build desktop store metadata from public official Releases, without executing any package."""
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import time
import urllib.request
import zipfile

from community_source import MAX_BYTES, VERSION, api, version_key

REPOSITORY = 'Lanpropro/DD_Monitor_Plugins'
BASE = f'https://github.com/{REPOSITORY}/releases'
UNLISTED = {'domestic_live', 'bili_live', 'danmaku_log'}
ARCHIVE = re.compile(r'([a-z][a-z0-9_-]*)-v?(' + VERSION + r'(?:-preview\.[1-9]\d*)?)\.zip')


def releases():
    page = 1
    while True:
        batch = api(f'repos/{REPOSITORY}/releases?per_page=100&page={page}')
        yield from batch
        if len(batch) < 100:
            break
        page += 1


def order(version):
    base, marker, number = version.partition('-preview.')
    if marker and not re.fullmatch('[1-9][0-9]*', number):
        raise ValueError('Invalid preview number')
    return version_key(base), not marker, int(number or '0')


def package_details(raw, pid, version):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        files = [item for item in archive.infolist() if not item.is_dir()]
        names = {item.filename for item in files}
        if (len(files) != len(names) or len(files) > 256 or sum(i.file_size for i in files) > MAX_BYTES
                or not {pid + '/plugin.json', pid + '/plugin.py'} <= names):
            raise ValueError('Missing, duplicate or oversized plugin files')
        for item in files:
            if (not item.filename.startswith(pid + '/') or re.search(r'[\\:\r\n]', item.filename)
                    or any(part in ('', '.', '..') for part in item.filename.split('/'))
                    or (item.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError('Invalid plugin file path')
        manifest = json.loads(archive.read(pid + '/plugin.json'))
        if (manifest['id'], manifest['version']) != (pid, version):
            raise ValueError('Plugin archive and manifest disagree')
        details = dict(schema=1, id=pid, version=version, name=manifest['name'], description=manifest['description'],
                       author=manifest.get('author', ''), min_app_version=manifest.get('min_app_version', '0.3'),
                       full_sha256=hashlib.sha256(raw).hexdigest(), icon_png='')
        if (not all(isinstance(details[k], str) for k in ('name', 'description', 'author'))
                or not details['name'].strip() or not details['description'].strip()):
            raise ValueError('Invalid plugin display metadata')
        version_key(details['min_app_version'])
        icon = pid + '/' + (manifest.get('icon') or '')
        if icon.lower().endswith('.png') and icon in names and archive.getinfo(icon).file_size <= 65536:
            png = archive.read(icon)
            if (len(png) >= 33 and png.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR')
                    and all(0 < int.from_bytes(png[i:i + 4], 'big') <= 512 for i in (16, 20))):
                details['icon_png'] = base64.b64encode(png).decode()
        return details


def catalog_entry(release, asset, pid, version, preview, fetch):
    tag = release['tag_name']
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', tag) or release['html_url'] != f'{BASE}/tag/{tag}':
        raise ValueError('Invalid official Release')
    result = dict(tag_name=tag, html_url=release['html_url'], published_at=release['published_at'],
                  body=release.get('body') or '', prerelease=preview, assets=[])

    def verified(item, limit):
        name = item['name']
        url = f'{BASE}/download/{tag}/{name}'
        if (item['state'] != 'uploaded' or item['browser_download_url'] != url
                or not 0 < item['size'] <= limit):
            raise ValueError('Unpublished, foreign or oversized Release asset: ' + name)
        data = fetch(url)
        if len(data) != item['size'] or 'sha256:' + hashlib.sha256(data).hexdigest() != item['digest']:
            raise ValueError('Release asset failed verification: ' + name)
        result['assets'].append({k: item[k] for k in ('name', 'size', 'digest', 'browser_download_url')})
        return data

    details = package_details(verified(asset, MAX_BYTES), pid, version)
    result['assets'][0]['catalog'] = details
    stem = asset['name'][:-4]
    companions = {item['name']: item for item in release['assets']}
    metadata, delta = companions.get(stem + '.meta.json'), companions.get(stem + '.delta.zip')
    if metadata:
        meta = json.loads(verified(metadata, 192 * 1024))
        if any(meta[k] != details[k] for k in ('schema', 'id', 'version', 'full_sha256')):
            raise ValueError('Wrong metadata companion')
        if delta and meta.get('delta'):
            verified(delta, asset['size'] - 1)
            source = meta['delta']['from_version']
            declared = dict(name=delta['name'], from_version=source, size=delta['size'], sha256=delta['digest'][7:])
            if order(source) >= order(version) or any(meta['delta'][k] != v for k, v in declared.items()):
                raise ValueError('Wrong delta companion')
            details['delta'] = declared
    return result


def catalogs(published, fetch):
    latest = {}
    for release in published:
        if release['draft'] or not release.get('published_at'):
            continue
        for asset in release['assets']:
            match = ARCHIVE.fullmatch(asset['name'])
            if not match:
                continue
            pid, version = match[1].replace('-', '_'), match[2]
            if pid in UNLISTED:
                continue
            preview = release['prerelease'] or '-preview.' in version
            key = pid, preview
            if key not in latest or order(version) > order(latest[key][0]):
                latest[key] = version, release, asset
    if not any(not preview for pid, preview in latest):
        raise ValueError('Refusing to publish an empty official feed')
    entries = [catalog_entry(release, asset, pid, version, preview, fetch)
               for (pid, preview), (version, release, asset) in sorted(latest.items())]
    now = int(time.time())
    return {channel: dict(schema=1, repository=REPOSITORY, generated_at=now, channel=channel,
                          releases=[r for r in entries if channel == 'preview' or not r['prerelease']])
            for channel in ('stable', 'preview')}


def download(url):
    with urllib.request.urlopen(url, timeout=45) as response:
        return response.read(MAX_BYTES + 1)


def write_payloads(root, docs):
    folder = root / 'work/store'
    folder.mkdir(parents=True, exist_ok=True)
    for channel, doc in docs.items():
        (folder / (channel + '.payload')).write_bytes(json.dumps(doc, ensure_ascii=False,
                                                                  separators=(',', ':')).encode())


if __name__ == '__main__':
    write_payloads(Path.cwd(), catalogs(releases(), download))
