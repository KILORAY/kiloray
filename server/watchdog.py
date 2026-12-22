"""72-hour self-healing watchdog with tiered recovery, retry caps, quarantine, and durable fault logs."""
import collections
import json
import pathlib
import threading
import time

DEFAULT_WINDOW_SECONDS = 1800.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_BACKOFF = 30.0
MAX_EVENTS = 200
MAX_LOG_BYTES = 1024 * 1024  # 1 MiB rotation threshold


class SelfHealingWatchdog:
    """Tracks guest anomalies, enforces tiered recovery with backoff/caps, and persists fault events."""

    def __init__(
        self,
        *,
        log_path=None,
        window_seconds=DEFAULT_WINDOW_SECONDS,
        max_retries=DEFAULT_MAX_RETRIES,
        base_backoff=DEFAULT_BASE_BACKOFF,
        now=time.time,
    ):
        self.log_path = pathlib.Path(log_path) if log_path is not None else None
        self.window_seconds = float(window_seconds)
        self.max_retries = int(max_retries)
        self.base_backoff = float(base_backoff)
        self.now = now
        self.lock = threading.RLock()
        self._attempts = collections.defaultdict(list)  # identity -> [timestamps]
        self._quarantined = {}  # identity -> {'reason': str, 'at': float, 'attempts': int}
        self._tier1_tried = set()  # identities that already tried tier-1 soft recovery for current fault
        self._events = collections.deque(maxlen=MAX_EVENTS)
        self._stats = {
            'tier1_recoveries': 0,
            'tier2_recoveries': 0,
            'recovery_failures': 0,
            'quarantines': 0,
        }

    def _prune_locked(self, identity, ts):
        cutoff = ts - self.window_seconds
        recent = [t for t in self._attempts.get(identity, ()) if t > cutoff]
        if recent:
            self._attempts[identity] = recent
        else:
            self._attempts.pop(identity, None)
        return recent

    def _append_event_locked(self, event):
        self._events.append(event)
        if self.log_path is None:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.log_path.exists() and self.log_path.stat().st_size >= MAX_LOG_BYTES:
                rotated = self.log_path.with_suffix('.jsonl.1')
                self.log_path.replace(rotated)
            with self.log_path.open('a', encoding='utf-8') as fh:
                fh.write(json.dumps(event, ensure_ascii=False) + '\n')
        except OSError:
            pass

    def record_event(self, identity, anomaly, action, outcome, *, tier=None, detail=''):
        event = {
            'at': round(self.now(), 3),
            'db_id': identity,
            'anomaly': str(anomaly),
            'action': str(action),
            'outcome': str(outcome),
            'tier': tier,
            'detail': str(detail)[:300] if detail else '',
        }
        with self.lock:
            self._append_event_locked(event)
        return event

    def is_quarantined(self, identity):
        with self.lock:
            return identity in self._quarantined

    def can_recover(self, identity, *, check_backoff=True):
        """Check whether an instance is allowed to attempt recovery now (always enforces quarantine and retry cap)."""
        ts = self.now()
        with self.lock:
            if identity in self._quarantined:
                return False, 'quarantined'
            recent = self._prune_locked(identity, ts)
            count = len(recent)
            if count >= self.max_retries:
                self._quarantined[identity] = {
                    'reason': f'Exceeded {self.max_retries} recovery attempts within {int(self.window_seconds)}s',
                    'at': round(ts, 3),
                    'attempts': count,
                }
                self._stats['quarantines'] += 1
                self._append_event_locked({
                    'at': round(ts, 3),
                    'db_id': identity,
                    'anomaly': 'retry_cap_exceeded',
                    'action': 'quarantine',
                    'outcome': 'quarantined',
                    'tier': None,
                    'detail': self._quarantined[identity]['reason'],
                })
                return False, 'quarantined'
            if check_backoff and count > 0:
                required_wait = self.base_backoff * (2 ** (count - 1))
                elapsed = ts - recent[-1]
                if elapsed < required_wait:
                    return False, f'backoff:{round(required_wait - elapsed, 1)}s'
            return True, 'allowed'

    def decide_tier(self, identity, anomaly):
        """Choose Tier 1 (soft service restart) vs Tier 2 (container restart) for an anomaly."""
        with self.lock:
            if anomaly in ('adbd_unresponsive', 'framework_hung') and identity not in self._tier1_tried:
                return 1
            return 2

    def handle_anomaly(
        self,
        identity,
        anomaly,
        *,
        is_protected=False,
        is_frozen=False,
        is_busy=False,
        bypass_backoff=False,
        on_tier1=None,
        on_tier2=None,
    ):
        """Evaluate guards, retry caps, and execute tiered recovery for a detected anomaly."""
        if is_frozen:
            return {'handled': False, 'skipped': 'frozen'}
        if is_busy:
            return {'handled': False, 'skipped': 'busy'}
        if is_protected:
            return {'handled': False, 'skipped': 'protected'}

        allowed, reason = self.can_recover(identity, check_backoff=not bypass_backoff)
        if not allowed:
            return {'handled': False, 'skipped': reason}

        tier = self.decide_tier(identity, anomaly)
        ts = self.now()
        with self.lock:
            self._attempts[identity].append(ts)
            if tier == 1:
                self._tier1_tried.add(identity)

        if tier == 1 and callable(on_tier1):
            try:
                ok = bool(on_tier1(identity, anomaly))
            except Exception as exc:
                ok = False
                self.record_event(identity, anomaly, 'tier1_service_recover', 'error', tier=1, detail=str(exc))
            else:
                if ok:
                    with self.lock:
                        self._tier1_tried.discard(identity)
                        self._stats['tier1_recoveries'] += 1
                    self.record_event(identity, anomaly, 'tier1_service_recover', 'recovered', tier=1)
                    return {'handled': True, 'tier': 1, 'outcome': 'recovered'}
                self.record_event(identity, anomaly, 'tier1_service_recover', 'failed', tier=1)
            # Fall through immediately to Tier 2 if Tier 1 could not restore service.
            tier = 2

        if callable(on_tier2):
            try:
                ok = bool(on_tier2(identity, anomaly))
            except Exception as exc:
                with self.lock:
                    self._stats['recovery_failures'] += 1
                self.record_event(identity, anomaly, 'tier2_container_restart', 'error', tier=2, detail=str(exc))
                # Re-check whether this failure exhausted the retry cap.
                self._maybe_quarantine_after_attempt(identity, anomaly)
                return {'handled': True, 'tier': 2, 'outcome': 'error', 'error': str(exc)}
            if ok:
                with self.lock:
                    self._tier1_tried.discard(identity)
                    self._stats['tier2_recoveries'] += 1
                self.record_event(identity, anomaly, 'tier2_container_restart', 'recovered', tier=2)
                return {'handled': True, 'tier': 2, 'outcome': 'recovered'}
            with self.lock:
                self._stats['recovery_failures'] += 1
            self.record_event(identity, anomaly, 'tier2_container_restart', 'failed', tier=2)
            self._maybe_quarantine_after_attempt(identity, anomaly)
            return {'handled': True, 'tier': 2, 'outcome': 'failed'}

        return {'handled': False, 'skipped': 'no_handler'}

    def _maybe_quarantine_after_attempt(self, identity, anomaly):
        ts = self.now()
        with self.lock:
            recent = self._prune_locked(identity, ts)
            if len(recent) >= self.max_retries and identity not in self._quarantined:
                self._quarantined[identity] = {
                    'reason': f'Failed {len(recent)} recovery attempts for {anomaly} within {int(self.window_seconds)}s',
                    'at': round(ts, 3),
                    'attempts': len(recent),
                }
                self._stats['quarantines'] += 1
                self._append_event_locked({
                    'at': round(ts, 3),
                    'db_id': identity,
                    'anomaly': anomaly,
                    'action': 'quarantine',
                    'outcome': 'quarantined',
                    'tier': None,
                    'detail': self._quarantined[identity]['reason'],
                })

    def mark_healthy(self, identity):
        with self.lock:
            self._tier1_tried.discard(identity)

    def reset(self, identity=None):
        """Clear quarantine and retry history for one instance (or all instances if identity is None)."""
        with self.lock:
            if identity is None:
                cleared = list(self._quarantined.keys())
                self._quarantined.clear()
                self._attempts.clear()
                self._tier1_tried.clear()
                return {'reset': True, 'cleared': cleared}
            was_q = identity in self._quarantined
            self._quarantined.pop(identity, None)
            self._attempts.pop(identity, None)
            self._tier1_tried.discard(identity)
            return {'reset': True, 'db_id': identity, 'was_quarantined': was_q}

    def forget(self, identity):
        with self.lock:
            self._quarantined.pop(identity, None)
            self._attempts.pop(identity, None)
            self._tier1_tried.discard(identity)

    def status(self, limit=50):
        ts = self.now()
        with self.lock:
            active_attempts = {}
            for ident in list(self._attempts):
                recent = self._prune_locked(ident, ts)
                if recent:
                    active_attempts[ident] = len(recent)
            events = list(self._events)[-max(1, min(int(limit), MAX_EVENTS)):]
            return {
                'enabled': True,
                'policy': {
                    'window_seconds': self.window_seconds,
                    'max_retries': self.max_retries,
                    'base_backoff_seconds': self.base_backoff,
                },
                'stats': dict(self._stats),
                'quarantined': dict(self._quarantined),
                'recent_attempts': active_attempts,
                'events': events,
            }
