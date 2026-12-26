"""Local Muse shot cards and crash-safe handoff. Never contacts a provider."""

import argparse
import hashlib
import json
import math
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from media_checks import image_info, video_info


MODES = {"text", "first", "pair", "reference", "extend", "extend_ref"}
NEXT = {
    "unknown": "禁止再发；核原会话、作品库和发送记录，确认受理再 sent",
    "sent": "按回执查原任务，只取正片再 collect，不重发",
    "collected": "完整审片，确认实际落点和可用区间后 accept",
    "accepted": "复用原片和选段，不重发",
    "closed": "保留历史；确需新一版才重新预检并获得授权",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def label(value, name):
    require(isinstance(value, str) and value.strip(), f"{name} 需要非空文本")
    return value.strip()


def locator(value):
    value = label(value, "会话或回执")
    require(re.fullmatch(r"[\w.-]{1,128}", value), "用不含链接、签名或凭据的简短本地定位符")
    return value


def encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False)


def fingerprint(data):
    return hashlib.sha256(encode(data).encode()).hexdigest()


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def local(root, name):
    name = label(name, "文件名")
    rel = Path(name)
    require(not rel.anchor and ":" not in name and ".." not in rel.parts,
            f"只允许任务目录内的相对路径：{name}")
    path = root / rel
    require(path.resolve().is_relative_to(root) and path.is_file(), f"文件缺失或越界：{name}")
    return path


def fields(obj, allowed):
    require(isinstance(obj, dict), "应为 JSON 对象")
    extra = set(obj) - set(allowed.split())
    require(not extra, f"未识别的字段：{sorted(extra)}")


def unique_keys(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "JSON 含重复字段")
    return obj


def read_plan(root):
    plan = json.loads(local(root, "plan.json").read_text("utf-8-sig"), object_pairs_hook=unique_keys)
    fields(plan, "ratio keep entry modes max_images shots")
    plan["ratio"] = label(plan.get("ratio"), "ratio")
    require(re.fullmatch(r"[1-9]\d{0,3}:[1-9]\d{0,3}", plan["ratio"]), "画幅如 16:9")
    for key in ("keep", "entry"):
        if key in plan:
            plan[key] = label(plan[key], key)
    modes = plan.get("modes", {})
    require(isinstance(modes, dict) and set(modes) <= MODES, "modes 包含未知模式")
    for mode, options in modes.items():
        require(isinstance(options, list) and options and all(type(n) is int and n > 0 for n in options),
                f"{mode} 填该入口已确认可用的正整数秒数列表")
    limit = plan.get("max_images", 1)
    require(type(limit) is int and limit > 0, "max_images 需要正整数")
    shots = plan.get("shots")
    require(isinstance(shots, list) and shots, "需要 shots 列表")
    seen = set()
    for shot in shots:
        fields(shot, "id mode first last refs seconds after action end sound")
        sid = label(shot.get("id"), "id")
        require(re.fullmatch(r"P[0-9]+", sid) and sid == shot["id"] and sid not in seen,
                f"镜号应如 P01 且不可重复：{sid}")
        mode = shot.setdefault("mode", "first")
        require(isinstance(mode, str) and mode in MODES, f"{sid} 未知模式")
        seconds = shot.setdefault("seconds", 10)
        require(type(seconds) is int and seconds > 0, f"{sid} 秒数需要正整数")
        shot["action"] = label(shot.get("action"), f"{sid}.action")
        for key in ("first", "last", "end", "sound", "after"):
            if key in shot:
                shot[key] = label(shot[key], f"{sid}.{key}")
        if "after" in shot or mode.startswith("extend"):
            require(shot.get("after") in seen, f"{sid} 的 after 必须指向前面的镜头")
        require("first" not in shot or mode in ("first", "pair"), f"{sid} 该模式不能混用首帧")
        require(("last" in shot) == (mode == "pair"), f"{sid} 首尾帧必须选 pair 并给 last")
        require(("refs" in shot) == (mode in ("reference", "extend_ref")),
                f"{sid} 只有 reference / extend_ref 需要 refs")
        if "refs" in shot:
            require(isinstance(shot["refs"], list) and shot["refs"], f"{sid} 需要有序参考图")
            for ref in shot["refs"]:
                fields(ref, "file role")
                for key in ("file", "role"):
                    ref[key] = label(ref.get(key), f"{sid}.refs.{key}")
        seen.add(sid)
    return plan


