"""額度計算單元測試（第 204 項步驟 2）：src/ledger.py 的金額規則。

測試名稱就是功能標籤，可用 -k 只跑相關的，例如：
  .venv-test\\Scripts\\python.exe -m unittest discover -s tests\\unit -k transfer
標籤：amount（金額格式）、balance（餘額計算）、expense（核銷額度）、transfer（流用額度）、planned（規劃中流用）、future（未來登錄日期）
規劃流用的規則以 #208 為準：我的帳雙邊完整計入，取代 #174、#191、#196、#200 的圈存例外。
"""
import unittest
from datetime import date, timedelta

from support import GuardRealDb, LedgerCase, ledger


def setUpModule():
    GuardRealDb.start()


def tearDownModule():
    GuardRealDb.finish()


TOMORROW = (date.today() + timedelta(days=1)).isoformat()
YESTERDAY = (date.today() - timedelta(days=1)).isoformat()


class AmountFormat(unittest.TestCase):
    def test_amount_accepts_plain_and_thousands(self):
        self.assertEqual(ledger.round_amount('2,000'), 2000)
        self.assertEqual(ledger.round_amount('2000'), 2000)
        self.assertEqual(ledger.round_amount(1999.5), 2000)
        self.assertEqual(ledger.round_amount('-0.5'), -1)  # 四捨五入遠離 0

    def test_amount_rejects_bad_format(self):
        for bad in ('1,00', 'abc', '', None, '1,0000', '2 000'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ledger.round_amount(bad)

    def test_amount_execution_ratio(self):
        self.assertEqual(ledger.execution_ratio(500, 1000), 0.5)
        self.assertIsNone(ledger.execution_ratio(100, 0))


class Balance(LedgerCase):
    def test_balance_budget_spent_and_available(self):
        self.project(subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 50000); self.budget('甲組', '雜支', 0)
        self.expense('甲組', '印刷費', 20000, self.batch('2026/03/01'))          # 已核銷
        self.expense('甲組', '印刷費', 10000, self.batch(''))                    # 待核銷（未填登錄日期）
        p = self.item('甲組', '印刷費')
        self.assertEqual((p['budget'], p['spent'], p['confirmed_spent'], p['pending_spent']), (50000, 30000, 20000, 10000))
        self.assertEqual((p['balance'], p['company_balance'], p['available_balance']), (20000, 30000, 20000))

    def test_balance_executed_transfer_moves_budget(self):
        self.project(subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 50000); self.budget('甲組', '雜支', 0)
        self.transfer('甲組', '印刷費', '甲組', '雜支', 15000, status='executed')
        self.assertEqual(self.item('甲組', '印刷費')['budget'], 35000)
        self.assertEqual(self.item('甲組', '雜支')['budget'], 15000)

    def test_balance_voided_expense_not_counted(self):
        self.project()
        self.budget('甲組', '印刷費', 1000)
        eid = self.expense('甲組', '印刷費', 400, self.batch(''))['id']
        self.act('expense_bulk_void', project_id=self.pid, ids=[eid], voided=True)
        self.assertEqual(self.item('甲組', '印刷費')['spent'], 0)

    def test_balance_planned_counted_both_sides_208(self):
        """#208：規劃流用在我的帳雙邊完整計入（不分補超支、跨單位、日期）；對帳餘額只算已流用與已核銷。"""
        self.project(owners=('甲組', '乙組', '丙組'), subjects=('印刷費', '膳費', '雜支'), total=100000)
        for owner, subject, amount in (('甲組', '印刷費', 30000), ('甲組', '膳費', 0), ('乙組', '膳費', 0),
                                       ('乙組', '雜支', 5000), ('丙組', '膳費', 0), ('丙組', '雜支', 5000)):
            self.budget(owner, subject, amount)
        undated, dated = self.batch(''), self.batch('2026/03/01')
        self.expense('甲組', '膳費', 10000, undated); self.expense('乙組', '膳費', 3000, undated); self.expense('丙組', '膳費', 2000, dated)
        for to_owner, to_subject, amount in (('甲組', '膳費', 12000), ('乙組', '膳費', 3000), ('乙組', '雜支', 1000), ('丙組', '膳費', 2000)):
            self.transfer('甲組', '印刷費', to_owner, to_subject, amount)
        got = {k: (v['incoming'], v['planned_inbound'], v['outgoing'], v['reserved_out'], v['budget'], v['available_balance'], v['company_balance'])
               for k, v in self.items().items()}
        self.assertEqual(got[('甲組', '印刷費')], (0, 0, 18000, 18000, 12000, 12000, 30000))
        self.assertEqual(got[('甲組', '膳費')], (12000, 12000, 0, 0, 12000, 2000, 0))     # 超過超支的部分也計入
        self.assertEqual(got[('乙組', '膳費')], (3000, 3000, 0, 0, 3000, 0, 0))
        self.assertEqual(got[('乙組', '雜支')], (1000, 1000, 0, 0, 6000, 6000, 5000))     # 未超支科目也計入
        self.assertEqual(got[('丙組', '膳費')], (2000, 2000, 0, 0, 2000, 0, -2000))      # 日期已填也計入；公司帳為負
        # 規劃流用在專案內只是移動：可用餘額合計＝預算合計－核銷合計，沒有錢消失。
        self.assertEqual(sum(v[5] for v in got.values()), 40000 - 15000)

    def test_balance_planned_without_target_only_deducts_outflow_208(self):
        """#208 規則 3：流入欄位未填齊的規劃，流出照扣、流入不計入任何科目。"""
        self.project(subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 5000); self.budget('甲組', '雜支', 0)
        self.transfer('甲組', '印刷費', '', '', 2000)
        items = self.items()
        self.assertEqual(items[('甲組', '印刷費')]['available_balance'], 3000)
        self.assertEqual(items[('甲組', '雜支')]['available_balance'], 0)
        self.assertEqual(items[('甲組', '印刷費')]['company_balance'], 5000)


class ExpenseCap(LedgerCase):
    def test_expense_subject_overspend_backed_by_group(self):
        """同單位同屬性還有錢時，科目可超支（需確認）；超過整組則擋。"""
        self.project(subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 1000); self.budget('甲組', '雜支', 2000)
        b = self.batch('')
        self.expense('甲組', '印刷費', 2500, b)
        self.assertEqual(self.item('甲組', '印刷費')['balance'], -1500)
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('甲組', '印刷費', 501, b), overspend_confirmed=True))
        self.expense('甲組', '印刷費', 500, b)

    def test_expense_project_cap_is_smaller_of_total_and_initial(self):
        """專案總額 5,000，但預算明細只編 2,000：全專案上限以 2,000 計。"""
        self.project(total=5000, subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 1000); self.budget('甲組', '雜支', 1000)
        self.assertIn('預算明細合計超過專案總額', self.err('budget_save', data=dict(project_id=self.pid, source='補助款', owner='甲組',
                      subject='印刷費', category='業務費', initial=4001)) or '')
        b = self.batch('')
        self.expense('甲組', '印刷費', 1000, b)
        msg = self.err('expense_save', data=self.expense_data('甲組', '雜支', 1001, b), overspend_confirmed=True)
        self.assertIn('全專案', msg or '')
        self.expense('甲組', '雜支', 1000, b)

    def test_expense_cross_unit_plan_funds_any_date_208(self):
        """#208：跨單位規劃流入完整計入流入單位額度，不再限日期未填齊的核銷（取代 #174）。"""
        self.project(owners=('甲組', '丙組'), subjects=('印刷費', '膳費', '雜支'))
        self.budget('甲組', '印刷費', 30000); self.budget('丙組', '膳費', 0); self.budget('丙組', '雜支', 3000)
        self.transfer('甲組', '印刷費', '丙組', '膳費', 2000)
        dated = self.batch('2026/03/01')
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('丙組', '雜支', 5001, dated), overspend_confirmed=True))
        self.expense('丙組', '雜支', 5000, dated)
        self.assertEqual(self.item('甲組', '印刷費')['available_balance'], 28000)   # 流出方照扣

    def test_expense_planned_money_belongs_to_target_208(self):
        """#208：規劃流入的錢在我的帳屬於流入科目，與已流用相同；同組其他科目超支仍受整組額度限制。"""
        self.project(subjects=('雜支', '講師費', '印刷費'))
        self.budget('甲組', '雜支', 10000); self.budget('甲組', '講師費', 0); self.budget('甲組', '印刷費', 0)
        self.transfer('甲組', '雜支', '甲組', '講師費', 10000)
        self.assertEqual((self.item('甲組', '雜支')['available_balance'], self.item('甲組', '講師費')['available_balance']), (0, 10000))
        b = self.batch('')
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('甲組', '講師費', 10001, b), overspend_confirmed=True))
        self.expense('甲組', '講師費', 10000, b)
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('甲組', '印刷費', 1, b), overspend_confirmed=True))


