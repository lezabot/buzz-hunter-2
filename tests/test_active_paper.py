import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import yaml
from buzzhunter.core import entry_rejection_reasons, evaluate
from buzzhunter.main import scan
from buzzhunter.portfolio import PaperPortfolio

NOW = 1800000120
CFG = yaml.safe_load(Path('config.yaml').read_text())

class Feed:
    def products(self, limit, watchlist): return ['TEST-USD']
    def market(self, symbol):
        return dict(price=.5, change_24h_pct=7, volume_usd_24h=8000000, spread_pct=.001)
    def volume_spike_15m(self, symbol): return 0
    def confirmation(self, symbol, include_depth=True):
        assert not include_depth
        return dict(rvol=1.1, momentum_5m_pct=.25, momentum_15m_pct=.08, vwap_gap_pct=.2)

class ActivePaperTests(unittest.TestCase):
    def test_active_scan_buys_and_reports_without_live_orders(self):
        with tempfile.TemporaryDirectory() as d:
            p = PaperPortfolio(Path(d)/'state.json', CFG)
            with patch('buzzhunter.main.time.time', return_value=NOW):
                status=scan(CFG, Feed(), None, p, Path(d)/'status.json')
            self.assertEqual(status['paper_buys'], ['TEST-USD'])
            self.assertEqual(status['daily']['buys'], 1)
            self.assertEqual(status['mode'], 'paper')

    def test_no_unconfirmed_or_illiquid_entries(self):
        m = Feed().market('TEST-USD')
        for confirmation in [None, dict(rvol=1.1, momentum_5m_pct=-.1, momentum_15m_pct=.1, vwap_gap_pct=.1)]:
            m['confirmation'] = confirmation
            self.assertTrue(entry_rejection_reasons(evaluate(m, CFG), m, CFG))
        m['confirmation'] = Feed().confirmation('TEST-USD', False)
        m['volume_usd_24h'] = 100
        self.assertIn('24h_volume_below_minimum', entry_rejection_reasons(evaluate(m, CFG), m, CFG))
        m['volume_usd_24h'] = 8000000
        m['spread_pct'] = .1
        self.assertIn('spread_too_wide', entry_rejection_reasons(evaluate(m, CFG), m, CFG))

    def test_hold_multiple_days_and_fee_adjusted_profit(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'state.json'
            p=PaperPortfolio(path, CFG)
            p.day_check({}, NOW)
            self.assertTrue(p.buy('TEST-USD', .5, {}, NOW))
            for day in (1,2,3):
                p.day_check({'TEST-USD': .5}, NOW+day*86400)
                p.exits({'TEST-USD': .5}, NOW+day*86400)
                self.assertIn('TEST-USD', p.state['positions'])
            p=PaperPortfolio(path, CFG)
            self.assertEqual(len(p.state['trades']), 1)
            p.exits({'TEST-USD': .54}, NOW+4*86400)
            self.assertEqual(p.state['trades'][-1]['reason'], 'take_profit')
            trade=p.state['trades'][-1]
            self.assertAlmostEqual(trade['pnl'], p.state['cash']-1000)
            self.assertGreater(trade['fee'], 0)
            self.assertGreater(trade['pnl'], 0)

    def test_stop_loss_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            p=PaperPortfolio(Path(d)/'state.json', CFG)
            p.day_check({}, NOW)
            self.assertTrue(p.buy('TEST-USD', .5, {}, NOW))
            p.exits({'TEST-USD': .45}, NOW+86400)
            self.assertEqual(p.state['trades'][-1]['reason'], 'stop_loss')
            self.assertLess(p.state['trades'][-1]['pnl'], 0)
