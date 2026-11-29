"""tests/test_maker_and_rebalance_filter.py

验证两项交易成本优化：
  1. 双条件微幅调仓过滤 (should_skip_rebalance)：固定金额 + 相对当前仓位百分比；
  2. Maker 优先下单 (_place_order_maker_first)：Post-Only 挂一档，支持全成/部分成交补市价/拒单兜底与滑点核算。
"""
import pathlib
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from config import Config
from api.services.trading_service import TradingService, should_skip_rebalance


class TestDualRebalanceFilter:
    """双条件微幅调仓过滤测试。"""

    def test_skips_when_below_notional(self):
        skip, reason = should_skip_rebalance(
            delta_sz=0.01,
            net_current_sz=0.05,
            target_held_sz=0.06,
            ct_val=0.01,
            last_price=60000.0,  # 增量 6 USDT < 20 USDT (但相对变动 20% >= 8%)
            min_notional=20.0,
            min_pct=0.08,
        )
        assert skip is True
        assert "金额阈值" in reason

    def test_skips_large_account_micro_jitter_by_relative_pct(self):
        # 8010 大资金典型场景：持仓 1.80 张，信号抖动增量 0.06 张 (≈ 36 USDT >= 20 USDT)，
        # 但相对当前仓位仅变动 3.3% < 8%，应被过滤省手续费
        skip, reason = should_skip_rebalance(
            delta_sz=0.06,
            net_current_sz=1.80,
            target_held_sz=1.86,
            ct_val=0.01,
            last_price=60000.0,
            min_notional=20.0,
            min_pct=0.08,
        )
        assert skip is True
        assert "比例阈值" in reason

    def test_allows_when_both_notional_and_pct_exceed_thresholds(self):
        skip, _ = should_skip_rebalance(
            delta_sz=0.20,
            net_current_sz=1.80,
            target_held_sz=2.00,
            ct_val=0.01,
            last_price=60000.0,  # 120 USDT >= 20 且 11.1% >= 8%
            min_notional=20.0,
            min_pct=0.08,
        )
        assert skip is False

    def test_never_skips_close_open_reverse_or_ladder_tp(self):
        # 全平
        assert should_skip_rebalance(-0.02, 0.02, 0.0, 0.01, 60000.0, 20.0, 0.08)[0] is False
        # 新开
        assert should_skip_rebalance(0.02, 0.0, 0.02, 0.01, 60000.0, 20.0, 0.08)[0] is False
        # 反转
        assert should_skip_rebalance(-0.04, 0.02, -0.02, 0.01, 60000.0, 20.0, 0.08)[0] is False
        # 阶梯止盈减仓
        assert should_skip_rebalance(
            -0.05, 1.80, 1.75, 0.01, 60000.0, 20.0, 0.08, ladder_tp_triggered=True
        )[0] is False


