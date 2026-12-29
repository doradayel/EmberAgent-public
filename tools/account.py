"""Human-operated account disablement, external checks and audit API."""

import argparse
import json
import re
import ssl

import httpx2 as httpx

if __package__:
    from .publish_dataset import Stop, origin, password
else:
    from publish_dataset import Stop, origin, password


CHECKS = {
    "local_retested": "已核对科研服务的旧会话和新登录均被拒绝",
    "teamwork_disabled": "已停用 Teamwork 账号（仅移出团队不能选是）",
    "teamwork_retested": "已核对 Teamwork 的旧会话和新登录均被拒绝",
    "overleaf_reviewed": "已由项目所有者另行复核 Overleaf 授权",
    "copies_reviewed": "已记录下载副本及实验输出的清理或保留情况",
    "chat_reviewed": "已单独记录本机对话历史的清理或保留情况",
    "skills_reviewed": "已单独记录已安装 Skill 和回退副本的处理情况",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", required=True)
    parser.add_argument("--ca", help="受信任的内网 CA")
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("disable", "departure"):
        action = actions.add_parser(name)
        action.add_argument("member")
    actions.add_parser("audit").add_argument("--after", type=int, default=0)
    args = parser.parse_args()
    server = origin(args.server)
    with httpx.Client(
        base_url=server,
        trust_env=False,
        follow_redirects=False,
        verify=ssl.create_default_context(cafile=args.ca),
    ) as client:
        login = client.post(
            "/api/login",
            json={"username": input("操作账号 ").strip(), "password": password("个人密码 ")},
        )
        client.headers["Authorization"] = "Bearer " + login.raise_for_status().json()["token"]
        try:
            if args.action == "audit":
                events = (
                    client.get("/api/ops/audit", params={"after": args.after}).raise_for_status().json()
                )
                for event in events:
                    print(json.dumps(event, ensure_ascii=False))
                return
            if not re.fullmatch("[a-zA-Z0-9_-]{1,64}", args.member):
                raise Stop("请填写稳定的成员编号")
            path = f"/api/admin/members/{args.member}/{args.action}"
            if args.action == "disable":
                print(f"将立即停用 {args.member} 的科研账号并注销全部会话。")
                if input("重新输入成员编号以确认 ") != args.member:
                    raise Stop("已取消")
                client.post(path).raise_for_status()
                print("科研账号已停用。请完成其他系统的复核，再使用 departure 记录。")
            else:
                print("每项仅在已完成时输入 yes，其余标为未完成。")
                checks = {
                    key: input(question + "？ ").strip() == "yes" for key, question in CHECKS.items()
                }
                response = client.put(path, json=checks).raise_for_status().json()
                print("核验完成" if response["complete"] else "已记录，离组核验仍未完成")
        finally:
            client.post("/api/logout").raise_for_status()


if __name__ == "__main__":
    try:
        main()
    except Stop as error:
        raise SystemExit(str(error)) from None
    except httpx.HTTPError:
        raise SystemExit("连接失败或请求被拒绝，请核验状态后再重试。") from None
