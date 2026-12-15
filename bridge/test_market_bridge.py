import unittest
from urllib.parse import urlparse, parse_qs
from market_bridge import M, build, normalize, history

AT=1800000000000
def fake(url):
    q=parse_qs(urlparse(url).query)
    m=int(q["interval"][0][:-1]); end=int(q["endTime"][0]); n=int(q["limit"][0])
    rows=[dict(time=t,open="1",high="1.1",low=".9",close="1.02",baseVol="10",quoteVol="10.2") for t in range(end-n*m*M,end,m*M)]
    return dict(code=0,data=rows[::-1])

class BridgeTests(unittest.TestCase):
    def test_snapshot(self):
        s=build("GUAUSDT",AT,fake)
        self.assertEqual(s["quality"],"validated_contiguous_ohlcv")
        self.assertFalse(s["liveConfirmationAllowed"])
        self.assertEqual(len(s["candles"]["1m"]),630)
        self.assertEqual(len(s["candles"]["3m"]),210)
        self.assertAlmostEqual(s["candles"]["3m"][-1]["quoteVol"],30.6)
        self.assertIsNotNone(s["timeframeMetrics"]["15m"]["ema"]["200"])
        self.assertIsNone(s["timeframeMetrics"]["3m"]["tradeCount"])
    def test_incremental(self):
        first=build("GUAUSDT",AT,fake)
        calls=[]
        def tracked(url):
            calls.append(url)
            return fake(url)
        second=build("GUAUSDT",AT+30*M,tracked,first)
        self.assertEqual(len(calls),3)
        self.assertEqual(second["candles"]["1m"][-1]["time"],AT+29*M)
    def test_reject_bad_range(self):
        with self.assertRaises(ValueError):
            normalize(dict(time=AT,open=2,high=1.1,low=.9,close=1,baseVol=10,quoteVol=10))
    def test_reject_missing(self):
        def missing(url):
            p=fake(url);p["data"].pop(3);return p
        with self.assertRaises(ValueError):
            history("GUAUSDT",1,AT,10,missing)
    def test_inclusive_boundary(self):
        def inclusive(url):
            p=fake(url); q=parse_qs(urlparse(url).query)
            p["data"].pop();p["data"].append(dict(p["data"][0],time=int(q["endTime"][0])))
            return p
        self.assertEqual(len(history("GUAUSDT",1,AT,10,inclusive)),10)
    def test_reject_exchange_error(self):
        with self.assertRaises(ValueError):
            history("GUAUSDT",1,AT,10,lambda _:dict(code=10006,msg="rate limit"))
if __name__=="__main__": unittest.main()
