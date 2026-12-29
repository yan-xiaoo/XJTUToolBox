"""Run a local stdio server with an explicit, fixed set of permissions."""

import argparse
from uuid import UUID

import platformdirs

from . import APP_NAME, SCOPES, create_server


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m xjtu_mcp", description="仙交百宝箱本地只读 MCP 服务（stdio）", allow_abbrev=False,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--allow", action="extend", nargs="+", choices=SCOPES, help="只开放列出的查询工具")
    mode.add_argument("--list-accounts", action="store_true", help="列出本机缓存目录的账户 UUID 并退出")
    parser.add_argument("--account", type=UUID, help="固定查询的账户 UUID，查询个人数据时必填")
    args = parser.parse_args(argv)
    if args.list_accounts:
        root = platformdirs.user_data_path(APP_NAME) / "data"
        for path in sorted(root.glob("*")):
            try:
                account = UUID(path.name)
            except ValueError:
                continue
            if path.name == str(account) and path.is_dir() and not path.is_symlink():
                print(account)
        return
    try:
        server = create_server(set(args.allow), args.account)
    except ValueError as error:
        parser.error(str(error))
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
