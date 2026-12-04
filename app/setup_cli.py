"""Local setup preview and explicitly confirmed atomic initialization."""
import argparse,json
from pathlib import Path
from uuid import UUID
from app.financial_setup import prepare
from app.supabase_store import Store


def main():
    p=argparse.ArgumentParser(); p.add_argument('--input',required=True); p.add_argument('--apply',action='store_true'); p.add_argument('--confirm-owner'); a=p.parse_args()
    try:
        path=Path(a.input).resolve()
        cfg,summary=prepare(json.loads(path.read_text(encoding='utf-8-sig')))
        if a.apply:
            if not path.is_relative_to(Path('.local').resolve()): raise ValueError('apply requires a private file inside .local')
            s=Store.from_env()
            if not a.confirm_owner or str(UUID(a.confirm_owner))!=s.owner: raise ValueError('explicit owner UUID must match SUPABASE_USER_ID')
            if s.snapshot()['profile']: raise ValueError('refusing to overwrite existing profile')
            s.rpc('finance_initialize_setup',p_at=cfg['activated_at'],p_accounts=cfg['accounts'],p_settings=cfg['settings'])
        print(json.dumps({'mode':'applied' if a.apply else 'preview','activated_at':cfg['activated_at'],'summary':summary},default=str,indent=2))
    except (ValueError,TypeError,KeyError,OSError,RuntimeError) as e:
        p.exit(1,f'Setup failed: {e}\n')
if __name__=='__main__': main()
