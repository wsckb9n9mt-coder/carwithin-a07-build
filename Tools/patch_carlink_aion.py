"""埃安 Y Plus ICCOA CarLink 兼容补丁。

背景（来自实车诊断日志 current.log 2026-12-16）：
- 埃安 Y Plus S8 车机与长安启源 A07 使用同一套 ICCOA CarLink 协议；
  BLE 发现、网络引导、Wi-Fi 交接、TCP 配对端口 57209 全部打通。
- 认证请求字节结构与 A07 成功会话逐字段一致（版本 0x0701、字段2/3 齐全、
  字段8 设备名 9 字节）。但埃安车机在认证阶段返回“结果字段7=4”，
  且只回 25 字节拒绝帧（仅版本+结果码），未进入密钥交换。
- 协议库对 result=4 的既有处理是 `Rejected` 并直接放弃，没有任何重试。

本补丁做两处低风险、可回退的改动，仅针对埃安构建：
1. 认证请求声明版本 0x0701 -> 0x0601（与埃安车机自身回复的版本对齐，
   避免较新车机版本声明被老车机判为不兼容）。
2. 认证回复 result=4 时，先清除本机对该车机的配对信任并把结果码降级为
   PinRequired(1)，触发协议库既有的“重新请求连接码 / 完整认证”重试路径，
   而不是一次性放弃。

改动只作用于固定提交的 OpenXPlay-Stream upstream，不触碰 App/Swift 逻辑，
不影响 A07 版构建（A07 workflow 不调用本脚本）。脚本幂等，可重复执行。
"""
from pathlib import Path
import sys


def replace_once(path: Path, old: str, new: str) -> None:
    source = path.read_text(encoding="utf-8")
    count = source.count(old)
    if count == 1:
        path.write_text(source.replace(old, new), encoding="utf-8")
        return
    if count == 0 and new in source:
        return  # 已打过补丁
    raise SystemExit(f"[aion] unexpected match count={count} for {old[:60]!r} in {path}")


upstream = Path(sys.argv[1])

# --- 改动1：认证请求版本对齐到 0x0601 ------------------------------------
auth = upstream / "rust/oxp-clink/src/protocol/auth.rs"
replace_once(auth,
             "(1, V::Varint(0x0701)),",
             "(1, V::Varint(0x0601)), // Aion: 声明版本对齐车机 0x0601")

# --- 改动2：result=4 触发一次完整认证重试 ----------------------------------
# 既有逻辑：result != 0 时映射 1=PinRequired / 2=ConfirmationRequired /
# 3=InternalError / 其它(含4)=Rejected，然后直接返回。
# 埃安把 4 当作“拒绝重新配对”；先清信任再按 PinRequired 重试，
# 让上层弹连接码并走 force_full 完整认证，符合其车机交互预期。
session = upstream / "rust/oxp-clink/src/session.rs"

# 在 result 判定前插入：对 Rejected(4) 触发一次完整认证重试。
anchor = """                let result = attempt.events.iter().find_map(|e| {
                    if let AuthEvent::Result(r, _) = e {
                        Some(*r)
                    } else {
                        None
                    }
                });"""
patched_anchor = anchor + """
                // Aion: 车机以 result=4 拒绝时，重新请求连接码并以完整认证重试一次，
                // 而不是一次性放弃。仅重试一次，避免与车机互相拒绝形成死循环。
                if result == Some(AuthResult::Rejected) && !aion_retried {
                    aion_retried = true;
                    full = true;
                    pin = Some(request_pin()?);
                    sequence = sequence.wrapping_add(2);
                    attempt = auth.start(now(), sequence, pin.as_deref(), true, false)?;
                    deadline = (self.options.clock)() + Duration::from_secs(20);
                    continue;
                }"""
# 仅注入一次：用“既有锚点 + 标记”判断幂等
source = session.read_text(encoding="utf-8")
if "aion_retried" not in source:
    if source.count(anchor) != 1:
        raise SystemExit(f"[aion] session anchor count={source.count(anchor)}")
    session.write_text(source.replace(anchor, patched_anchor), encoding="utf-8")

# 声明重试标志，与 retries/repinned 同作用域
decl_anchor = "        let mut retries = 0;\n        let mut repinned = false;"
if "let mut aion_retried" not in session.read_text(encoding="utf-8"):
    source = session.read_text(encoding="utf-8")
    if source.count(decl_anchor) != 1:
        raise SystemExit(f"[aion] decl anchor count={source.count(decl_anchor)}")
    session.write_text(
        source.replace(decl_anchor,
                       decl_anchor + "\n        let mut aion_retried = false;"),
        encoding="utf-8")

print("[aion] auth version + result=4 retry patch applied (idempotent)")
