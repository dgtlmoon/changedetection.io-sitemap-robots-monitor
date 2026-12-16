"""The line under the watch in the watch list, and if a round is open. In memory, these are asked for all the time."""
import json
import os

from loguru import logger

from . import PROCESSOR_NAME

NEXT_PART_SECONDS = 60
_known = {}  # uuid -> {'text': str, 'open': seconds until the next part, or 0}
_normal = {}  # uuid -> seconds between its checks as they are set, without our parts


def _path(directory):
    return os.path.join(directory, f'{PROCESSOR_NAME}-status.json')


def get(watch):
    uuid = watch.get('uuid')
    if uuid not in _known:
        # Once for each watch after a restart
        try:
            with open(_path(watch.data_dir), encoding='utf-8') as f:
                _known[uuid] = json.load(f)
        except (OSError, ValueError, TypeError):
            _known[uuid] = {}
    return _known[uuid]


def put(watch, text, is_open=0):
    status = {'text': text, 'open': is_open}
    if get(watch) == status and os.path.isfile(_path(watch.data_dir)):
        return
    _known[watch.get('uuid')] = status
    path = _path(watch.data_dir)
    try:
        with open(f'{path}.tmp', 'w', encoding='utf-8') as f:
            json.dump(status, f)
        os.replace(f'{path}.tmp', path)
    except OSError as e:
        logger.warning(f"Sitemap Monitor: could not save {path}: {e}")


def set_normal_seconds(watch, seconds):
    _normal[watch.get('uuid')] = seconds


def normal_seconds(watch):
    """0 when not known"""
    return _normal.get(watch.get('uuid')) or 0