class TransferCap(LedgerCase):
    def setUp(self):
        super().setUp()
        self.project(subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 50000); self.budget('甲組', '雜支', 0)
        self.expense('甲組', '印刷費', 20000, self.batch('2026/03/01'))
        self.expense('甲組', '印刷費', 10000, self.batch(''))

    def test_transfer_limit_is_available_balance_188(self):
        msg = '不能流出：最多 20,000 元'
        for status in ('planned', 'executed'):
            with self.subTest(status=status):
                self.assertIn(msg, self.err('transfer_save', data=self.transfer_data('甲組', '印刷費', '甲組', '雜支', 20001, status=status)) or '')
        self.transfer('甲組', '印刷費', '甲組', '雜支', 20000)
        self.assertEqual(self.item('甲組', '印刷費')['available_balance'], 0)

    def test_transfer_edit_adds_back_own_amount_188(self):
        tid = self.transfer('甲組', '印刷費', '甲組', '雜支', 20000).get('id')
        with self.db() as db:
            tid = tid or db.execute('SELECT MAX(id) FROM transfers').fetchone()[0]
        res = self.act('transfer_save', data=self.transfer_data('甲組', '印刷費', '甲組', '雜支', 20000, id=tid, note='編輯'))
        self.assertTrue(res.get('ok'), res)


