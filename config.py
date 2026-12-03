"""
config.py — 全局配置（根目录 Config 类）

品种、数据、风控等全局配置统一由此管理。
模型层参数见 model/config.py 的 ModelConfig。
"""
import os
import sys
import pathlib
from dotenv import load_dotenv


# ── 路径 ──────────────────────────────────────────────────────────────────
if getattr(sys, "frozen", False):
    # PyInstaller 打包环境：根目录以可执行文件所在目录为准
    BASE_DIR = pathlib.Path(sys.executable).resolve().parent
    # web 静态文件优先在 sys._MEIPASS 或 exe 旁
    if hasattr(sys, "_MEIPASS") and (pathlib.Path(sys._MEIPASS) / "web").exists():
        WEB_DIR = pathlib.Path(sys._MEIPASS) / "web"
    elif (BASE_DIR / "web").exists():
        WEB_DIR = BASE_DIR / "web"
    else:
        WEB_DIR = BASE_DIR / "_internal" / "web"
else:
    BASE_DIR = pathlib.Path(__file__).resolve().parent
    WEB_DIR = BASE_DIR / "web"

# 加载 .env 环境变量（优先从 BASE_DIR 读取）
if (BASE_DIR / ".env").exists():
    load_dotenv(BASE_DIR / ".env", override=True)
else:
    load_dotenv(override=True)

DATA_DIR = BASE_DIR / "data"
STRATEGIES_DIR = BASE_DIR / "strategies"
CHECKPOINT_DIR = BASE_DIR / "checkpoints"

