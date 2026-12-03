"""tests/test_auto_trade_alignment_and_restore.py

验证两项实盘执行层改进：
  1. K 线整周期对齐 (next_bar_aligned_time)：消除固定 sleep 引起的分钟级漂移；
  2. 自动交易状态持久化与重启自恢复 (restore_auto_trade)：重启自动续跑，主动停止不误启。
"""
import json
import pathlib
import sys
import threading
from unittest.mock import patch

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from config import Config
from api.services.trading_service import TradingService, next_bar_aligned_time


class TestNextBarAlignedTime:
    """整周期 K 线收盘边界对齐测试。"""

    def test_15m_mid_bar_snaps_to_next_close_plus_offset(self):
        # UTC 00:04:16 -> 应直接对齐到 00:15:05 (905.0)
        base = 1795910400.0  # 整点 UTC 时间戳 (900 的整数倍)
        assert base % 900 == 0
        now_ts = base + 4 * 60 + 16
        nxt = next_bar_aligned_time(now_ts, bar_minutes=15, interval_seconds=900, align_to_bar=True, offset_seconds=5)
        assert nxt == base + 900 + 5

    def test_15m_zero_drift_over_100_cycles(self):
        # 模拟每轮执行耗时 1.2s ~ 3.8s，连续 100 轮后仍严格落在 :00:05 / :15:05 / :30:05 / :45:05
        base = 1795910400.0
        cur = base + 5.0
        for i in range(1, 101):
            exec_latency = 1.2 + (i % 4) * 0.8
            nxt = next_bar_aligned_time(
                cur + exec_latency,
                bar_minutes=15,
                interval_seconds=900,
                align_to_bar=True,
                offset_seconds=5,
            )
            assert nxt == base + i * 900 + 5.0
            cur = nxt

    def test_debounce_just_before_boundary_skips_to_next_bar(self):
        # 若恰好在 00:15:04.4 执行完（距 00:15:05 不足 1 秒），跳过到 00:30:05 防重复执行
        base = 1795910400.0
        now_ts = base + 904.4
        nxt = next_bar_aligned_time(now_ts, bar_minutes=15, interval_seconds=900, align_to_bar=True, offset_seconds=5)
        assert nxt == base + 1800 + 5.0

    def test_30m_and_1h_alignment(self):
        base = 1795910400.0  # 3600 的整数倍
        assert base % 3600 == 0
        assert next_bar_aligned_time(base + 123.0, bar_minutes=30, interval_seconds=1800, offset_seconds=5) == base + 1805.0
        assert next_bar_aligned_time(base + 123.0, bar_minutes=60, interval_seconds=3600, offset_seconds=5) == base + 3605.0

    def test_align_disabled_uses_fixed_interval(self):
        now_ts = 1795910656.0
        nxt = next_bar_aligned_time(now_ts, bar_minutes=15, interval_seconds=900, align_to_bar=False, offset_seconds=5)
        assert nxt == now_ts + 900.0

    def test_sub_minute_interval_uses_fixed_interval(self):
        now_ts = 1795910656.0
        nxt = next_bar_aligned_time(now_ts, bar_minutes=15, interval_seconds=10, align_to_bar=True, offset_seconds=5)
        assert nxt == now_ts + 10.0

    def test_interval_smaller_than_bar_aligns_to_interval(self):
        base = 1795910400.0
        nxt = next_bar_aligned_time(base + 50.0, bar_minutes=60, interval_seconds=300, align_to_bar=True, offset_seconds=5)
        assert nxt == base + 305.0


