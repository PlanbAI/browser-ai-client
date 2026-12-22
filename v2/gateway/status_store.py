"""Persist safe provider state, never prompts or credentials."""
import json
import logging
import os
import tempfile

from .service import PAUSED

log = logging.getLogger(__name__)


class StatusStore:
    def __init__(self, path, slots):
        self.path, self.slots = path, slots

    def load(self):
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text())
            if not isinstance(data, dict):
                raise ValueError('invalid status')
            for name, saved in data.items():
                slot = self.slots.get(name)
                if not slot or not isinstance(saved, dict):
                    continue
                state = saved.get('state')
                if state not in PAUSED | {'READY', 'UNVERIFIED'}:
                    continue
                last_success = saved.get('last_success')
                if last_success is not None and (not isinstance(last_success, (int, float)) or isinstance(last_success, bool)):
                    continue
                if state == 'READY' and last_success is None:
                    continue
                slot.state = state
                slot.last_success = last_success
                slot.last_check = saved.get('last_check') if isinstance(saved.get('last_check'), (int, float)) else None
                slot.last_probe = saved.get('last_probe') if isinstance(saved.get('last_probe'), (int, float)) else None
                slot.last_error = saved.get('last_error') if isinstance(saved.get('last_error'), str) else None
                limits = saved.get('attachment_limits', {})
                if isinstance(limits, dict):
                    slot.attachment_limits = {k: v for k, v in limits.items()
                                              if k in ('images', 'files') and type(v) in (float, int)
                                              and 0 < v < float('inf')}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            log.warning('Could not load provider status; starting unverified')

    def save(self):
        if self.path is None:
            return
        tmp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            data = {name: {key: getattr(slot, key) for key in
                           ('state', 'last_success', 'last_check', 'last_error', 'last_probe', 'attachment_limits')}
                    for name, slot in self.slots.items()}
            fd, tmp = tempfile.mkstemp(prefix='.provider-status-', dir=self.path.parent)
            if hasattr(os, 'fchmod'):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'w') as stream:
                json.dump(data, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        except OSError:
            log.warning('Could not persist provider status')
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
