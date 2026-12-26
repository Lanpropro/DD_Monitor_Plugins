"""Persist only core-verified subscription bytes, isolated by saved profile."""
import hashlib
import os

from .configuration import MAX_PROFILE


def cache_path(directory, options):
    name = hashlib.sha256(options.profile_id.encode()).hexdigest()
    return directory / 'subscriptions' / (name + '.cache')


def _checksum(options, data):
    digest = hashlib.sha256()
    for value in (options.profile_id, options.profile.strip(), options.user_agent):
        digest.update(value.encode() + b'\0')
    digest.update(data)
    return digest.digest()


def read_cache(directory, options):
    try:
        with cache_path(directory, options).open('rb') as stream:
            checksum = stream.read(32)
            data = stream.read(MAX_PROFILE + 1)
    except OSError:
        return None
    if 0 < len(data) <= MAX_PROFILE and checksum == _checksum(options, data):
        return data
    return None


def save_cache(directory, options, data):
    path = cache_path(directory, options)
    path.parent.mkdir(exist_ok=True)
    temporary = path.with_suffix('.tmp')
    try:
        with temporary.open('wb') as stream:
            os.chmod(temporary, 0o600)
            stream.write(_checksum(options, data))
            stream.write(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def legacy_cache(directory, options, profiles):
    # v1.0 kept one unlabelled download, even before validating its nodes.
    # Only consider a sole matching subscription. The core must also reproduce its node map.
    subscriptions = [profile for profile in profiles if profile.source == 'url']
    if len(subscriptions) != 1 or (directory / 'subscriptions').exists():
        return None
    saved = subscriptions[0]
    if not saved.nodes or (saved.id, saved.profile, saved.user_agent) != (
            options.profile_id, options.profile, options.user_agent):
        return None
    try:
        with (directory / 'subscription.txt').open('rb') as stream:
            data = stream.read(MAX_PROFILE + 1)
    except OSError:
        return None
    if 0 < len(data) <= MAX_PROFILE:
        return data, saved.nodes
    return None