class TestAutoTradePersistenceAndRestore:
    """自动交易持久化与重启自恢复测试。"""

    def _make_service(self, tmp_path: pathlib.Path) -> TradingService:
        svc = TradingService(
            auto_trade_state_file=str(tmp_path / "auto_trade_state.json"),
            auto_trade_snapshot_file=str(tmp_path / "active_live_strategy.json"),
        )
        svc.audit.log_path = tmp_path / "audit.jsonl"
        return svc

    def test_start_persists_and_fresh_instance_restores(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "TRADING_MODE", "paper")
        monkeypatch.setattr(Config, "AUTO_TRADE_PERSIST_STATE", True)

        svc1 = self._make_service(tmp_path)
        with patch.object(threading.Thread, "start", return_value=None):
            res = svc1.start_auto_trade(
                strategy_path="strategies/best_BTC-USDT-SWAP_15m.json",
                inst_id="BTC-USDT-SWAP",
                capital=680.0,
                leverage=5,
                bar="15m",
                max_position_pct=0.5,
                interval_seconds=900,
                ladder_tp=True,
            )
        assert res["ok"] is True

        state_file = tmp_path / "auto_trade_state.json"
        assert state_file.exists()
        saved = json.loads(state_file.read_text(encoding="utf-8"))
        assert saved["running"] is True
        assert saved["inst_id"] == "BTC-USDT-SWAP"
        assert saved["bar"] == "15m"
        assert saved["capital"] == 680.0
        assert saved["interval_seconds"] == 900

        # 模拟进程重启后的全新实例
        svc2 = self._make_service(tmp_path)
        with patch.object(threading.Thread, "start", return_value=None):
            restore_res = svc2.restore_auto_trade()
        assert restore_res["ok"] is True
        assert restore_res["restored"] is True
        st = svc2.get_auto_trade_status()
        assert st["running"] is True
        assert st["restored"] is True
        assert st["inst_id"] == "BTC-USDT-SWAP"
        assert st["bar"] == "15m"
        assert st["align_to_bar"] is True
        assert st["bar_offset_seconds"] == Config.AUTO_TRADE_BAR_OFFSET_SECONDS

    def test_explicit_stop_prevents_auto_restore(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "TRADING_MODE", "paper")
        monkeypatch.setattr(Config, "AUTO_TRADE_PERSIST_STATE", True)

        svc1 = self._make_service(tmp_path)
        with patch.object(threading.Thread, "start", return_value=None):
            svc1.start_auto_trade(
                strategy_path="strategies/best_ETH-USDT-SWAP_15m.json",
                inst_id="ETH-USDT-SWAP",
                capital=78.73,
                leverage=5,
                bar="15m",
                interval_seconds=900,
            )
            stop_res = svc1.stop_auto_trade()
        assert stop_res["ok"] is True

        saved = json.loads((tmp_path / "auto_trade_state.json").read_text(encoding="utf-8"))
        assert saved["running"] is False

        # 重启后不会误启
        svc2 = self._make_service(tmp_path)
        restore_res = svc2.restore_auto_trade()
        assert restore_res["ok"] is True
        assert restore_res["restored"] is False
        assert svc2.get_auto_trade_status()["running"] is False

    def test_missing_or_corrupted_state_file_is_safe(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "AUTO_TRADE_PERSIST_STATE", True)
        svc = self._make_service(tmp_path)
        r1 = svc.restore_auto_trade()
        assert r1["restored"] is False

        (tmp_path / "auto_trade_state.json").write_text("{broken json", encoding="utf-8")
        r2 = svc.restore_auto_trade()
        assert r2["restored"] is False
        assert r2["ok"] is False

    def test_persist_disabled_flag(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "TRADING_MODE", "paper")
        monkeypatch.setattr(Config, "AUTO_TRADE_PERSIST_STATE", False)
        svc = self._make_service(tmp_path)
        with patch.object(threading.Thread, "start", return_value=None):
            svc.start_auto_trade(
                strategy_path="strategies/best_BTC-USDT-SWAP_15m.json",
                inst_id="BTC-USDT-SWAP",
            )
        assert not (tmp_path / "auto_trade_state.json").exists()
        assert svc.restore_auto_trade()["restored"] is False


