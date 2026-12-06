"""Opt-in unattended Gmail synchronization. Never log raw mail or credentials."""
import argparse
import json
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv
from app.gmail import RULES, parse_raw
from app.gmail_auth import connect, save_token
from app.gmail_import import prepare
from app.ledger import instant
from app.supabase_store import Store, RPCError

STATUS_PATH = Path('.local/gmail/sync_status.json')
MAX_PAGES = 100


class SyncError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def target_from_env(apply=False):
    try:
        owner = str(UUID(os.environ['GMAIL_IMPORT_USER_ID']))
        allowed = {str(UUID(v.strip())) for v in os.environ['WEB_ALLOWED_USER_IDS'].split(',') if v.strip()}
        if owner not in allowed:
            raise ValueError('owner not authorized')
        if apply and os.getenv('GMAIL_SYNC_ENABLED') != '1':
            raise ValueError('automatic writes disabled')
        return Store(os.environ['SUPABASE_URL'], os.environ['SUPABASE_SECRET_KEY'], owner)
    except (KeyError, ValueError, TypeError):
        raise SyncError('configuration') from None


@contextmanager
def exclusive(path):
    """OS-managed lock; released even when the process terminates unexpectedly."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as lock:
        lock.seek(0, 2)
        if lock.tell() == 0:
            lock.write(b'0'); lock.flush()
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise SyncError('already_running') from None
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SyncError('already_running') from None
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def collect(service, context, limit=100):
    """List all candidate IDs since activation, skip persisted IDs, oldest first.

    Search uses Gmail receipt time only for discovery. The resolver remains the
    authority on actual operation date, historical/future events, and duplicates.
    """
    if not 1 <= limit <= 100:
        raise ValueError('limit out of range')
    snap = context['snapshot']
    if not snap['profile']:
        raise SyncError('profile_not_initialized')
    after = int((instant(snap['profile']['activated_at']) - timedelta(days=1)).timestamp())
    query = '{' + ' '.join('from:' + address for addresses, _ in RULES.values() for address in addresses) + '} after:' + str(after)
    known = {e['message_id'] for e in snap['events']}
    seen, unseen, pages = set(), [], set()
    api = service.users().messages()
    page = None
    for _ in range(MAX_PAGES):
        args = dict(userId='me', maxResults=500, includeSpamTrash=False, q=query)
        if page:
            args['pageToken'] = page
        response = api.list(**args).execute(num_retries=2)
        for item in response.get('messages', []):
            mid = item['id']
            if mid not in seen:
                seen.add(mid)
                if mid not in known:
                    unseen.append(mid)
        page = response.get('nextPageToken')
        if not page:
            break
        if page in pages:
            raise SyncError('pagination_failed')
        pages.add(page)
    else:
        raise SyncError('mailbox_scan_limit')
    # Gmail lists newest first; avoid letting newer messages starve the backlog.
    messages = []
    ignored = 0
    for mid in reversed(unseen):
        raw = api.get(userId='me', id=mid, format='raw').execute(num_retries=2)
        msg = parse_raw(raw, include_body=True)
        if msg.get('bank') is None:
            ignored += 1
            continue
        messages.append(msg)
        if len(messages) >= limit:
            break
    return messages, dict(listed=len(seen), unseen=len(unseen), fetched=len(messages), ignored=ignored,
                          remaining=max(0, len(unseen)-len(messages)-ignored))


def synchronize(store, service_factory=connect, apply=False, limit=100, now=None, details=False):
    """One preview and optionally one atomic commit of the same fresh context."""
    if apply and details:
        raise ValueError('details only for dry run')
    try:
        context = store.rpc('finance_gmail_context')
    except Exception:
        raise SyncError('supabase_unavailable') from None
    if not context['snapshot']['profile']:
        raise SyncError('profile_not_initialized')
    try:
        service = service_factory(interactive=False)
    except Exception:
        raise SyncError('gmail_authorization') from None
    try:
        messages, stats = collect(service, context, limit)
    except SyncError:
        raise
    except Exception:
        raise SyncError('gmail_read_failed') from None
    try:
        result = prepare(context, messages, store.owner, now=now)
    except Exception:
        raise SyncError('import_planning_failed') from None
    if apply and result['changes']:
        try:
            store.rpc('finance_apply_gmail', p_expected=context, p_events=result['changes'])
        except RPCError as exc:
            raise SyncError('stale_context' if exc.code == '40001' else 'commit_not_confirmed') from None
        except Exception:
            # A lost HTTP response might mean the commit succeeded. Never retry
            # blindly; the next run reloads persisted evidence before planning.
            raise SyncError('commit_not_confirmed') from None
    summary = dict(mode='applied' if apply else 'dry_run', **stats,
                   writes=result['writes'], new_journals=result['new_journals'],
                   pending_reviews=sum(e['status']=='review' for e in result['results']))
    if details:
        summary.update(changes=result['changes'], before=result['before'], after=result['after'])
    return summary


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def saved_status(owner, project, path=None):
    try:
        data = json.loads((path or STATUS_PATH).read_text(encoding='utf-8'))
        if isinstance(data, dict) and data.get('owner') == owner and data.get('project') == project:
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {}


def write_status(data, path=None):
    save_token(path or STATUS_PATH, json.dumps(data, ensure_ascii=True))


def execute(store, apply=False, limit=100, service_factory=connect, path=None, details=False):
    if apply and details:
        raise ValueError('details only for dry run')
    path = path or STATUS_PATH
    with exclusive(path.with_suffix('.lock')):
        if not apply:
            return synchronize(store, service_factory, False, limit, details=details)
        # Keep last successful applied run across errors. Dry runs do not replace it.
        previous = saved_status(store.owner, store.url, path)
        data = dict(owner=store.owner, project=store.url, state='running',
                    last_attempt=timestamp(), last_success=previous.get('last_success'),
                    counts=previous.get('counts'))
        write_status(data, path)
        try:
            result = synchronize(store, service_factory, True, limit)
        except SyncError as exc:
            write_status(dict(data, state='error', error=exc.code, finished_at=timestamp()), path)
            raise
        except Exception:
            write_status(dict(data, state='error', error='local_runtime_failure', finished_at=timestamp()), path)
            raise SyncError('local_runtime_failure') from None
        write_status(dict(data, state='success', last_success=timestamp(), finished_at=timestamp(),
                          counts={k: result[k] for k in ('fetched','writes','new_journals','pending_reviews','remaining')}), path)
        return result


def public_status(owner, project, path=None, now=None):
    """Only expose counters/timestamps for the authenticated configured target."""
    try:
        configured = str(UUID(os.environ['GMAIL_IMPORT_USER_ID']))
    except (KeyError, ValueError, TypeError):
        configured = None
    if owner != configured or os.getenv('GMAIL_SYNC_ENABLED') != '1':
        return {'enabled': False, 'state': 'disabled'}
    from app.gmail_push import health
    data = saved_status(owner, project, path)
    if not data:
        return {'enabled': True, 'state': 'waiting', 'push': health()}
    state = data.get('state')
    if state not in ('success','running','error'):
        return {'enabled': True, 'state': 'waiting', 'push': health()}
    try:
        age = ( (now or datetime.now(timezone.utc)) - instant(data['last_attempt']) ).total_seconds()
        if (state == 'running' and age > 900) or (state == 'success' and age > (15000 if os.getenv('GMAIL_PUSH_ENABLED') == '1' or os.getenv('GMAIL_FALLBACK_HOURS') == '4' else 900)):
            state = 'stale'
    except (KeyError, ValueError, TypeError):
        state = 'stale'
    return dict(push=health(), enabled=True, state=state, last_attempt=data.get('last_attempt'),
                last_success=data.get('last_success'), counts=data.get('counts'), error=data.get('error'))


def main():
    load_dotenv(override=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Commit; requires GMAIL_SYNC_ENABLED=1')
    parser.add_argument('--limit', type=int, choices=range(1,101), default=100, metavar='1-100')
    parser.add_argument('--details', action='store_true', help='Show private structured preview; dry run only')
    args = parser.parse_args()
    if args.apply and args.details:
        parser.error('--details is only available in dry runs')
    try:
        result = execute(target_from_env(args.apply), args.apply, args.limit, details=args.details)
        print(json.dumps(result, ensure_ascii=True, default=str, indent=2 if args.details else None), flush=True)
    except SyncError as exc:
        print(json.dumps(dict(state='error', error=exc.code)), flush=True)
        return 1
    except Exception:
        # Do not put exception bodies, HTTP responses, secrets or raw mail in journald.
        print(json.dumps(dict(state='error', error='local_runtime_failure')), flush=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