for _d in (DATA_DIR, STRATEGIES_DIR, CHECKPOINT_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def resolve_path(p: os.PathLike | str) -> pathlib.Path:
    """将相对路径统一解析为基于 BASE_DIR 的绝对路径；若本就是绝对路径则保持不变。"""
    path = pathlib.Path(p)
    return path if path.is_absolute() else (BASE_DIR / path)


class Config:
    """全局配置——品种、数据路径、风控、OKX 连接、交易模式。"""

    resolve_path = staticmethod(resolve_path)

    # ── 路径 ──────────────────────────────────────────────────────────────
    BASE_DIR = str(BASE_DIR)
    DATA_DIR = str(DATA_DIR)
    STRATEGIES_DIR = str(STRATEGIES_DIR)
    CHECKPOINT_DIR = str(CHECKPOINT_DIR)
    WEB_DIR = str(WEB_DIR)
    STRATEGY_FILE = str(pathlib.Path(STRATEGIES_DIR) / "best_mt5_strategy.json")

    # ── OKX API ──────────────────────────────────────────────────────────
    OKX_API_KEY = os.getenv("OKX_API_KEY", "")
    OKX_API_SECRET = os.getenv("OKX_API_SECRET", "")
    OKX_API_PASSPHRASE = os.getenv("OKX_API_PASSPHRASE", "")
    OKX_API_BASE = os.getenv("OKX_API_BASE", "https://www.okx.com")
    OKX_API_SIMULATED = os.getenv("OKX_SIMULATED", "1") == "1"  # 默认模拟盘
    OKX_BROKER_TAG = "c314b0aecb5bBCDE"

    # ── 交易模式 ──────────────────────────────────────────────────────────
    # 默认 paper（模拟盘），live 需显式开启
    TRADING_MODE = os.getenv("TRADING_MODE", "paper")  # paper | live

    @classmethod
    def is_live(cls) -> bool:
        """是否为实盘模式。需要显式设置 TRADING_MODE=live 且配置完整凭证。"""
        return cls.TRADING_MODE == "live" and bool(
            cls.OKX_API_KEY and cls.OKX_API_SECRET and cls.OKX_API_PASSPHRASE
        )

    @classmethod
    def is_paper(cls) -> bool:
        return not cls.is_live()

    # ── 风控默认值 ────────────────────────────────────────────────────────
    DEFAULT_CAPITAL = 10000.0       # 默认本金 (USDT)
    DEFAULT_LEVERAGE = 5            # 默认杠杆
    MAX_LEVERAGE = 20               # 最大杠杆
    MAX_DAILY_LOSS_PCT = 0.10       # 单日最大亏损 10%
    MAX_POSITION_PCT = 0.30         # 单品种最大仓位占比 30%
    COST_RATE = 0.0005              # 默认手续费率 (0.05%)
    SLIPPAGE = 0.0003               # 默认滑点 (0.03%)
    # 微幅调仓过滤阈值 (USDT 名义价值)：同向增减仓的增量名义价值低于该值时跳过下单，
    # 避免噪声级调仓空耗手续费。按名义价值而非张数过滤，自动适配各币种 ctVal
    # （如 BTC 0.01张≈6.4U、ETH 0.01张≈35U、SOL 1张≈210U 的粒度差异）。
    # 全额平仓(目标=0)、新开仓与反转不受影响；设为 0 关闭该过滤。
    MIN_REBALANCE_NOTIONAL = float(os.getenv("MIN_REBALANCE_NOTIONAL", "20"))

    # ── 默认品种 ──────────────────────────────────────────────────────────
    DEFAULT_SYMBOLS = [
        "BTC-USDT-SWAP",
        "ETH-USDT-SWAP",
    ]

    # ── Web 服务 ──────────────────────────────────────────────────────────
    WEB_HOST = os.getenv("WEB_HOST", "0.0.0.0")
    WEB_PORT = int(os.getenv("WEB_PORT", "8009"))

    # ── 实时信号 ──────────────────────────────────────────────────────────
    # 实时/实盘侧最小 bar 数：特征 warm-up（robust_norm 200 + EMA26 ~360）
    # + VM 滚动归一化窗口 500 → 取 800 保证数值路径稳定（不足则拒绝出信号）
    REALTIME_MIN_BARS = int(os.getenv("REALTIME_MIN_BARS", "800"))

    # ── Reef 自进化与自适应 Harness ───────────────────────────────────────────
    ENABLE_DYNAMIC_HARNESS = os.getenv("ENABLE_DYNAMIC_HARNESS", "1") == "1"  # 开启自适应风控
    HARNESS_MIN_SL = float(os.getenv("HARNESS_MIN_SL", "0.015"))            # 动态最小止损 1.5%
    HARNESS_MAX_SL = float(os.getenv("HARNESS_MAX_SL", "0.040"))            # 动态最大止损 4.0%
    HARNESS_DEFAULT_SL = float(os.getenv("HARNESS_DEFAULT_SL", "0.030"))    # 默认基线止损 3.0%

    # ── Reef Phase 3: Grow, Shadow & Commit ─────────────────────────────────
    AUTO_COMMIT_STRATEGY = os.getenv("AUTO_COMMIT_STRATEGY", "0") == "1"    # 是否开启自动无感热替换交付
    SHADOW_MIN_IMPROVEMENT = float(os.getenv("SHADOW_MIN_IMPROVEMENT", "0.03"))  # 影子评估超越基线最小幅度 (3%)
    # ── 阶梯主动止盈 (Ladder Take Profit) ──────────────────────────────────
    ENABLE_LADDER_TP = os.getenv("ENABLE_LADDER_TP", "1") == "1"            # 默认开启阶梯主动止盈
    LADDER_TP_TIER1_PCT = float(os.getenv("LADDER_TP_TIER1_PCT", "0.025"))  # 阶梯1浮盈阈值 2.5%（标的纯价差）
    LADDER_TP_TIER1_CAP = float(os.getenv("LADDER_TP_TIER1_CAP", "0.65"))   # 阶梯1仓位上限 65%（兑现 35%）
    LADDER_TP_TIER2_PCT = float(os.getenv("LADDER_TP_TIER2_PCT", "0.045"))  # 阶梯2浮盈阈值 4.5%（标的纯价差）
    LADDER_TP_TIER2_CAP = float(os.getenv("LADDER_TP_TIER2_CAP", "0.30"))   # 阶梯2仓位上限 30%（兑现 70%，余30%趋势底仓）

    # ── 保本止损与高水位追踪止损 (Breakeven & Trailing Stop Loss) ──────────────
    ENABLE_BREAKEVEN_SL = os.getenv("ENABLE_BREAKEVEN_SL", "1") == "1"      # 触发Tier 1后自动启用保本止损
    BREAKEVEN_BUFFER_PCT = float(os.getenv("BREAKEVEN_BUFFER_PCT", "0.0015"))  # 保本安全垫 0.15% (覆盖手续费与滑点)
    ENABLE_TRAILING_SL = os.getenv("ENABLE_TRAILING_SL", "1") == "1"        # 触发Tier 2后对剩余30%底仓启用高水位追踪
    TRAILING_STOP_CALLBACK_PCT = float(os.getenv("TRAILING_STOP_CALLBACK_PCT", "0.025"))  # 高位回撤回调比例 2.5%

    # ── 止损与仓位执行保护 ──────────────────────────────────────────────────
    # 止损出场后的同向重进冷却 (K 线根数)：交易所端止损或保本/追踪止损出场后，
    # N 根 K 线内禁止向被止损的方向开仓或加仓 (减仓、平仓、反向不受影响)。
    # N=1 表示 "止损所在的那根 K 线内不重进"，下一次信号会基于包含这次止损的完整 K 线重算。
    # 设为 0 关闭。
    STOP_REENTRY_COOLDOWN_BARS = int(os.getenv("STOP_REENTRY_COOLDOWN_BARS", "1"))
    # 交易所端止损单的锚点使用下单瞬间的实时最新价，而非上一根已收盘 K 线的收盘价。
    # 市价单成交价与实时价只差滑点；用收盘价时，快行情下止损可能离实际成本近 1~2 个百分点。
    SL_ANCHOR_TO_LIVE_PRICE = os.getenv("SL_ANCHOR_TO_LIVE_PRICE", "1") == "1"
    # 仓位规模按 min(本金参数, 账户实时权益) 计算：只缩不放。
    # 权益低于本金时按权益计 (回撤中自动降仓)，权益高于本金时仍按本金计。
    SIZE_ON_LIVE_EQUITY = os.getenv("SIZE_ON_LIVE_EQUITY", "1") == "1"

    # 自动交易整周期 K 线对齐：每次执行后自动对齐到下一根 K 线收盘边界 + offset 秒，
    # 避免固定 sleep 造成的分钟级漂移与晚进场滑点。
    AUTO_TRADE_ALIGN_TO_BAR = os.getenv("AUTO_TRADE_ALIGN_TO_BAR", "1") == "1"
    AUTO_TRADE_BAR_OFFSET_SECONDS = int(os.getenv("AUTO_TRADE_BAR_OFFSET_SECONDS", "5"))

    # 自动交易状态持久化：进程或服务器重启后自动恢复重启前运行中的自动交易任务；
    # 用户主动停止时写入 running=false，重启后不会误启。
    AUTO_TRADE_PERSIST_STATE = os.getenv("AUTO_TRADE_PERSIST_STATE", "1") == "1"
    AUTO_TRADE_STATE_FILE = os.getenv("AUTO_TRADE_STATE_FILE", "data/auto_trade_state.json")

    # 实盘策略快照锁定：启动自动交易时将目标策略冻结拷贝至独立快照文件，
    # 防止后台重训同名币种/周期时原地覆盖 strategies/best_*.json 导致实盘静默热切换。
    AUTO_TRADE_SNAPSHOT_STRATEGY = os.getenv("AUTO_TRADE_SNAPSHOT_STRATEGY", "1") == "1"
    AUTO_TRADE_SNAPSHOT_FILE = os.getenv("AUTO_TRADE_SNAPSHOT_FILE", "data/active_live_strategy.json")

    # 相对仓位微幅调仓过滤比例（与 MIN_REBALANCE_NOTIONAL 构成双条件）：
    # 同向增减仓时，若增量名义价值 < MIN_REBALANCE_NOTIONAL 或 |delta_sz|/|current_sz| < MIN_REBALANCE_PCT，
    # 则跳过下单，减少大资金账号高频碎单手续费；全平/新开/反转/阶梯止盈不受此过滤。
    MIN_REBALANCE_PCT = float(os.getenv("MIN_REBALANCE_PCT", "0.08"))

    # Maker 优先下单（Post-Only 限价挂盘口一档，超时未成自动撤单补市价）：
    # 仅用于常规开仓/调仓，紧急止损与单日风控清仓强制走市价；设为 0 可一键切回纯市价。
    PREFER_MAKER_ORDER = os.getenv("PREFER_MAKER_ORDER", "1") == "1"
    MAKER_TIMEOUT_SECONDS = float(os.getenv("MAKER_TIMEOUT_SECONDS", "3.0"))
    MAKER_POLL_INTERVAL_SECONDS = float(os.getenv("MAKER_POLL_INTERVAL_SECONDS", "0.5"))

# ── 运行时单例 ─────────────────────────────────────────────────────────────
cfg = Config()