class TestLiveStrategySnapshotLock:
    """实盘策略快照锁定防训练覆盖测试。"""

    def _make_service(self, tmp_path: pathlib.Path) -> TradingService:
        svc = TradingService(
            auto_trade_state_file=str(tmp_path / "auto_trade_state.json"),
            auto_trade_snapshot_file=str(tmp_path / "active_live_strategy.json"),
        )
        svc.audit.log_path = tmp_path / "audit.jsonl"
        return svc

    def test_snapshot_protects_live_and_restore_from_training_overwrite(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "TRADING_MODE", "paper")
        monkeypatch.setattr(Config, "AUTO_TRADE_PERSIST_STATE", True)
        monkeypatch.setattr(Config, "AUTO_TRADE_SNAPSHOT_STRATEGY", True)

        strat_file = tmp_path / "best_BTC-USDT-SWAP_15m.json"
        strat_file.write_text(json.dumps({
            "symbol": "BTC-USDT-SWAP",
            "timeframe": "15m",
            "formula": [66, 113, 147],
            "best_score": 5.39,
        }), encoding="utf-8")

        svc1 = self._make_service(tmp_path)
        with patch.object(threading.Thread, "start", return_value=None):
            res = svc1.start_auto_trade(
                strategy_path=str(strat_file),
                inst_id="BTC-USDT-SWAP",
                bar="15m",
                interval_seconds=900,
            )
        assert res["ok"] is True
        st1 = svc1.get_auto_trade_status()
        assert st1["snapshot_locked"] is True
        snap_path = pathlib.Path(st1["effective_strategy_path"])
        assert snap_path.exists()
        assert snap_path != strat_file

        # 模拟后台训练刷出新高分，原地覆盖原始 strategies/best_BTC-USDT-SWAP_15m.json
        strat_file.write_text(json.dumps({
            "symbol": "BTC-USDT-SWAP",
            "timeframe": "15m",
            "formula": [44, 22, 95],
            "best_score": 7.12,
        }), encoding="utf-8")

        # 实盘锁定的快照内容必须纹丝不动，仍为 5.39 老策略
        locked = json.loads(snap_path.read_text(encoding="utf-8"))
        assert locked["formula"] == [66, 113, 147]
        assert locked["best_score"] == 5.39

        # 即使此时进程意外重启并自恢复，也必须继续沿用已锁定的 5.39 快照，不能误切到训练中间产物
        svc2 = self._make_service(tmp_path)
        with patch.object(threading.Thread, "start", return_value=None):
            restore_res = svc2.restore_auto_trade()
        assert restore_res["restored"] is True
        locked_after_restore = json.loads(snap_path.read_text(encoding="utf-8"))
        assert locked_after_restore["formula"] == [66, 113, 147]
        assert locked_after_restore["best_score"] == 5.39

        # 用户主动停止并重新手动启动后，才会显式刷新快照至 7.12 新策略
        svc2.stop_auto_trade()
        with patch.object(threading.Thread, "start", return_value=None):
            svc2.start_auto_trade(
                strategy_path=str(strat_file),
                inst_id="BTC-USDT-SWAP",
                bar="15m",
                interval_seconds=900,
            )
        refreshed = json.loads(snap_path.read_text(encoding="utf-8"))
        assert refreshed["formula"] == [44, 22, 95]
        assert refreshed["best_score"] == 7.12

    def test_snapshot_disabled_flag(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "TRADING_MODE", "paper")
        monkeypatch.setattr(Config, "AUTO_TRADE_SNAPSHOT_STRATEGY", False)
        strat_file = tmp_path / "best_BTC-USDT-SWAP_15m.json"
        strat_file.write_text(json.dumps({"formula": [1, 2], "best_score": 5.0}), encoding="utf-8")

        svc = self._make_service(tmp_path)
        with patch.object(threading.Thread, "start", return_value=None):
            svc.start_auto_trade(strategy_path=str(strat_file), inst_id="BTC-USDT-SWAP")
        st = svc.get_auto_trade_status()
        assert st["snapshot_locked"] is False
        assert st["effective_strategy_path"] == str(strat_file)