class TestMakerFirstExecution:
    """Post-Only Maker 优先下单与超时撤单补市价测试。"""

    def _make_service(self, tmp_path: pathlib.Path) -> TradingService:
        svc = TradingService(auto_trade_state_file=str(tmp_path / "state.json"))
        svc.audit.log_path = tmp_path / "audit.jsonl"
        return svc

    def test_disabled_flag_sends_market_directly(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "TRADING_MODE", "live")
        monkeypatch.setattr(Config, "PREFER_MAKER_ORDER", False)

        svc = self._make_service(tmp_path)
        client = MagicMock()
        client.place_order.return_value = {"ordId": "m1", "live": True}
        client.get_order.return_value = {"avgPx": "60005.0"}

        res, avg_px, metrics = svc._place_order_maker_first(
            trade_client=client,
            inst_id="BTC-USDT-SWAP",
            side="buy",
            pos_side="net",
            order_sz=1.0,
            sz_str="1.00",
            cl_ord_id="ap123BTC",
            sl_price_str="58200.0",
            inst_info={"tickSz": "0.1"},
            lot_sz=0.01,
            min_sz=0.01,
        )
        assert res["ordId"] == "m1"
        assert avg_px == 60005.0
        assert metrics["mode"] == "market"
        assert client.place_order.call_count == 1
        assert client.place_order.call_args.kwargs["ord_type"] == "market"

    def test_maker_full_fill_within_timeout(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "TRADING_MODE", "live")
        monkeypatch.setattr(Config, "PREFER_MAKER_ORDER", True)
        monkeypatch.setattr(Config, "MAKER_TIMEOUT_SECONDS", 1.0)
        monkeypatch.setattr(Config, "MAKER_POLL_INTERVAL_SECONDS", 0.1)

        svc = self._make_service(tmp_path)
        client = MagicMock()
        client.place_order.return_value = {"ordId": "po1", "live": True}
        client.get_order.return_value = {"state": "filled", "accFillSz": "1.20", "avgPx": "60000.0"}

        with patch.object(svc, "_get_best_bid_ask", return_value=(60000.0, 60006.0)):
            res, avg_px, metrics = svc._place_order_maker_first(
                trade_client=client,
                inst_id="BTC-USDT-SWAP",
                side="buy",
                pos_side="net",
                order_sz=1.20,
                sz_str="1.20",
                cl_ord_id="ap123BTC",
                sl_price_str="58200.0",
                inst_info={"tickSz": "0.1"},
                lot_sz=0.01,
                min_sz=0.01,
            )

        assert res["ordId"] == "po1"
        assert avg_px == 60000.0
        assert metrics["mode"] == "maker_full"
        assert metrics["maker_sz"] == 1.20
        assert metrics["taker_sz"] == 0.0
        # 买一 60000 成交 vs 初始卖一 60006：省了 -1.0 bps 点差！
        assert metrics["slippage_vs_init_bps"] < 0
        assert client.cancel_order.call_count == 0
        assert client.place_order.call_args.kwargs["ord_type"] == "post_only"
        assert client.place_order.call_args.kwargs["px"] == "60000.0"

    def test_maker_partial_fill_cancels_and_fills_only_remaining_by_market(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "TRADING_MODE", "live")
        monkeypatch.setattr(Config, "PREFER_MAKER_ORDER", True)
        monkeypatch.setattr(Config, "MAKER_TIMEOUT_SECONDS", 0.5)
        monkeypatch.setattr(Config, "MAKER_POLL_INTERVAL_SECONDS", 0.1)

        svc = self._make_service(tmp_path)
        client = MagicMock()
        client.place_order.side_effect = [
            {"ordId": "po2", "live": True},
            {"ordId": "mkt2", "live": True},
        ]

        # 轮询阶段一直 partially_filled (0.60 张)，撤单后再查仍为 0.60 张，最后查补单均价 60030.0
        def fake_get_order(inst_id, cl_id):
            if cl_id.endswith("m"):
                return {"state": "filled", "accFillSz": "1.20", "avgPx": "60030.0"}
            return {"state": "partially_filled", "accFillSz": "0.60", "avgPx": "60000.0"}

        client.get_order.side_effect = fake_get_order

        with patch.object(svc, "_get_best_bid_ask", return_value=(60000.0, 60001.0)), \
             patch("api.services.trading_service.time.sleep", return_value=None):
            # 让时间快速越过 deadline
            ticks = iter([100.0, 100.0, 100.6, 100.7, 100.8])
            with patch("api.services.trading_service.time.time", side_effect=lambda: next(ticks, 101.0)):
                res, avg_px, metrics = svc._place_order_maker_first(
                    trade_client=client,
                    inst_id="BTC-USDT-SWAP",
                    side="buy",
                    pos_side="net",
                    order_sz=1.80,
                    sz_str="1.80",
                    cl_ord_id="ap999BTC",
                    sl_price_str="58200.0",
                    inst_info={"tickSz": "0.1"},
                    lot_sz=0.01,
                    min_sz=0.01,
                )

        assert client.cancel_order.call_count == 1
        assert client.place_order.call_count == 2
        # 第二笔市价补单必须只补剩余 1.20 张，绝不重复下 1.80 张！
        second_call = client.place_order.call_args_list[1].kwargs
        assert second_call["ord_type"] == "market"
        assert second_call["sz"] == "1.20"
        assert second_call["sl_trigger_px"] == "58200.0"

        assert metrics["mode"] == "maker_partial_taker_fallback"
        assert metrics["maker_sz"] == 0.60
        assert metrics["taker_sz"] == 1.20
        assert abs(avg_px - (0.60 * 60000.0 + 1.20 * 60030.0) / 1.80) < 1e-6

    def test_maker_rejected_falls_back_cleanly_to_market(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Config, "TRADING_MODE", "live")
        monkeypatch.setattr(Config, "PREFER_MAKER_ORDER", True)

        svc = self._make_service(tmp_path)
        client = MagicMock()
        client.place_order.side_effect = [
            RuntimeError("OKX 下单被拒绝 [51008]: Post only order rejected"),
            {"ordId": "mkt_fb", "live": True},
        ]
        client.get_order.return_value = {"avgPx": "59990.0"}

        with patch.object(svc, "_get_best_bid_ask", return_value=(59995.0, 60000.0)):
            res, avg_px, metrics = svc._place_order_maker_first(
                trade_client=client,
                inst_id="BTC-USDT-SWAP",
                side="sell",
                pos_side="net",
                order_sz=0.50,
                sz_str="0.50",
                cl_ord_id="ap555BTC",
                sl_price_str="61800.0",
                inst_info={"tickSz": "0.1"},
                lot_sz=0.01,
                min_sz=0.01,
            )

        assert res["ordId"] == "mkt_fb"
        assert avg_px == 59990.0
        assert metrics["mode"] == "taker_fallback"
        assert metrics["maker_sz"] == 0.0
        assert metrics["taker_sz"] == 0.50
        assert "51008" in metrics["maker_reject_reason"]
        # 卖单初始买一 59995，最终 59990 成交，滑点为正 (约 +0.83 bps)
        assert metrics["slippage_vs_init_bps"] > 0
