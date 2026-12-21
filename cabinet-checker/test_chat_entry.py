"""Run with python -m unittest test_chat_entry from cabinet-checker."""
import copy
import os
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask

import board
from chat_entry import parse_chat, snapshot


def sample():
    def row(uid, no, addr, customer, store="S1", typ="owner"):
        return dict(id=uid, order_no=no, address=addr, customer=customer, store=store,
                    type=typ, updated_at="2026-11-12", progress="生产中", logistics="",
                    finance_date="2026/11/12", cabinet="柜体", hidden=False)
    return [
        row("a", "YDX25001426110017", "清华园1栋101", "王先生"),
        row("b", "CDX25001426110018", "清华园1栋101", "李先生"),
        row("c", "MD250042811009", "阳光城3-2-101", "周先生"),
        row("d", "BDX25001426110020", "清华园1栋101", "王先生"),
        row("e", "BDX25001426110020", "阳光城3-2-101", "周先生"),
        row("f", "YDX25001426110017", "其他门店", "赵先生", store="S2"),
        row("g", "YDX25001426110017", "同店补单", "陈先生", typ="supplement"),
    ]


class ParserTest(unittest.TestCase):
    def parse(self, text):
        return parse_chat(text, sample()[:5])

    def test_mixed(self):
        result = self.parse("清华园1栋101\nYDX25001426110017 欠门板，周五补\n"
                            "cdx25001426110018\n以上全部完工\n\nMD250042811009 阳光城3-2-101 还欠2门、1个顶")
        self.assertFalse(result["warnings"])
        self.assertEqual([r["issue"] for r in result["rows"]], [""] * 3)
        self.assertEqual([r["progress"] for r in result["rows"]], ["欠门板，周五补", "已完工", "还欠2门、1个顶"])

    def test_shared_status_scope(self):
        r = self.parse("MD250042811009\n\nYDX25001426110017、CDX25001426110018\n以上统一欠门板，周五补")
        self.assertEqual([x["progress"] for x in r["rows"]], ["", "欠门板，周五补", "欠门板，周五补"])

    def test_free_text(self):
        r = self.parse("MD250042811009 司机已联系，待确认 12/24\n"
                       "CDX25001426110018 状态：补发 SF1234567890，周五跟进\n"
                       "YDX25001426110017\t清华园1栋101\t欠1门，还差2个顶")
        self.assertFalse(r["warnings"])
        self.assertFalse(any(x["issue"] for x in r["rows"]))
        self.assertEqual([x["progress"] for x in r["rows"]],
                         ["司机已联系，待确认 12/24", "补发 SF1234567890，周五跟进", "欠1门，还差2个顶"])

    def test_matching(self):
        result = self.parse("BDX25001426110020 已完工\nBDX25001426110020 清华园１栋101 报价中\n"
                            "MD250042811009 阳光城3-2-102 生产中\nYDX25001426119999 完工\n"
                            "YDX25001426110017 状态：等物流 2026/12/24，未完工")
        a, b, c, d = result["rows"]
        self.assertEqual(len(a["options"]), 2)
        self.assertTrue(a["issue"])
        self.assertEqual([x["id"] for x in b["options"]], ["d"])
        self.assertIn("地址不一致", c["issue"])
        self.assertEqual(c["progress"], "生产中")
        self.assertEqual(d["progress"], "等物流 2026/12/24，未完工")
        self.assertEqual(len(result["warnings"]), 1)


class ChatApiTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        swap = patch.object(board, "DATA_FILE", os.path.join(temp.name, "test.json"))
        swap.start()
        self.addCleanup(swap.stop)
        app = Flask("board")
        app.secret_key = "test-only"
        app.register_blueprint(board.bp)
        self.client = app.test_client()
        self.orders = sample()
        self.orders[0]["progress"] = ""
        board.save_data({"orders": self.orders, "stores": [{"code": "S1"}, {"code": "S2"}]})
        with self.client.session_transaction() as sess:
            sess["board_admin"] = True
        self.changes = [{"before": snapshot(o), "progress": "欠门板，周五补"} for o in self.orders[:2]]

    def post(self, action, **body):
        return self.client.post("/board/api/admin/chat/" + action, json={"store": "S1", "type": "owner", **body})

    def test_preview_is_scoped_read_only(self):
        r = self.post("preview", text="YDX25001426110017 完工").get_json()
        self.assertEqual(r["rows"][0]["options"], [snapshot(self.orders[0])])
        self.assertEqual(self.orders, board.load_data()["orders"])
        self.client.post("/board/api/admin/logout")
        for action in ["preview", "apply", "undo"]:
            self.assertEqual(self.post(action).status_code, 401)

    def test_apply_and_undo(self):
        result = self.post("apply", changes=self.changes).get_json()
        self.assertEqual(len(result["changed"]), 2)
        saved = self.client.get("/board/api/admin/data").get_json()["data"]["orders"]
        expected = copy.deepcopy(self.orders)
        for i in (0, 1):
            expected[i].update(progress="欠门板，周五补", updated_at=saved[i]["updated_at"])
        self.assertEqual(saved, expected)
        token = result["receipt"]
        self.assertEqual(self.post("undo", receipt=token, store="S2").status_code, 400)
        self.assertEqual(self.post("undo", receipt=token + "bad").status_code, 400)
        self.assertEqual(self.post("undo", receipt=token).status_code, 200)
        self.assertEqual(self.post("undo", receipt=token).status_code, 409)
        restored = board.load_data()["orders"]
        self.assertEqual([o["progress"] for o in restored], [o["progress"] for o in self.orders])

    def test_atomic_conflicts(self):
        for index in (5, 6, 0):
            bad = {"before": snapshot(self.orders[index]), "progress": "错误"}
            self.assertEqual(self.post("apply", changes=self.changes + [bad]).status_code, 409)
        self.assertEqual(self.post("apply", changes=[dict(self.changes[0], progress=" ")]).status_code, 400)
        self.assertEqual(self.orders, board.load_data()["orders"])
        r = self.post("apply", changes=self.changes).get_json()
        self.assertEqual(self.post("apply", changes=self.changes).status_code, 409)
        data = board.load_data()
        data["orders"][1]["logistics"] = "SF12345"
        board.save_data(data)
        self.assertEqual(self.post("undo", receipt=r["receipt"]).status_code, 409)
        self.assertEqual(data["orders"], board.load_data()["orders"])


if __name__ == "__main__":
    unittest.main()