class PlannedSameUnit(LedgerCase):
    def test_planned_within_group_keeps_group_room_208(self):
        """#208：同組內的規劃流用只在科目間移動，整組可用不變；可流出額＝流出科目可用餘額（取代 #191）。"""
        self.project(owners=('丙單位',), subjects=('印刷費', '講座鐘點費', '膳費', '出席費', '雜支', '講師費'))
        for subject, amount in (('印刷費', 36900), ('講座鐘點費', 17846), ('膳費', 0), ('出席費', 0), ('雜支', 0), ('講師費', 0)):
            self.budget('丙單位', subject, amount)
        b = self.batch('')
        for subject, amount in (('膳費', 14400), ('出席費', 12000), ('雜支', 15157)):
            self.expense('丙單位', subject, amount, b)
        room = lambda: self.cap_balance('combo', '丙單位', '補助款', '業務費')
        self.assertEqual(room(), 13189)
        self.transfer('丙單位', '印刷費', '丙單位', '膳費', 27589)
        self.assertEqual(room(), 13189)
        self.assertEqual(self.item('丙單位', '膳費')['available_balance'], 13189)
        self.assertIn('最多 9,311 元', self.err('transfer_save', data=self.transfer_data('丙單位', '印刷費', '丙單位', '講師費', 9312)) or '')
        self.transfer('丙單位', '印刷費', '丙單位', '講師費', 9311)
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('丙單位', '膳費', 13190, b), overspend_confirmed=True))
        self.expense('丙單位', '膳費', 13189, b)
        self.assertEqual(room(), 0)


class FutureDate(LedgerCase):
    def setUp(self):
        super().setUp()
        self.project(owners=('甲', '乙'), subjects=('A', 'B', 'C'), total=10000)
        self.budget('甲', 'A', 1000); self.budget('甲', 'B', 1000); self.budget('乙', 'C', 1000)
        self.transfer('甲', 'A', '乙', 'C', 600)

    def spend(self, amount, submitted):
        data = dict(project_id=self.pid, new_batch=dict(submitted_date=submitted, description='審查'), source='補助款',
                    owner='甲', subject='A', category='業務費', amount=amount, voucher_date=YESTERDAY)
        return self.err('expense_save', data=data, overspend_confirmed=True)

    def test_future_expense_counts_against_group_208(self):
        """#208：未來登錄日期的核銷在我的帳算待核銷；甲組剩 1,400（規劃流出 600 已扣），超過即擋（取代 #200 圈存規則）。"""
        self.assertIn('還差 1 元', self.spend(1401, TOMORROW) or '')
        self.assertIsNone(self.spend(1000, TOMORROW))
        self.assertIsNone(self.spend(400, YESTERDAY))
        self.assertIsNotNone(self.spend(1, TOMORROW))
        a = self.item('甲', 'A')
        self.assertEqual((a['confirmed_spent'], a['pending_spent'], a['available_balance']), (400, 1000, -1000))


if __name__ == '__main__':
    unittest.main()