def spec(plan, shot):
    # Retain enough to restore a lost shot list, not just the hash of the plan.
    return dict(ratio=plan["ratio"], keep=plan.get("keep"), shot=shot)


def original(root, take):
    media = take["media"]
    path = local(root, media["file"])
    require(digest(path) == media["sha256"], f"{take['token']} 原片字节已变，先找回原件，不重发")
    return path


def first_file(root, shot):
    if "first" in shot:
        return shot["first"]
    matches = [p.name for p in root.iterdir() if p.stem == shot["id"]
               and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
    require(len(matches) == 1, f"{shot['id']} 需唯一同号首帧；也可用 first 指明已有图片")
    return matches[0]


def prepare(root, plan, shot, active):
    """Build the same ordered attachment list and prompt at preview and reservation."""
    mode, seconds, ratio = shot["mode"], shot["seconds"], plan["ratio"]
    lines = [f"{ratio}，{seconds} 秒。"]
    files = []
    if mode.startswith("extend"):
        lines.append("从上一段视频的结尾继续，只生成接下来的动作。")
    if "after" in shot:
        parent_id = shot["after"]
        prev = active.get(parent_id)
        require(prev and prev["state"] == "accepted", f"先验收 {parent_id}，不能把计划当成实片")
        parent = next(s for s in plan["shots"] if s["id"] == parent_id)
        require(prev["spec"] == spec(plan, parent), f"{parent_id} 分镜已改，先核已验收版本")
        original(root, prev)
        lines.append("已发生：" + prev["observed"])
        if mode.startswith("extend"):
            media = prev["media"]
            require(prev["trim"][1] == media["duration"], "选段未到原片末尾，不能续写坏尾；改用已审落点作首帧")
            files.append({"file": media["file"], "role": "续写原片", "sha256": media["sha256"]})
    if "keep" in plan:
        lines.append("保持：" + plan["keep"])

    images = []
    if mode in ("first", "pair"):
        images.append((first_file(root, shot), "首帧"))
        lines.append("从图1的画面直接开始。")
        if mode == "pair":
            images.append((shot["last"], "尾帧"))
            lines.append("动作自然到达图2的结尾画面。")
    for i, ref in enumerate(shot.get("refs", []), 1):
        images.append((ref["file"], ref["role"]))
        lines.append(f"图{i}参考：{ref['role']}")
    for name, role in images:
        path = local(root, name)
        info = image_info(path, ratio if mode in ("first", "pair") else None)
        files.append(dict(info, file=name, role=role, sha256=digest(path)))
    for key, prefix in (("action", ""), ("end", "落点："), ("sound", "声音：")):
        if key in shot:
            lines.append(prefix + shot[key])
    request = dict(mode=mode, seconds=seconds, ratio=ratio, files=files,
                   prompt="\n".join(lines), entry=plan.get("entry"))
    reasons = []
    options = plan.get("modes", {}).get(mode)
    if not request["entry"] or not options:
        reasons.append(f"先在当前入口确认 {mode} 和时长，不自动换模式")
    elif seconds not in options:
        reasons.append(f"{mode} 已确认秒数 {options}，请按动作拆镜或调整；不自动截断")
    if mode in ("reference", "extend_ref") and len(images) > plan.get("max_images", 1):
        reasons.append("参考图超出已确认张数，精简或核实 max_images")
    return request, reasons


def identity(request):
    # Changing a local filename, shot number or thread is not a new generation.
    return fingerprint([request["mode"], request["prompt"],
                        [f["sha256"] for f in request["files"]]])


def summary(take):
    row = {k: v for k, v in take.items() if k not in ("spec", "request", "identity", "replaced")}
    row["next"] = NEXT[take["state"]]
    if take["state"] == "collected" and "sound" in take["spec"]["shot"] and not take["media"]["audio"]:
        row["next"] = "分镜有声音说明但未检出音轨，先核对版本或后期补声安排；" + row["next"]
    return row


def preview(root, plan, shot, takes, tracked):
    sid = shot["id"]
    active = {t["id"]: t for t in takes.values() if t["state"] != "closed"}
    if sid in active:
        take = active[sid]
        row = summary(take)
        if take["spec"] != spec(plan, shot):
            row["warning"] = "计划与已登记版本不同，按原记录核对，不自动重发"
        if "media" in take:
            try:
                original(root, take)
            except (ValueError, OSError) as exc:
                row["warning"] = f"{exc}；只找回同一原片"
        return row
    try:
        request, reasons = prepare(root, plan, shot, active)
    except (ValueError, OSError) as exc:
        return dict(id=sid, state="blocked", next=str(exc))
    request_id = identity(request)
    ids = {s["id"] for s in plan["shots"]}
    for t in active.values():
        if t["state"] == "unknown":
            reasons.append(f"{t['token']} 发送未决，先查原会话")
        elif t.get("identity") == request_id:
            reasons.append(f"同内容已登记为 {t['token']}，复用或核对")
        elif t["request"].get("imported") and t["spec"]["shot"] == dict(shot, id=t["id"]):
            reasons.append(f"分镜与补登的 {t['token']} 相同，先核对原记录")
        if t["id"] not in ids:
            reasons.append(f"已登记的 {t['token']} 不在分镜内，先恢复镜号")
    if not tracked:
        reasons.append("无台账，只预览")
    if reasons:
        return dict(id=sid, state="blocked", next="；".join(reasons), request=request)
    prior = [t["token"] for t in takes.values() if t["id"] == sid]
    key = fingerprint([sid, request, prior])[:24]
    row = dict(id=sid, state="ready", key=key, request=request,
               next="仅预检通过；核附件与授权后 reserve，成功才可单次发送")
    if prior:
        row.update(retry_of=prior[-1], next="曾关闭；查 log 核原因，确需重做且获新授权才可占位")
    return row


def status(root, plan, takes, tracked):
    rows = [preview(root, plan, s, takes, tracked) for s in plan["shots"]]
    ids = {s["id"] for s in rows}
    missing = [t["token"] for t in takes.values() if t["id"] not in ids and t["state"] != "closed"]
    result = dict(tracked=tracked, shots=rows)
    if not tracked:
        result["next"] = "只预览。确认从未建账才 init，再用 adopt 补登旧任务，可缺原图；疑似遗失台账先找回"
    if missing:
        result["warning"] = f"原镜号缺失：{missing}；用 log 查原记录，不要换号重投"
    elif all(s["state"] == "accepted" and "warning" not in s for s in rows):
        result["edit"] = [{"id": s["id"], "file": s["media"]["file"], "trim": s["trim"]} for s in rows]
    return result


def register(root, args, takes):
    plan = read_plan(root)
    shot = next((s for s in plan["shots"] if s["id"] == args.id), None)
    require(shot, "分镜中没有这个镜号")
    prior = [t for t in takes.values() if t["id"] == args.id]
    require(all(t["state"] == "closed" for t in prior), "该镜已登记；按 status 核对，禁止再发")
    take = dict(id=args.id, token=f"{args.id}.{len(prior)+1}", spec=spec(plan, shot),
                thread=locator(args.thread), state="unknown",
                created=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if args.cmd == "reserve":
        row = preview(root, plan, shot, takes, True)
        require(row["state"] == "ready", row["next"])
        require(row["key"] == args.key, "预检已失效，重新核对分镜和实际附件，不能发送")
        require(row.get("retry_of") == args.retry_of, "重做须核对旧轮次与授权，指定 --retry-of")
        take.update(request=row["request"], identity=identity(row["request"]))
    else:
        # A pre-ledger submission may have no source images left. Never mint a send ticket here.
        take["request"] = dict(ratio=plan["ratio"], mode=shot["mode"], seconds=shot["seconds"],
                               action=shot["action"], imported=True)
        if args.receipt:
            take.update(state="sent", receipt=locator(args.receipt))
    return take


def collect(root, args, take, takes):
    replacing = args.replace_reason is not None
    require(take["state"] == ("collected" if replacing else "sent"),
            "只回收已受理的任务；未验收且误收文件时用 --replace-reason 说明原因并另存新文件")
    require(locator(args.receipt) == take["receipt"], "回执与该镜不匹配")
    request = take["request"]
    prefix = args.prefix
    require(math.isfinite(prefix) and prefix >= 0 and (not prefix or request["mode"].startswith("extend")),
            "仅合并返回的续片可标注非负前缀秒数")
    path = local(root, args.file)
    checksum = digest(path)
    for other in takes.values():
        if "media" in other:
            media = other["media"]
            require(media["sha256"] != checksum and (root / media["file"]).resolve() != path.resolve(),
                    f"原片内容或路径已归属 {other['token']}；核对下载和回执")
    info = video_info(path, request["ratio"], request["seconds"] + prefix)
    require(abs(info["duration"] - prefix - request["seconds"]) <= max(0.2, request["seconds"] * 0.02),
            "扣除重复前缀后新增时长不符，核对接缝")
    require(digest(path) == checksum, "文件仍在变化，等下载完成再核对")
    if replacing:
        take.setdefault("replaced", []).append(dict(media=take["media"],
                                                    reason=label(args.replace_reason, "更正原因")))
    take.update(state="collected", media=dict(info, file=args.file, sha256=checksum, prefix=prefix))


def transition(root, args, takes):
    if args.cmd in ("reserve", "adopt"):
        take = register(root, args, takes)
    else:
        take = takes.get(args.token)
        require(take, "未找到这次尝试；用 log 核对镜号和轮次")
        if args.cmd == "sent":
            require(take["state"] == "unknown", "仅为待核实记录补受理回执")
            take.update(state="sent", receipt=locator(args.receipt))
        elif args.cmd == "collect":
            collect(root, args, take, takes)
        elif args.cmd == "accept":
            require(take["state"] == "collected", "先 collect，再完整审片")
            original(root, take)
            media = take["media"]
            start, end = args.trim or [media["prefix"], media["duration"]]
            require(media["prefix"] <= start < end <= media["duration"], "选段越界或重复包含续片前缀")
            take.update(state="accepted", observed=label(args.observed, "实际落点"), trim=[start, end])
        elif args.cmd == "close":
            allowed = {"not-sent": "unknown", "failed": "sent", "rejected": "collected"}
            require(allowed[args.verified] == take["state"], "证据类型与当前状态不符；不能清除已验收记录")
            take.update(state="closed", reason=args.verified, evidence=label(args.evidence, "核实依据"))
    if "receipt" in take:
        require(not any(t["token"] != take["token"] and t.get("receipt") == take["receipt"]
                        for t in takes.values()), "回执已绑定其他尝试，不能串镜")
    return take


def run(args):
    require(not str(args.folder).startswith(("//", "\\\\")), "请使用本地任务目录")
    root = args.folder.resolve(strict=True)
    require(root.is_dir(), "需要任务目录")
    db = root / ".muse.sqlite3"
    require(not db.is_symlink(), "台账不能是链接")
    if args.cmd == "init":
        read_plan(root)
        db.touch(exist_ok=False)  # Exclusive creation; never truncate an old ledger.
    elif not db.exists():
        require(args.cmd == "status", "未找到台账；先查原目录，勿在续跑时重建")
        return status(root, read_plan(root), {}, False)
    readonly = args.cmd in ("status", "log")
    uri = db.as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    with closing(sqlite3.connect(uri, uri=True, timeout=15)) as conn, conn:
        # Serialize check + write. Print the single-use handoff only AFTER commit.
        conn.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
        if args.cmd == "init":
            conn.execute("CREATE TABLE takes(token TEXT PRIMARY KEY, body TEXT NOT NULL)")
            return {"tracked": True, "next": "先补登旧任务，再 status 预检"}
        takes = {k: json.loads(body) for k, body in conn.execute("SELECT token, body FROM takes ORDER BY rowid")}
        if args.cmd == "log":
            return list(takes.values())
        if args.cmd == "status":
            return status(root, read_plan(root), takes, True)
        take = transition(root, args, takes)
        operation = "INSERT INTO takes(body,token) VALUES (?,?)" if take["token"] not in takes else (
            "UPDATE takes SET body=? WHERE token=?")
        conn.execute(operation, (encode(take), take["token"]))
        result = summary(take)
        if args.cmd == "reserve":
            result["request"] = take["request"]
            result["next"] = "仅本次成功占位的操作者可按已核授权发送一次；中断立即停，先查询"
        return result


def parse(argv=None):
    parser = argparse.ArgumentParser(description="离线分镜预检与回收台账；不会连接 Muse 或发送请求")
    parser.add_argument("folder", type=Path, help="含 plan.json 的本地任务目录")
    sub = parser.add_subparsers(dest="cmd")
    parser.set_defaults(cmd="status")
    sub.add_parser("status", help="只读预检和接续清单")
    sub.add_parser("init", help="仅新建空台账，不覆盖")
    sub.add_parser("log", help="查全部轮次和原请求，不依赖当前分镜")
    for name, hint in (("reserve", "发送前单次占位"), ("adopt", "补登已有或可疑旧任务，不能发送")):
        p = sub.add_parser(name, help=hint)
        p.add_argument("id")
        p.add_argument("--thread", required=True)
        if name == "reserve":
            p.add_argument("--key", required=True)
            p.add_argument("--retry-of", help="确认已复核并获准重做的上一轮 token")
        else:
            p.add_argument("--receipt")
    p = sub.add_parser("sent", help="核实受理后登记唯一回执")
    p.add_argument("token")
    p.add_argument("--receipt", required=True)
    p = sub.add_parser("collect", help="核对来源后验证已下载正片，不改写文件")
    p.add_argument("token")
    p.add_argument("file")
    p.add_argument("--receipt", required=True)
    p.add_argument("--original", action="store_true", required=True, help="已核对是本次正片，非预览")
    p.add_argument("--prefix", type=float, default=0, help="合并续片中已出现过的秒数")
    p.add_argument("--replace-reason", help="审片发现误收时，同一回执换回正确文件的依据")
    p = sub.add_parser("accept", help="审片通过，记录实际落点")
    p.add_argument("token")
    p.add_argument("--observed", required=True)
    p.add_argument("--trim", nargs=2, type=float, metavar=("IN", "OUT"))
    p = sub.add_parser("close", help="有证据才关闭未发送/明确失败/审片未通过的轮次；不会重试")
    p.add_argument("token")
    p.add_argument("--verified", choices=["not-sent", "failed", "rejected"], required=True)
    p.add_argument("--evidence", required=True)
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(json.dumps(run(parse()), ensure_ascii=False, indent=2))
    except (OSError, ValueError, sqlite3.Error) as error:
        print(json.dumps({"error": str(error), "next": "停止，不要发送或重试；核对台账和原会话"}, ensure_ascii=False))
        sys.exit(1)
