#!/usr/bin/python3
"""Trio. Both transports use local process pipes. No network server."""
import argparse
import os
from pathlib import Path
import sys

os.umask(0o077)
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parent))
from store import DEFAULT_DIR, Store, DeskError

def main():
    p=argparse.ArgumentParser(prog='tongzhuo')
    p.add_argument('--home',type=Path,default=DEFAULT_DIR,help='Private discussion store')
    cmd=p.add_subparsers(dest='command',required=True)
    desktop_parser=cmd.add_parser('desktop')
    desktop_parser.add_argument('--offline-stats',action='store_true',help=argparse.SUPPRESS)
    mcp=cmd.add_parser('mcp')
    mcp.add_argument('role',choices=['codex','gemini'])
    mcp.add_argument('--registered',action='store_true',help='Disable this host after the user removes the integration')
    mcp.add_argument('--no-open',action='store_true',help='No window launches (tests)')
    args=p.parse_args()
    root=args.home.absolute()
    from releases import PREVIEW
    if PREVIEW and root==DEFAULT_DIR:
        root=root.with_name('Tongzhuo-Preview')
    if args.command=='mcp':
        from bridge import run
        from functools import lru_cache
        @lru_cache(maxsize=1)
        def storage():
            return Store(root,registered=args.registered)
        def show(rid):
            if args.no_open:
                raise DeskError('测试客户端不启动窗口。')
            import desktop
            desktop.show(storage(),rid)
        def listed():
            # Empty timestamp marker only. No client, session, prompt or room identifiers.
            marker=root/('listed-'+args.role)
            if not root.is_symlink() and (root/'installed.json').is_file() and not marker.is_symlink():
                marker.touch(mode=0o600)
        run(args.role,storage,show,listed if args.registered else None)
    else:
        import desktop
        desktop.run(Store(root),offline=args.offline_stats)

if __name__=='__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (DeskError,OSError) as exc:
        print('Trio 启动失败：'+str(exc),file=sys.stderr)
        sys.exit(2)
